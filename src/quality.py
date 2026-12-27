"""Persist warehouse and mart quality rules, including known source exceptions."""
from sqlalchemy import text

from .load import SEASON, upsert

# Exact allowances for the all-zero 2010/11 BL2 standings feed.
BL2_2010 = {80: 42, 23: 48, 83: 20, 93: 55, 66: 56, 95: 65, 171: 37, 185: 53,
            172: 38, 54: 74, 105: 33, 107: 52, 173: 28, 31: 39, 115: 61, 125: 52,
            129: 65, 36: 31}
ZERO_TABLE = "OpenLigaDB supplies an all-zero BL2 2010/11 table. Legacy final scores use type 0, a likely reason the endpoint misses them."
DEDUCTIONS = {83: "Published table additionally applied a three-point deduction (17 published).",
              125: "Published table additionally applied a two-point deduction (50 published)."}

VALIDATE = """
    INSERT INTO table_validation (league_shortcut,season_start_year,team_id,official_points,computed_points)
    SELECT o.league_shortcut,o.season_start_year,o.team_id,o.official_points,COALESCE(s.points,0)
    FROM official_table o LEFT JOIN season_standings s USING (league_shortcut,season_start_year,team_id)
    ON CONFLICT (league_shortcut,season_start_year,team_id) DO UPDATE
    SET official_points=EXCLUDED.official_points,computed_points=EXCLUDED.computed_points
    WHERE (table_validation.official_points,table_validation.computed_points)
      IS DISTINCT FROM (EXCLUDED.official_points,EXCLUDED.computed_points)
"""


def validate_standings(conn):
    keys = conn.execute(text("""
        SELECT team_id FROM official_table WHERE league_shortcut='bl2' AND season_start_year=2010
        AND official_points=0 AND official_played=0 AND official_gf=0 AND official_ga=0
    """)).scalars().all()
    entries = [dict(league_shortcut="bl2", season_start_year=2010, team_id=team_id,
                    expected_diff=BL2_2010[team_id],
                    reason=" ".join(filter(None, (ZERO_TABLE, DEDUCTIONS.get(team_id)))))
               for team_id in keys if len(keys) == 18 and team_id in BL2_2010]
    if len(entries) != 18:
        conn.execute(text("""
            DELETE FROM validation_exception WHERE league_shortcut='bl2' AND season_start_year=2010
        """))
    upsert(conn, "validation_exception", entries, SEASON + ("team_id",))
    return conn.execute(text(VALIDATE)).rowcount


BASE_RULES = [
    ("Complete seasons", "dim_season", "WARN", "SELECT count(*) FROM dim_season WHERE NOT is_complete"),
    ("Season coverage", "dim_season", "ERROR", "SELECT abs(count(*)-32) FROM dim_season"),
    ("Exactly 306 matches in complete seasons", "fact_match", "ERROR", """
        SELECT count(*) FROM dim_season s WHERE is_complete AND
          (SELECT count(*) FROM fact_match m WHERE (m.league_shortcut,m.season_start_year) =
          (s.league_shortcut,s.season_start_year)) <> 306"""),
    ("18 clubs and 34 matches per club", "fact_match", "ERROR", """
        SELECT count(*) FROM dim_season s LEFT JOIN season_standings t
          USING (league_shortcut,season_start_year) WHERE s.is_complete
        GROUP BY s.league_shortcut,s.season_start_year
        HAVING count(*)<>18 OR min(t.played)<>34 OR max(t.played)<>34"""),
    ("Nine fixtures per round in complete seasons", "fact_match", "ERROR", """
        SELECT count(*) FROM dim_season s CROSS JOIN generate_series(1,34) d
        WHERE s.is_complete AND (SELECT count(*) FROM fact_match m
        WHERE m.league_shortcut=s.league_shortcut AND m.season_start_year=s.season_start_year
        AND m.matchday=d)<>9"""),
    ("Home and away clubs differ", "fact_match", "ERROR", """
        SELECT count(*) FROM fact_match WHERE home_team_id=away_team_id"""),
    ("Scores are nonnegative", "fact_match", "ERROR", """
        SELECT count(*) FROM fact_match WHERE least(home_goals_ft,away_goals_ft,
        home_goals_ht,away_goals_ht)<0"""),
    ("Finished fixtures have full-time scores", "fact_match", "ERROR", """
        SELECT count(*) FROM fact_match WHERE is_finished AND home_goals_ft IS NULL"""),
    ("Finished fixtures have halftime scores", "fact_match", "WARN", """
        SELECT count(*) FROM fact_match WHERE is_finished AND home_goals_ht IS NULL"""),
    ("Kickoff falls inside July-to-July season", "fact_match", "ERROR", """
        SELECT count(*) FROM fact_match WHERE kickoff_utc < make_date(season_start_year,7,1)
        OR kickoff_utc >= make_date(season_start_year+1,7,1)"""),
    ("Goal-to-match referential integrity", "fact_goal", "ERROR", """
        SELECT count(*) FROM fact_goal g LEFT JOIN fact_match m USING (match_id) WHERE m.match_id IS NULL"""),
    ("Official and computed club coverage", "table_validation", "ERROR", """
        SELECT count(*) FROM official_table o FULL JOIN season_fixture_team s
        USING (league_shortcut,season_start_year,team_id)
        WHERE o.team_id IS NULL OR s.team_id IS NULL"""),
    ("Points differences are documented and exact", "table_validation", "ERROR", """
        SELECT count(*) FROM table_validation v LEFT JOIN validation_exception e
        USING (league_shortcut,season_start_year,team_id)
        WHERE v.points_diff <> COALESCE(e.expected_diff,0)"""),
    ("API totals match reconstructed goals and games", "official_table", "ERROR", """
        SELECT count(*) FROM official_table o JOIN season_standings s
        USING (league_shortcut,season_start_year,team_id)
        LEFT JOIN validation_exception e USING (league_shortcut,season_start_year,team_id)
        WHERE e.team_id IS NULL AND (o.official_played,o.official_gf,o.official_ga)
        IS DISTINCT FROM (s.played,s.gf,s.ga)"""),
    ("Goal event count agrees with final score", "fact_goal", "WARN", """
        SELECT count(*) FROM fact_match m LEFT JOIN
        (SELECT match_id,count(*) n FROM fact_goal GROUP BY match_id) g USING (match_id)
        WHERE m.is_finished AND m.home_goals_ft+m.away_goals_ft <> COALESCE(g.n,0)"""),
    ("Goal event had usable cumulative score", "fact_goal", "WARN", """
        SELECT COALESCE(sum(rejected_goals),0) FROM fact_match"""),
    ("Attendance field is present", "fact_match", "WARN", """
        SELECT count(*) FROM fact_match WHERE is_finished AND attendance IS NULL"""),
]

