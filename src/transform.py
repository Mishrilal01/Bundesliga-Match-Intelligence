"""Normalize OpenLigaDB fixtures, score records and community standings."""
from collections import defaultdict
from datetime import datetime, timezone
from hashlib import sha256
import json
import re
from zoneinfo import ZoneInfo

BERLIN = ZoneInfo("Europe/Berlin")


def digest(obj):
    return sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def timestamp(value, default_zone=timezone.utc):
    if not value:
        return None
    value = re.sub(r"\.(\d+)", lambda m: "." + m[1][:6].ljust(6, "0"), value)
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return (parsed if parsed.tzinfo else parsed.replace(tzinfo=default_zone)).astimezone(timezone.utc)


def scores(results, result_type):
    """The 2010/11 BL2 feed uses type 0 and distinguishes periods by name."""
    names = {1: {"halbzeit", "halbzeitergebnis"}, 2: {"endergebnis"}}
    matched = []
    for result in results or []:
        kind = result.get("resultTypeID")
        name = (result.get("resultName") or "").strip().casefold()
        if kind == result_type or (kind in (0, None) and name in names[result_type]):
            home, away = result.get("pointsTeam1"), result.get("pointsTeam2")
            if home is not None and away is not None:
                matched.append((result.get("resultID") or 0, home, away))
    return max(matched)[1:] if matched else (None, None)


def team(raw):
    return dict(team_id=raw.get("teamId") or raw["teamInfoId"],
                team_name=raw["teamName"], short_name=raw.get("shortName"),
                icon_url=raw.get("teamIconUrl"))


def match(raw, league, year):
    actual_season = raw.get("leagueSeason")
    if raw.get("leagueShortcut") != league or actual_season != year:
        raise ValueError(f"Unexpected league/season for fixture {raw['matchID']}: "
                         f"{raw.get('leagueShortcut')}/{actual_season}")
    half_home, half_away = scores(raw.get("matchResults"), 1)
    full_home, full_away = scores(raw.get("matchResults"), 2)
    location = raw.get("location") or {}
    kickoff = timestamp(raw.get("matchDateTimeUTC")) or timestamp(raw.get("matchDateTime"), BERLIN)
    bad_goals = sum(g.get("scoreTeam1") is None or g.get("scoreTeam2") is None
                    for g in raw.get("goals") or [])
    return dict(match_id=raw["matchID"], league_shortcut=league, season_start_year=year,
                matchday=raw["group"]["groupOrderID"], kickoff_utc=kickoff,
                home_team_id=raw["team1"]["teamId"], away_team_id=raw["team2"]["teamId"],
                home_goals_ht=half_home, away_goals_ht=half_away,
                home_goals_ft=full_home, away_goals_ft=full_away,
                is_finished=raw["matchIsFinished"], attendance=raw.get("numberOfViewers"),
                venue_id=location.get("locationID") or None,
                last_update_utc=timestamp(raw.get("lastUpdateDateTime"), BERLIN),
                rejected_goals=bad_goals, payload_digest=digest(raw))


def goals(raw):
    for goal in raw.get("goals") or []:
        home, away = goal.get("scoreTeam1"), goal.get("scoreTeam2")
        if home is None or away is None:
            continue
        yield dict(goal_id=goal["goalID"], match_id=raw["matchID"], minute=goal.get("matchMinute"),
                   scorer_id=goal.get("goalGetterID") or None,
                   scorer_name=(goal.get("goalGetterName") or "").strip() or None,
                   score_home_after=home, score_away_after=away,
                   is_penalty=bool(goal.get("isPenalty")), is_own_goal=bool(goal.get("isOwnGoal")),
                   is_overtime=bool(goal.get("isOvertime")))


def normalize(bundles):
    teams, venues = {}, {}
    seasons, fixtures, official, snapshots = [], [], [], []
    all_goals = defaultdict(list)
    by_match_date = []
    for (league, year), (matches, table) in sorted(bundles.items()):
        seasons.append(dict(league_shortcut=league, season_start_year=year, match_count=len(matches),
                            finished_count=sum(m["matchIsFinished"] for m in matches)))
        snapshots.append(dict(league_shortcut=league, season_start_year=year,
                              match_digest=digest(matches), table_digest=digest(table)))
        for rank, record in enumerate(table, 1):
            club = team(record)
            teams.setdefault(club["team_id"], club)
            official.append(dict(league_shortcut=league, season_start_year=year,
                                 team_id=club["team_id"], official_rank=rank,
                                 official_points=record["points"], official_played=record["matches"],
                                 official_gf=record["goals"], official_ga=record["opponentGoals"]))
        for raw in matches:
            cleaned = match(raw, league, year)
            fixtures.append(cleaned)
            by_match_date.append((cleaned["kickoff_utc"], raw))
            all_goals[cleaned["match_id"]].extend(goals(raw))
    for _, raw in sorted(by_match_date, key=lambda record: record[0]):
        for side in ("team1", "team2"):
            club = team(raw[side])
            teams[club["team_id"]] = club
        location = raw.get("location") or {}
        if location.get("locationID"):
            venue_id = location["locationID"]
            venues[venue_id] = dict(venue_id=venue_id, city=location.get("locationCity"),
                                    stadium=location.get("locationStadium"))
    leagues = [dict(league_shortcut=league, league_name=name, tier=tier)
               for league, name, tier in (("bl1", "1. Fußball-Bundesliga", 1),
                                          ("bl2", "2. Fußball-Bundesliga", 2))]
    return dict(leagues=leagues, seasons=seasons, teams=list(teams.values()),
                venues=list(venues.values()), matches=fixtures, goals=all_goals,
                official=official, snapshots=snapshots)


