"""Export reproducible SQL results, verification metrics and rolling-form EXPLAIN evidence."""
import csv
import json
from pathlib import Path
import re
from statistics import median
from zipfile import ZIP_DEFLATED, ZipFile
from io import StringIO

from sqlalchemy import text

from .extract import ROOT
from .load import SQL_DIR, engine

OUTPUT = ROOT / "docs" / "evidence"
QUERY_PATTERN = re.compile(r"^-- (Q\d+[a-z]?) \| (.+)$", re.MULTILINE)
FORM = "SELECT * FROM rolling_form(40) ORDER BY kickoff_utc,match_id"


def queries():
    body = (SQL_DIR / "03_analysis_queries.sql").read_text(encoding="utf-8-sig")
    headers = list(QUERY_PATTERN.finditer(body))
    for index, header in enumerate(headers):
        end = headers[index+1].start() if index+1 < len(headers) else len(body)
        yield header[1], header[2], body[header.end():end].strip()


def benchmark(conn):
    conn.execute(text("ANALYZE fact_match"))
    conn.execute(text("DROP INDEX IF EXISTS fact_match_home_form_idx, fact_match_away_form_idx"))
    stages = []
    for label in ("before", "after"):
        if label == "after":
            conn.exec_driver_sql((SQL_DIR / "02_indexes.sql").read_text(encoding="utf-8-sig"))
        plans = [conn.execute(text(f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) {FORM}"))
                 .scalar_one()[0] for _ in range(9)]
        times = [plan["Execution Time"] for plan in plans]
        chosen = min(plans, key=lambda plan: abs(plan["Execution Time"] - median(times)))
        (OUTPUT / f"rolling_form_{label}.json").write_text(
            json.dumps(chosen, indent=2), encoding="utf-8"
        )
        normal = conn.execute(text(f"EXPLAIN (ANALYZE, BUFFERS) {FORM}")).scalars().all()
        (OUTPUT / f"rolling_form_{label}.txt").write_text("\n".join(normal), encoding="utf-8")
        stages.append(dict(stage=label, median_ms=median(times), execution_samples_ms=times,
                           shared_blocks=chosen["Plan"].get("Shared Hit Blocks", 0)
                           + chosen["Plan"].get("Shared Read Blocks", 0)))
    return stages


def rows(conn, sql):
    return [dict(row) for row in conn.execute(text(sql)).mappings()]


def export():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    with engine().begin() as conn:
        stats = {"benchmark": benchmark(conn)}
        stats["counts"] = rows(conn, """
            SELECT (SELECT count(*) FROM dim_season WHERE is_complete) AS complete_seasons,
                   (SELECT count(*) FROM dim_team) AS teams,
                   (SELECT count(*) FROM fact_match) AS matches,
                   (SELECT count(*) FROM fact_goal) AS goals,
                   (SELECT count(*) FROM table_validation) AS validated_teams,
                   (SELECT count(*) FROM table_validation WHERE points_diff<>0) AS points_exceptions,
                   (SELECT count(*) FROM sim_results) AS simulation_rows,
                   (SELECT count(*) FROM fact_match WHERE attendance IS NULL) AS missing_attendance,
                   (SELECT count(*) FROM elo_rating) AS elo_rows,
                   (SELECT count(*) FROM match_prediction) AS predictions
        """)[0]
        stats["model_config"] = rows(conn, "SELECT * FROM model_config ORDER BY 1")
        stats["round24"] = rows(conn, """
            SELECT team_name,expected_points::float,p_title::float,p_top4::float,p_relegation::float
            FROM sim_results JOIN dim_team USING (team_id)
            WHERE league_shortcut='bl1' AND season_start_year=2025 AND as_of_matchday=24
            ORDER BY expected_points DESC,team_id
        """)
        stats["rank_deltas"] = rows(conn, """
            SELECT s.league_shortcut,s.season_start_year,t.team_name,s.table_rank,o.official_rank
            FROM season_standings s JOIN official_table o USING(league_shortcut,season_start_year,team_id)
            JOIN dim_team t USING(team_id)
            WHERE s.table_rank<>o.official_rank AND o.official_played>0
            ORDER BY 1,2,4
        """)
        stats["quality"] = rows(conn, """
            SELECT DISTINCT ON (rule_name) rule_name,severity,passed,failed_rows
            FROM dq_results ORDER BY rule_name,check_id DESC
        """)
        stats["incremental"] = rows(conn, """
            SELECT pipeline_step,rows_loaded,watermark FROM etl_run_log
            WHERE pipeline_step IN ('load_facts','publish_marts') AND status='SUCCESS' ORDER BY run_id DESC
        """)
        stats["queries"] = {}
        with ZipFile(OUTPUT / "sql_results.zip", "w", compression=ZIP_DEFLATED) as archive:
            archive.writestr("DATA-LICENSE.txt", (ROOT / "docs" / "DATA-LICENSE.txt").read_text("utf-8"))
            for key, title, sql in queries():
                cursor = conn.execute(text(sql))
                columns = list(cursor.keys())
                data = cursor.fetchall()
                csv_file = StringIO(newline="")
                writer = csv.writer(csv_file)
                writer.writerow(columns)
                writer.writerows(data)
                archive.writestr(f"{key}_{re.sub(r'[^A-Za-z0-9]+', '_', title).lower()}.csv",
                                 csv_file.getvalue().encode("utf-8-sig"))
                stats["queries"][key] = {"title": title, "rows": len(data),
                                         "sample": [dict(zip(columns,row)) for row in data[:40]]}
    (OUTPUT / "verification_metrics.json").write_text(
        json.dumps(stats, indent=2, ensure_ascii=False, default=str), encoding="utf-8"
    )
    print(json.dumps({key: stats[key] for key in ("counts","benchmark","model_config")},
                     indent=2, ensure_ascii=False))


if __name__ == "__main__":
    export()

