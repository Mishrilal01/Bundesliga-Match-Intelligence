"""PostgreSQL transactions, change tracking and stage logging."""
import os

from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import make_url
from sqlalchemy.sql import table, column
from streamlit.errors import StreamlitSecretNotFoundError

from .extract import ROOT

SQL_DIR = ROOT / "sql"
SEASON = ("league_shortcut", "season_start_year")


def engine():
    load_dotenv(ROOT / ".env")
    url = os.getenv("DATABASE_URL")
    if not url:
        try:
            from streamlit import secrets
            url = secrets.get("DATABASE_URL")
        except StreamlitSecretNotFoundError:
            pass
    if not url:
        raise RuntimeError("Set DATABASE_URL in .env, the environment, or Streamlit secrets.")
    if make_url(url).get_backend_name() != "postgresql":
        raise ValueError("Bundesliga Match Intelligence requires PostgreSQL.")
    return create_engine(url, pool_pre_ping=True, connect_args={"options": "-c timezone=UTC"})


def upsert(conn, name, rows, keys):
    """Update changed values in bounded multi-row statements."""
    if not rows:
        return 0
    columns = tuple(rows[0])
    target = table(name, *(column(name) for name in columns))
    stmt = insert(target)
    updates = {name: stmt.excluded[name] for name in columns if name not in keys}
    if updates:
        from sqlalchemy import or_
        stmt = stmt.on_conflict_do_update(
            index_elements=keys, set_=updates,
            where=or_(*(target.c[name].is_distinct_from(value) for name, value in updates.items()))
        )
    else:
        stmt = stmt.on_conflict_do_nothing(index_elements=keys)
    count = 0
    for start in range(0, len(rows), 500):
        count += conn.execute(stmt.values(rows[start:start + 500])).rowcount
    return count


def season_key(row):
    return tuple(row[key] for key in SEASON)


def load_facts(conn, data, mode):
    old_snapshots = {season_key(r): (r["match_digest"], r["table_digest"]) for r in
                     conn.execute(text("SELECT * FROM source_snapshot")).mappings()}
    changed = {season_key(r) for r in data["snapshots"] if mode == "full" or
               old_snapshots.get(season_key(r)) != (r["match_digest"], r["table_digest"])}
    if not changed:
        return 0
    count = 0
    for table_name, label, keys in (
        ("dim_league", "leagues", ("league_shortcut",)), ("dim_team", "teams", ("team_id",)),
        ("dim_venue", "venues", ("venue_id",)), ("dim_season", "seasons", SEASON)
    ):
        rows = [r for r in data[label] if label != "seasons" or season_key(r) in changed]
        count += upsert(conn, table_name, rows, keys)
    old_matches = {r.match_id: (r.league_shortcut, r.season_start_year, r.payload_digest) for r in
                   conn.execute(text("SELECT league_shortcut, season_start_year, match_id,"
                                     " payload_digest FROM fact_match"))}
    candidates = [r for r in data["matches"] if season_key(r) in changed]
    candidate_ids = {r["match_id"] for r in candidates}
    stale = [match_id for match_id, state in old_matches.items()
             if state[:2] in changed and match_id not in candidate_ids]
    if stale:
        count += conn.execute(text("DELETE FROM fact_match WHERE match_id = ANY(:ids)"),
                              {"ids": stale}).rowcount
    updated = [r for r in candidates if mode == "full" or
               old_matches.get(r["match_id"], (None, None, None))[2] != r["payload_digest"]]
    count += upsert(conn, "fact_match", updated, ("match_id",))
    updated_ids = [r["match_id"] for r in updated]
    if updated_ids:
        conn.execute(text("DELETE FROM fact_goal WHERE match_id = ANY(:ids)"), {"ids": updated_ids})
        count += upsert(conn, "fact_goal",
                        [g for match_id in updated_ids for g in data["goals"][match_id]], ("goal_id",))
    official = [r for r in data["official"] if season_key(r) in changed]
    for league, year in changed:
        team_ids = [r["team_id"] for r in official if season_key(r) == (league, year)]
        count += conn.execute(text("""
            DELETE FROM official_table WHERE league_shortcut=:league AND season_start_year=:year
            AND NOT (team_id = ANY(:ids))
        """), {"league": league, "year": year, "ids": team_ids}).rowcount
    count += upsert(conn, "official_table", official, SEASON + ("team_id",))
    count += upsert(conn, "source_snapshot",
                    [r for r in data["snapshots"] if season_key(r) in changed], SEASON)
    return count


def logged(db, step, operation, watermark="", extracted=False):
    """Commit run status independently so errors survive a rollback."""
    with db.begin() as conn:
        run_id = conn.execute(text("""
            INSERT INTO etl_run_log (pipeline_step,status,watermark)
            VALUES (:step,'RUNNING',:mark) RETURNING run_id
        """), {"step": step, "mark": watermark}).scalar_one()
    try:
        result, count = operation(run_id)
    except Exception as error:
        with db.begin() as conn:
            conn.execute(text("""
                UPDATE etl_run_log SET status='FAILED',finished_at=clock_timestamp(),error_message=:error
                WHERE run_id=:id
            """), {"error": str(error)[:4000], "id": run_id})
        raise
    count_field = "rows_extracted" if extracted else "rows_loaded"
    with db.begin() as conn:
        conn.execute(text(f"""
            UPDATE etl_run_log SET status='SUCCESS',finished_at=clock_timestamp(),{count_field}=:rows
            WHERE run_id=:id
        """), {"rows": count, "id": run_id})
    return result

