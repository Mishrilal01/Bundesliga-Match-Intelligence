"""Chronological Elo, Poisson score probabilities and frozen test backtesting."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta
from heapq import heappop, heappush
from itertools import product
from math import log1p

import numpy as np
from scipy.stats import poisson, skellam

INITIAL = 1500.0
TRAIN_END = 2018
# The source has no final-whistle timestamp. Use a conservative result-availability proxy.
MATCH_DURATION = timedelta(hours=2, minutes=15)


@dataclass(frozen=True)
class Model:
    k_factor: float
    home_bonus: float
    neutral_mean: float


@dataclass(frozen=True)
class Fixture:
    match_id: int
    league: str
    year: int
    day: int
    kickoff: object
    home: int
    away: int
    home_goals: int | None
    away_goals: int | None
    finished: bool

    @property
    def scored(self):
        return self.finished and self.home_goals is not None and self.away_goals is not None

    @property
    def available(self):
        return self.kickoff + MATCH_DURATION


def schedule(rows):
    return [Fixture(r["match_id"], r["league_shortcut"], r["season_start_year"], r["matchday"],
                    r["kickoff_utc"], r["home_team_id"], r["away_team_id"], r["home_goals_ft"],
                    r["away_goals_ft"], r["is_finished"]) for r in rows]


def season_groups(fixtures):
    groups = defaultdict(list)
    for fixture in sorted(fixtures, key=lambda m: (m.kickoff, m.match_id)):
        groups[fixture.league, fixture.year].append(fixture)
    return groups


def goal_means(home, away, model):
    gap = np.clip((np.asarray(home) - np.asarray(away) + model.home_bonus) / 800, -.55, .55)
    return model.neutral_mean * 10 ** gap, model.neutral_mean * 10 ** (-gap)


def probabilities(home, away, model):
    """Return columns home, draw and away from the exact goal-difference distribution."""
    home_mean, away_mean = goal_means(home, away, model)
    away_win = skellam.cdf(-1, home_mean, away_mean)
    draw = skellam.pmf(0, home_mean, away_mean)
    return np.stack((1 - draw - away_win, draw, away_win), axis=-1)


def scorelines(home, away, model, maximum=7):
    home_mean, away_mean = goal_means(home, away, model)
    goals = np.arange(maximum + 1)
    return np.outer(poisson.pmf(goals, home_mean), poisson.pmf(goals, away_mean))


def teams_in(fixtures):
    return {team for fixture in fixtures for team in (fixture.home, fixture.away)}


def replay(fixtures, models):
    """Return pre-match ratings and the result-availability events for each season."""
    groups = season_groups(fixtures)
    closing = {}
    opening = {}
    records = {}
    events = {}
    for (league, year), matches in sorted(groups.items(), key=lambda entry: (entry[0][1], entry[0][0])):
        previous = closing.get((league, year - 1), {})
        teams = teams_in(matches)
        returning = [previous[team] for team in sorted(teams & previous.keys())]
        average = sum(returning) / len(returning) if returning else INITIAL
        promoted = teams_in(groups.get(("bl2", year - 1), ())) if league == "bl1" else set()
        state = {team: previous.get(team, average if team in promoted else INITIAL)
                 for team in teams}
        opening[league, year] = state.copy()
        events[league, year] = ledger = []
        pending = []
        model = models[league]

        def settle(until=None):
            while pending and (until is None or pending[0][0] < until):
                available, match_id, home, away, change = heappop(pending)
                state[home] += change
                state[away] -= change
                record = records[match_id]
                records[match_id] = (*record[:2], state[home], state[away])
                ledger.append((available, home, away, state[home], state[away]))

        for fixture in matches:
            settle(fixture.kickoff)
            if not fixture.scored:
                continue
            home, away = state[fixture.home], state[fixture.away]
            records[fixture.match_id] = (home, away, None, None)
            margin = fixture.home_goals - fixture.away_goals
            expected = 1 / (1 + 10 ** ((away - home - model.home_bonus) / 400))
            actual = 1.0 if margin > 0 else 0.0 if margin < 0 else 0.5
            multiplier = 1 + log1p(max(0, abs(margin) - 1))
            change = model.k_factor * multiplier * (actual - expected)
            heappush(pending, (fixture.available, fixture.match_id, fixture.home, fixture.away, change))
        settle()
        closing[league, year] = state
    return records, opening, events


def outcomes(matches):
    margin = np.array([m.home_goals - m.away_goals for m in matches])
    return np.column_stack((margin > 0, margin == 0, margin < 0)).astype(float)


def brier(probability, actual):
    return float(np.mean(np.sum((probability - actual) ** 2, axis=1)))


def fit(fixtures):
    """Select shared K and home bonus on training seasons only."""
    training = [m for m in fixtures if m.year <= TRAIN_END and m.scored]
    groups = {league: [m for m in training if m.league == league]
              for league in sorted({m.league for m in training})}
    actual = {league: outcomes(matches) for league, matches in groups.items()}
    neutral = {league: sum(m.home_goals + m.away_goals for m in matches) / (2 * len(matches))
               for league, matches in groups.items()}
    best = None
    for k, bonus in product((8, 12, 16, 20, 24, 32, 40), (0, 20, 40, 60, 80, 100)):
        candidates = {league: Model(k, bonus, mean) for league, mean in neutral.items()}
        ratings, _, _ = replay(training, candidates)
        scores = {}
        for league, matches in groups.items():
            before = np.array([ratings[m.match_id][:2] for m in matches])
            scores[league] = brier(probabilities(*before.T, candidates[league]), actual[league])
        pooled = sum(scores[league] * len(groups[league]) for league in groups) / len(training)
        if best is None or pooled < best[0]:
            best = pooled, candidates, scores
    _, models, scores = best
    baseline = {league: labels.mean(axis=0) for league, labels in actual.items()}
    return models, baseline, scores


def model_rows(fixtures, models, baseline, train_brier, records):
    config, ratings, predictions = [], [], []
    for league, model in models.items():
        base_home, base_draw, base_away = baseline[league].tolist()
        config.append(dict(league_shortcut=league, k_factor=model.k_factor, home_bonus=model.home_bonus,
                           neutral_mean=model.neutral_mean, baseline_home=base_home,
                           baseline_draw=base_draw, baseline_away=base_away,
                           train_brier=train_brier[league]))
        matches = [m for m in fixtures if m.league == league and m.scored]
        before = np.array([records[m.match_id][:2] for m in matches])
        for match, (p_home, p_draw, p_away) in zip(matches, probabilities(*before.T, model).tolist()):
            predictions.append(dict(match_id=match.match_id, p_home=p_home, p_draw=p_draw, p_away=p_away))
            home, away, after_home, after_away = records[match.match_id]
            for team, start, end in ((match.home, home, after_home), (match.away, away, after_away)):
                ratings.append(dict(team_id=team, match_id=match.match_id, rating_before=start,
                                    rating_after=end, k_factor=model.k_factor))
    return config, ratings, predictions

