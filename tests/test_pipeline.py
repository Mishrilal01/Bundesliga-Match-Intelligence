from dataclasses import replace
from datetime import datetime, timedelta, timezone
import os
from uuid import uuid4

import numpy as np
import pytest
from sqlalchemy import text

from src.extract import complete, read, save
from src.load import SQL_DIR, engine, upsert
from src.model import Fixture, Model, brier, fit, probabilities, replay, scorelines
from src.quality import require_pass
from src.simulation import simulate
from src.transform import goals, match, scores, timestamp

UTC = timezone.utc
WHEN = datetime(2024, 8, 1, 18, tzinfo=UTC)
MODEL = Model(20, 55, 1.45)


def fixture(identifier, day=1, home=1, away=2, score=(2, 0), hours=0, year=2024):
    return Fixture(identifier, "bl1", year, day, WHEN.replace(year=year) + timedelta(hours=hours),
                   home, away, *score, True)


def test_scores_use_result_id_independent_of_order():
    full = dict(resultTypeID=2, pointsTeam1=3, pointsTeam2=2)
    half = dict(resultTypeID=1, pointsTeam1=1, pointsTeam2=0)
    assert scores([full, half], 2) == (3, 2)
    assert scores([full, half], 1) == (1, 0)


def test_legacy_scores_use_known_german_labels():
    full = dict(resultTypeID=0, resultName="Endergebnis", pointsTeam1=3, pointsTeam2=1)
    half = dict(resultTypeID=0, resultName="Halbzeit", pointsTeam1=1, pointsTeam2=1)
    assert scores([half, full], 2) == (3, 1)


@pytest.mark.parametrize("records", [None, [], [{"resultTypeID": 2, "pointsTeam1": 1}]])
def test_missing_full_time_does_not_invent_score(records):
    assert scores(records, 2) == (None, None)


def test_utc_conversion_accepts_short_fraction_and_local_timezone():
    assert timestamp("2010-08-21T18:43:28.94Z").microsecond == 940000
    from src.transform import BERLIN
    result = timestamp("2024-08-23T20:30:00", BERLIN)
    assert result == datetime(2024, 8, 23, 18, 30, tzinfo=UTC)


def test_match_keeps_missing_optional_fields():
    raw = dict(matchID=14, leagueShortcut="bl1", leagueSeason=2024,
               group={"groupOrderID": 1}, matchDateTimeUTC="2024-08-01T18:00:00Z",
               team1={"teamId": 1}, team2={"teamId": 2}, matchIsFinished=False)
    row = match(raw, "bl1", 2024)
    assert row["attendance"] is None and row["venue_id"] is None
    assert row["home_goals_ft"] is None and row["is_finished"] is False


def test_goal_cleanup_keeps_minute_unknown_and_drops_null_cumulative_score():
    raw = {"matchID": 9, "goals": [
        {"goalID": 5, "scoreTeam1": 1, "scoreTeam2": 0, "isPenalty": True},
        {"goalID": 6, "scoreTeam1": None, "scoreTeam2": 0}
    ]}
    actual, = goals(raw)
    assert actual["goal_id"] == 5 and actual["minute"] is None and actual["is_penalty"]


def test_cache_round_trip(tmp_path):
    target = tmp_path / "round" / "fixture.json"
    content = b'[{"matchIsFinished":true}]'
    save(target, content)
    assert target.read_bytes() == content
    assert read(target) == [{"matchIsFinished": True}]


def test_season_requires_306_finished_fixtures():
    finished = {"matchIsFinished": True}
    assert complete([finished] * 306)
    assert not complete([finished] * 305 + [{"matchIsFinished": False}])
    assert not complete([finished] * 305)


def test_elo_has_no_same_kickoff_or_overlapping_result_leakage():
    first = fixture(1, score=(5, 0))
    same_kickoff = fixture(2, away=3, score=(0, 1))
    overlap = fixture(3, away=4, hours=1)
    subsequent = fixture(4, away=5, hours=24)
    later = fixture(5, away=6, hours=48)
    matches = [later, overlap, same_kickoff, first, subsequent]
    original, _, _ = replay(matches, {"bl1": MODEL})
    changed, _, _ = replay([replace(m, home_goals=0, away_goals=5)
                           if m.match_id in (1, 5) else m for m in matches], {"bl1": MODEL})
    assert original[2][:2] == changed[2][:2] == (1500, 1500)
    assert original[3][:2] == changed[3][:2] == (1500, 1500)
    assert original[4][0] > changed[4][0]
    future_only, _, _ = replay([replace(m, home_goals=10) if m.match_id == 5 else m for m in matches],
                               {"bl1": MODEL})
    assert original[4] == future_only[4]