MART_RULES = [
    ("Elo lies between 1000 and 2200", "elo_rating", "ERROR", """
        SELECT count(*) FROM elo_rating WHERE rating_before NOT BETWEEN 1000 AND 2200
        OR rating_after NOT BETWEEN 1000 AND 2200"""),
    ("Every finished match has two team ratings", "elo_rating", "ERROR", """
        SELECT count(*) FROM fact_match m LEFT JOIN
        (SELECT match_id,count(*) n FROM elo_rating GROUP BY match_id) e USING (match_id)
        WHERE m.is_finished AND m.home_goals_ft IS NOT NULL AND COALESCE(e.n,0)<>2"""),
    ("Every finished match has a forecast", "match_prediction", "ERROR", """
        SELECT count(*) FROM fact_match m LEFT JOIN match_prediction p USING (match_id)
        WHERE m.is_finished AND m.home_goals_ft IS NOT NULL AND p.match_id IS NULL"""),
    ("Each title forecast sums to one", "sim_results", "ERROR", """
        SELECT count(*) FROM (SELECT 1 FROM sim_results GROUP BY league_shortcut,
        season_start_year,as_of_matchday HAVING abs(sum(p_title)-1)>0.001) a"""),
    ("Four top-four and three bottom-three places per draw", "sim_results", "ERROR", """
        SELECT count(*) FROM (SELECT 1 FROM sim_results GROUP BY league_shortcut,
        season_start_year,as_of_matchday HAVING abs(sum(p_top4)-4)>0.001
        OR abs(sum(p_relegation)-3)>0.001) a"""),
    ("Complete seasons have 35 snapshots for every team", "sim_results", "ERROR", """
        SELECT count(*) FROM dim_season s LEFT JOIN
        (SELECT league_shortcut,season_start_year,count(*) n,min(n_sims) simulations
         FROM sim_results GROUP BY 1,2) f USING (league_shortcut,season_start_year)
        WHERE is_complete AND (COALESCE(n,0)<>630 OR simulations<>10000)"""),
]


def evaluate(conn, rules):
    results = []
    for name, table, severity, query in rules:
        values = conn.execute(text(query)).scalars().all()
        failed = sum(values)
        results.append(dict(rule_name=name, table_name=table, severity=severity,
                            passed=failed == 0, failed_rows=failed))
    return results


def persist(db, run_id, results):
    with db.begin() as conn:
        conn.execute(text("""
            INSERT INTO dq_results (run_id,rule_name,table_name,severity,passed,failed_rows)
            VALUES (:run_id,:rule_name,:table_name,:severity,:passed,:failed_rows)
        """), [dict(result, run_id=run_id) for result in results])


def require_pass(results):
    errors = [r["rule_name"] for r in results if r["severity"] == "ERROR" and not r["passed"]]
    if errors:
        raise RuntimeError("Data quality blocked mart refresh: " + ", ".join(errors))


