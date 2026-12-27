"""Reproducible vectorized Poisson season snapshots."""
from datetime import datetime, timezone

import numpy as np

from .model import goal_means, teams_in

N_SIMS = 10_000


def as_of(fixtures, day):
    """Cut off at the next scheduled round kickoff and exclude unavailable results."""
    if day not in range(35):
        raise ValueError("Matchday must be between 0 and 34.")
    following = [m.kickoff for m in fixtures if m.day > day]
    if following:
        cutoff = min(following)
    else:
        cutoff = min(datetime.now(timezone.utc), max(m.available for m in fixtures))
    return cutoff


def available_days(fixtures):
    played = [m.day for m in fixtures if m.scored]
    return range(max(played, default=0) + 1)


def simulate(fixtures, day, model, opening, events, n_sims=N_SIMS):
    teams = sorted(teams_in(fixtures))
    index = {team: i for i, team in enumerate(teams)}
    league, year = fixtures[0].league, fixtures[0].year
    cutoff = as_of(fixtures, day)
    state = opening.copy()
    for available, home, away, h_rating, a_rating in events:
        if day == 0 or available > cutoff:
            break
        state[home], state[away] = h_rating, a_rating
    known = [m for m in fixtures if day > 0 and m.scored and m.available <= cutoff]
    known_ids = {m.match_id for m in known}
    remaining = [m for m in fixtures if m.match_id not in known_ids]
    points = np.zeros((len(teams), n_sims), dtype=np.int16)
    goals_for = np.zeros_like(points)
    goal_diff = np.zeros_like(points)

    def add(match, home_goals, away_goals):
        h, a = index[match.home], index[match.away]
        points[h] += 3 * (home_goals > away_goals) + (home_goals == away_goals)
        points[a] += 3 * (away_goals > home_goals) + (home_goals == away_goals)
        goals_for[h] += home_goals
        goals_for[a] += away_goals
        margin = home_goals - away_goals
        goal_diff[h] += margin
        goal_diff[a] -= margin

    for match in known:
        add(match, match.home_goals, match.away_goals)
    rng = np.random.default_rng([int(league[-1]), year, day, 2026])
    for match in remaining:
        mean_home, mean_away = goal_means(state[match.home], state[match.away], model)
        home_goals = rng.poisson(mean_home, size=n_sims).astype(np.int16)
        away_goals = rng.poisson(mean_away, size=n_sims).astype(np.int16)
        add(match, home_goals, away_goals)

    # Stable team-ID fallback matches the SQL table specification.
    order = np.lexsort((-goals_for, -goal_diff, -points), axis=0)
    title = np.bincount(order[0], minlength=len(teams)) / n_sims
    top4 = np.bincount(order[:4].ravel(), minlength=len(teams)) / n_sims
    relegation = np.bincount(order[-3:].ravel(), minlength=len(teams)) / n_sims
    now = datetime.now(timezone.utc)
    return [dict(league_shortcut=league, season_start_year=year, as_of_matchday=day, team_id=team,
                 expected_points=float(points[i].mean()), p_title=float(title[i]),
                 p_top4=float(top4[i]), p_relegation=float(relegation[i]), n_sims=n_sims, run_at=now)
            for i, team in enumerate(teams)]

