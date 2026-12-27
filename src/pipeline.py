"""Run the OpenLigaDB-to-PostgreSQL pipeline and publish validated analytics."""
import argparse
from pathlib import Path
import time

from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from .extract import RAW, extract
from .load import SQL_DIR, SEASON, engine, load_facts, logged, upsert
from .model import fit, model_rows, replay, schedule, season_groups
from .quality import BASE_RULES, MART_RULES, evaluate, persist, require_pass, validate_standings
from .simulation import available_days, simulate
from .transform import normalize

LOCK_ID = 20102025


def plain_runner(step, operation):
    """Retry transient database faults three times; HTTP retries are in Source."""
    for attempt in range(4):
        try:
            return operation()
        except OperationalError:
            if attempt == 3:
                raise
            time.sleep(2 ** attempt)


def run(mode="full", offline=False, raw=RAW, runner=plain_runner):
    db = engine()
    mark = f"mode={mode}; source={'cache' if offline else 'OpenLigaDB/cache'}"
    with db.connect() as lock:
        lock.execute(text("SELECT pg_advisory_lock(:id)"), {"id": LOCK_ID})
        lock.commit()
        try:
            with db.begin() as conn:
                conn.exec_driver_sql((SQL_DIR / "01_schema.sql").read_text(encoding="utf-8-sig"))
            result = execute_steps(db, mode, offline, raw, mark, runner)
        finally:
            lock.execute(text("SELECT pg_advisory_unlock(:id)"), {"id": LOCK_ID})
    return result


def execute_steps(db, mode, offline, raw, mark, runner):
    def stage(name, operation, extracted=False):
        return runner(name, lambda: logged(db, name, operation, mark, extracted))

    def get_raw(_):
        bundles = extract(raw, mode, offline)
        return bundles, sum(len(m) + len(t) for m, t in bundles.values())

    def transform(_):
        data = normalize(bundles)
        return data, len(data["matches"]) + sum(map(len, data["goals"].values()))

    def load(_):
        with db.begin() as conn:
            count = load_facts(conn, data, mode)
        return None, count

    def validate(_):
        with db.begin() as conn:
            count = validate_standings(conn)
        return None, count

    def check_base(run_id):
        with db.connect() as conn:
            results = evaluate(conn, BASE_RULES)
        persist(db, run_id, results)
        require_pass(results)
        return None, len(results)

    def needs_refresh():
        with db.connect() as conn:
            return conn.execute(text("""
                SELECT NOT EXISTS (SELECT 1 FROM sim_results) OR
                    COALESCE((SELECT max(finished_at) FROM etl_run_log
                     WHERE pipeline_step='load_facts' AND status='SUCCESS' AND rows_loaded>0),
                     '-infinity'::timestamptz) >
                    COALESCE((SELECT max(finished_at) FROM etl_run_log
                     WHERE pipeline_step='publish_marts' AND status='SUCCESS' AND rows_loaded>0),
                     '-infinity'::timestamptz)
            """)).scalar_one()

    def update_elo(_):
        if not refresh:
            return None, 0
        with db.connect() as conn:
            fixtures = schedule(conn.execute(text("SELECT * FROM fact_match")).mappings())
        models, baseline, scores = fit(fixtures)
        records, opening, events = replay(fixtures, models)
        rows = model_rows(fixtures, models, baseline, scores, records)
        return (fixtures, models, opening, events, rows), len(rows[1])

    def simulate_seasons(_):
        if not refresh:
            return [], 0
        fixtures, models, opening, events, _ = fitted
        rows = []
        for key, matches in sorted(season_groups(fixtures).items()):
            print(f"Simulating {key[0]} {key[1]}/{str(key[1]+1)[-2:]} at every available round", flush=True)
            for day in available_days(matches):
                rows.extend(simulate(matches, day, models[key[0]], opening[key], events[key]))
        return rows, len(rows)

    def publish(run_id):
        results = []
        try:
            with db.begin() as conn:
                count = 0
                if refresh:
                    config, ratings, predictions = fitted[-1]
                    conn.execute(text("""
                        DELETE FROM elo_rating e USING fact_match m WHERE e.match_id=m.match_id
                          AND (NOT m.is_finished OR m.home_goals_ft IS NULL);
                        DELETE FROM match_prediction p USING fact_match m WHERE p.match_id=m.match_id
                          AND (NOT m.is_finished OR m.home_goals_ft IS NULL)
                    """))
                    conn.execute(text("DELETE FROM sim_results"))
                    count += upsert(conn, "model_config", config, ("league_shortcut",))
                    count += upsert(conn, "elo_rating", ratings, ("team_id", "match_id"))
                    count += upsert(conn, "match_prediction", predictions, ("match_id",))
                    count += upsert(conn, "sim_results", simulations, SEASON + ("as_of_matchday", "team_id"))
                results = evaluate(conn, MART_RULES)
                require_pass(results)
        finally:
            if results:
                persist(db, run_id, results)
        return None, count

    def indexes(_):
        with db.begin() as conn:
            conn.exec_driver_sql((SQL_DIR / "02_indexes.sql").read_text(encoding="utf-8-sig"))
        return None, None

    bundles = stage("extract", get_raw, extracted=True)
    data = stage("transform", transform, extracted=True)
    stage("load_facts", load)
    stage("validate_standings", validate)
    stage("warehouse_quality", check_base)
    refresh = mode == "full" or needs_refresh()
    fitted = stage("update_elo", update_elo)
    simulations = stage("simulate_seasons", simulate_seasons)
    stage("publish_marts", publish)
    stage("indexes", indexes)
    print("Pipeline completed. Data quality and stage timings are in PostgreSQL.", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("full", "incremental"), default="full")
    parser.add_argument("--offline", action="store_true", help="Replay raw snapshots without HTTP.")
    parser.add_argument("--raw", type=Path, default=RAW)
    parser.add_argument("--prefect", action="store_true", help="Run stages as Prefect tasks.")
    args = parser.parse_args()
    if args.prefect:
        from .prefect_flow import pipeline_flow
        pipeline_flow(args.mode, args.offline, args.raw)
    else:
        run(args.mode, args.offline, args.raw)


if __name__ == "__main__":
    main()