def test_fitting_ignores_held_out_outcomes():
    matches = [fixture(1, year=2018), fixture(2, year=2018, hours=24, score=(1, 3))]
    test = fixture(3, year=2019)
    a, base_a, scores_a = fit(matches + [test])
    b, base_b, scores_b = fit(matches + [replace(test, home_goals=20)])
    assert a == b and scores_a == scores_b
    np.testing.assert_array_equal(base_a["bl1"], base_b["bl1"])


def test_elo_probabilities_and_scorelines_are_consistent():
    home, draw, away = probabilities(1600, 1450, MODEL)
    assert home > away and draw > 0
    assert home + draw + away == pytest.approx(1)
    assert scorelines(1600, 1450, MODEL, 20).trace() == pytest.approx(draw)


def test_brier_hand_calculation():
    assert brier(np.array([[0.6, 0.3, 0.1]]), np.array([[0, 1, 0]])) == pytest.approx(0.86)


def test_simulation_is_reproducible_without_future_scores():
    matches = [fixture(1), fixture(2, day=2, home=2, away=1, hours=168)]
    _, opening, events = replay(matches, {"bl1": MODEL})
    key = ("bl1", 2024)
    a = simulate(matches, 1, MODEL, opening[key], events[key], 500)
    b = simulate([matches[0], replace(matches[1], away_goals=12)], 1, MODEL,
                 opening[key], events[key], 500)
    for row_a, row_b in zip(a, b):
        assert {k:v for k,v in row_a.items() if k != "run_at"} == {
            k:v for k,v in row_b.items() if k != "run_at"
        }
    assert sum(row["p_title"] for row in a) == pytest.approx(1)


def test_only_error_severity_blocks_publication():
    require_pass([{"rule_name": "Attendance", "severity": "WARN", "passed": False}])
    with pytest.raises(RuntimeError, match="Broken"):
        require_pass([{"rule_name": "Broken", "severity": "ERROR", "passed": False}])


def test_standings_and_form_against_hand_calculation():
    if not os.getenv("RUN_POSTGRES_TESTS"):
        pytest.skip("Set RUN_POSTGRES_TESTS=1 to verify on local PostgreSQL.")
    with engine().connect() as conn:
        tx = conn.begin()
        try:
            namespace = "test_" + uuid4().hex
            conn.exec_driver_sql(f'CREATE SCHEMA "{namespace}"')
            conn.exec_driver_sql(f'SET LOCAL search_path TO "{namespace}"')
            conn.exec_driver_sql((SQL_DIR / "01_schema.sql").read_text(encoding="utf-8-sig"))
            conn.execute(text("INSERT INTO dim_league VALUES ('bl1','Bundesliga',1)"))
            conn.execute(text("INSERT INTO dim_season VALUES ('bl1',2024,2,2)"))
            conn.execute(text("INSERT INTO dim_team (team_id,team_name) VALUES (1,'A'),(2,'B'),(3,'C')"))
            rows = [dict(match_id=17, league_shortcut="bl1", season_start_year=2024, matchday=1,
                         kickoff_utc=WHEN, home_team_id=1, away_team_id=2, home_goals_ft=2,
                         away_goals_ft=0, is_finished=True, payload_digest="a", rejected_goals=0),
                    dict(match_id=21, league_shortcut="bl1", season_start_year=2024, matchday=2,
                         kickoff_utc=WHEN+timedelta(days=7), home_team_id=3, away_team_id=1,
                         home_goals_ft=1, away_goals_ft=1, is_finished=True, payload_digest="b",
                         rejected_goals=0)]
            assert upsert(conn,"fact_match",rows,("match_id",)) == 2
            assert upsert(conn,"fact_match",rows,("match_id",)) == 0
            table = conn.execute(text("""SELECT team_id,played,gd,points
                 FROM standings_at('bl1',2024,2) ORDER BY table_rank""")).all()
            assert table == [(1,2,2,4),(3,1,0,1),(2,1,-2,0)]
            before = conn.execute(text("""SELECT team_id,played,points
                 FROM standings_at('bl1',2024,1) ORDER BY team_id""")).all()
            assert before == [(1,1,3),(2,1,0),(3,0,0)]
            assert conn.execute(text("""SELECT last_five_points FROM rolling_form(1)
                ORDER BY kickoff_utc""")).scalars().all() == [3,4]
        finally:
            tx.rollback()

