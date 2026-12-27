CREATE INDEX IF NOT EXISTS fact_goal_match_idx ON fact_goal (match_id);
CREATE INDEX IF NOT EXISTS fact_match_season_day_idx
    ON fact_match (league_shortcut, season_start_year, matchday);
CREATE INDEX IF NOT EXISTS fact_match_kickoff_idx ON fact_match (kickoff_utc, match_id);
CREATE INDEX IF NOT EXISTS fact_match_home_form_idx
    ON fact_match (home_team_id, kickoff_utc, match_id)
    INCLUDE (league_shortcut, season_start_year, away_team_id, home_goals_ft, away_goals_ft)
    WHERE is_finished AND home_goals_ft IS NOT NULL;
CREATE INDEX IF NOT EXISTS fact_match_away_form_idx
    ON fact_match (away_team_id, kickoff_utc, match_id)
    INCLUDE (league_shortcut, season_start_year, home_team_id, home_goals_ft, away_goals_ft)
    WHERE is_finished AND home_goals_ft IS NOT NULL;
CREATE INDEX IF NOT EXISTS elo_rating_match_idx ON elo_rating (match_id);
CREATE INDEX IF NOT EXISTS sim_team_lookup_idx
    ON sim_results (league_shortcut, season_start_year, team_id, as_of_matchday);
