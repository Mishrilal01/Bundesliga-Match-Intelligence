CREATE TABLE IF NOT EXISTS dim_league (
    league_shortcut VARCHAR(10) PRIMARY KEY CHECK (league_shortcut IN ('bl1','bl2')),
    league_name VARCHAR(100) NOT NULL,
    tier SMALLINT UNIQUE NOT NULL CHECK (tier IN (1,2))
);
CREATE TABLE IF NOT EXISTS dim_season (
    league_shortcut VARCHAR(10) REFERENCES dim_league,
    season_start_year SMALLINT CHECK (season_start_year BETWEEN 2010 AND 2025),
    match_count SMALLINT NOT NULL CHECK (match_count >= 0),
    finished_count SMALLINT NOT NULL CHECK (finished_count BETWEEN 0 AND match_count),
    is_complete BOOLEAN GENERATED ALWAYS AS (match_count = 306 AND finished_count = 306) STORED,
    PRIMARY KEY (league_shortcut, season_start_year)
);
CREATE TABLE IF NOT EXISTS dim_team (
    team_id INT PRIMARY KEY,
    team_name VARCHAR(100) NOT NULL,
    short_name VARCHAR(50),
    icon_url VARCHAR(300)
);
CREATE TABLE IF NOT EXISTS dim_venue (
    venue_id INT PRIMARY KEY,
    city VARCHAR(100),
    stadium VARCHAR(150)
);
CREATE TABLE IF NOT EXISTS fact_match (
    match_id INT PRIMARY KEY,
    league_shortcut VARCHAR(10) NOT NULL,
    season_start_year SMALLINT NOT NULL,
    matchday SMALLINT NOT NULL CHECK (matchday BETWEEN 1 AND 34),
    kickoff_utc TIMESTAMPTZ NOT NULL,
    home_team_id INT NOT NULL REFERENCES dim_team,
    away_team_id INT NOT NULL REFERENCES dim_team,
    home_goals_ht SMALLINT CHECK (home_goals_ht >= 0),
    away_goals_ht SMALLINT CHECK (away_goals_ht >= 0),
    home_goals_ft SMALLINT CHECK (home_goals_ft >= 0),
    away_goals_ft SMALLINT CHECK (away_goals_ft >= 0),
    is_finished BOOLEAN NOT NULL,
    attendance INT CHECK (attendance >= 0),
    venue_id INT REFERENCES dim_venue,
    last_update_utc TIMESTAMPTZ,
    rejected_goals SMALLINT NOT NULL CHECK (rejected_goals >= 0),
    payload_digest TEXT NOT NULL,
    FOREIGN KEY (league_shortcut, season_start_year) REFERENCES dim_season,
    CHECK (home_team_id <> away_team_id),
    CHECK ((home_goals_ht IS NULL) = (away_goals_ht IS NULL)),
    CHECK ((home_goals_ft IS NULL) = (away_goals_ft IS NULL)),
    UNIQUE (league_shortcut, season_start_year, home_team_id, away_team_id)
);
CREATE TABLE IF NOT EXISTS fact_goal (
    goal_id INT PRIMARY KEY,
    match_id INT NOT NULL REFERENCES fact_match ON DELETE CASCADE,
    minute SMALLINT CHECK (minute >= 0),
    scorer_id INT,
    scorer_name VARCHAR(100),
    score_home_after SMALLINT NOT NULL CHECK (score_home_after >= 0),
    score_away_after SMALLINT NOT NULL CHECK (score_away_after >= 0),
    is_penalty BOOLEAN NOT NULL,
    is_own_goal BOOLEAN NOT NULL,
    is_overtime BOOLEAN NOT NULL
);
CREATE TABLE IF NOT EXISTS official_table (
    league_shortcut VARCHAR(10),
    season_start_year SMALLINT,
    team_id INT REFERENCES dim_team,
    official_rank SMALLINT NOT NULL,
    official_points INT NOT NULL,
    official_played SMALLINT NOT NULL,
    official_gf SMALLINT NOT NULL,
    official_ga SMALLINT NOT NULL,
    PRIMARY KEY (league_shortcut, season_start_year, team_id),
    FOREIGN KEY (league_shortcut, season_start_year) REFERENCES dim_season
);
CREATE TABLE IF NOT EXISTS validation_exception (
    league_shortcut VARCHAR(10),
    season_start_year SMALLINT,
    team_id INT,
    expected_diff INT NOT NULL CHECK (expected_diff <> 0),
    reason TEXT NOT NULL,
    PRIMARY KEY (league_shortcut, season_start_year, team_id),
    FOREIGN KEY (league_shortcut, season_start_year, team_id) REFERENCES official_table ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS table_validation (
    league_shortcut VARCHAR(10),
    season_start_year SMALLINT,
    team_id INT,
    official_points INT NOT NULL,
    computed_points INT NOT NULL,
    points_diff INT GENERATED ALWAYS AS (computed_points - official_points) STORED,
    PRIMARY KEY (league_shortcut, season_start_year, team_id),
    FOREIGN KEY (league_shortcut, season_start_year, team_id) REFERENCES official_table ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS elo_rating (
    team_id INT REFERENCES dim_team,
    match_id INT REFERENCES fact_match ON DELETE CASCADE,
    rating_before DOUBLE PRECISION NOT NULL,
    rating_after DOUBLE PRECISION NOT NULL,
    k_factor DOUBLE PRECISION NOT NULL CHECK (k_factor > 0),
    PRIMARY KEY (team_id, match_id)
);
CREATE TABLE IF NOT EXISTS model_config (
    league_shortcut VARCHAR(10) PRIMARY KEY REFERENCES dim_league,
    k_factor DOUBLE PRECISION NOT NULL,
    home_bonus DOUBLE PRECISION NOT NULL,
    neutral_mean DOUBLE PRECISION NOT NULL,
    baseline_home DOUBLE PRECISION NOT NULL,
    baseline_draw DOUBLE PRECISION NOT NULL,
    baseline_away DOUBLE PRECISION NOT NULL,
    train_brier DOUBLE PRECISION NOT NULL
);
CREATE TABLE IF NOT EXISTS match_prediction (
    match_id INT PRIMARY KEY REFERENCES fact_match ON DELETE CASCADE,
    p_home DOUBLE PRECISION NOT NULL CHECK (p_home BETWEEN 0 AND 1),
    p_draw DOUBLE PRECISION NOT NULL CHECK (p_draw BETWEEN 0 AND 1),
    p_away DOUBLE PRECISION NOT NULL CHECK (p_away BETWEEN 0 AND 1),
    CHECK (abs(p_home + p_draw + p_away - 1) < 0.000001)
);
CREATE TABLE IF NOT EXISTS sim_results (
    league_shortcut VARCHAR(10),
    season_start_year SMALLINT,
    as_of_matchday SMALLINT CHECK (as_of_matchday BETWEEN 0 AND 34),
    team_id INT REFERENCES dim_team,
    expected_points NUMERIC(5,1) NOT NULL,
    p_title NUMERIC(5,4) NOT NULL CHECK (p_title BETWEEN 0 AND 1),
    p_top4 NUMERIC(5,4) NOT NULL CHECK (p_top4 BETWEEN 0 AND 1),
    p_relegation NUMERIC(5,4) NOT NULL CHECK (p_relegation BETWEEN 0 AND 1),
    n_sims INT NOT NULL CHECK (n_sims > 0),
    run_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (league_shortcut, season_start_year, as_of_matchday, team_id),
    FOREIGN KEY (league_shortcut, season_start_year) REFERENCES dim_season
);
CREATE TABLE IF NOT EXISTS source_snapshot (
    league_shortcut VARCHAR(10),
    season_start_year SMALLINT,
    match_digest TEXT NOT NULL,
    table_digest TEXT NOT NULL,
    PRIMARY KEY (league_shortcut, season_start_year),
    FOREIGN KEY (league_shortcut, season_start_year) REFERENCES dim_season
);
CREATE TABLE IF NOT EXISTS etl_run_log (
    run_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    pipeline_step VARCHAR(100) NOT NULL,
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ,
    status VARCHAR(20) NOT NULL CHECK (status IN ('RUNNING','SUCCESS','FAILED')),
    rows_extracted INT,
    rows_loaded INT,
    watermark TEXT,
    error_message TEXT
);
CREATE TABLE IF NOT EXISTS dq_results (
    check_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id BIGINT REFERENCES etl_run_log(run_id),
    rule_name VARCHAR(150) NOT NULL,
    table_name VARCHAR(100) NOT NULL,
    severity VARCHAR(10) NOT NULL CHECK (severity IN ('ERROR','WARN')),
    passed BOOLEAN NOT NULL,
    failed_rows INT NOT NULL DEFAULT 0,
    checked_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE OR REPLACE VIEW fact_team_match AS
SELECT m.match_id, m.league_shortcut, m.season_start_year, m.matchday, m.kickoff_utc,
       t.team_id, t.opponent_id, t.is_home, t.gf, t.ga, t.ht_gf, t.ht_ga,
       CASE WHEN gf > ga THEN 3 WHEN gf = ga THEN 1 ELSE 0 END AS points
FROM fact_match m
CROSS JOIN LATERAL (VALUES
    (home_team_id, away_team_id, true, home_goals_ft, away_goals_ft, home_goals_ht, away_goals_ht),
    (away_team_id, home_team_id, false, away_goals_ft, home_goals_ft, away_goals_ht, home_goals_ht)
) t(team_id, opponent_id, is_home, gf, ga, ht_gf, ht_ga)
WHERE m.is_finished AND m.home_goals_ft IS NOT NULL;

CREATE OR REPLACE VIEW season_fixture_team AS
SELECT DISTINCT league_shortcut, season_start_year, team_id
FROM fact_match CROSS JOIN LATERAL (VALUES (home_team_id), (away_team_id)) teams(team_id);

CREATE OR REPLACE FUNCTION standings_at(selected_league TEXT, selected_season INT, selected_day INT)
RETURNS TABLE (table_rank BIGINT, team_id INT, played BIGINT, wins BIGINT, draws BIGINT,
               losses BIGINT, gf BIGINT, ga BIGINT, gd BIGINT, points BIGINT)
LANGUAGE SQL STABLE AS $$
    WITH cutoff AS (
        SELECT MIN(kickoff_utc) AS next_kickoff FROM fact_match
        WHERE league_shortcut=selected_league AND season_start_year=selected_season
          AND matchday>selected_day
    ), totals AS (
        SELECT s.team_id, COUNT(t.match_id) AS played,
               COUNT(*) FILTER (WHERE t.points = 3) AS wins,
               COUNT(*) FILTER (WHERE t.points = 1) AS draws,
               COUNT(*) FILTER (WHERE t.points = 0) AS losses,
               COALESCE(SUM(t.gf),0) AS gf, COALESCE(SUM(t.ga),0) AS ga,
               COALESCE(SUM(t.gf-t.ga),0) AS gd, COALESCE(SUM(t.points),0) AS points
        FROM season_fixture_team s CROSS JOIN cutoff c
        LEFT JOIN fact_team_match t ON (t.league_shortcut,t.season_start_year,t.team_id) =
             (s.league_shortcut,s.season_start_year,s.team_id) AND selected_day>0
             AND (c.next_kickoff IS NULL OR t.kickoff_utc + INTERVAL '135 minutes' <= c.next_kickoff)
        WHERE s.league_shortcut = selected_league AND s.season_start_year = selected_season
        GROUP BY s.team_id
    )
    SELECT ROW_NUMBER() OVER (ORDER BY points DESC, gd DESC, gf DESC, team_id), totals.*
    FROM totals
$$;

CREATE OR REPLACE VIEW season_standings AS
SELECT s.league_shortcut, s.season_start_year, t.*
FROM dim_season s CROSS JOIN LATERAL standings_at(s.league_shortcut,s.season_start_year,34) t;

CREATE OR REPLACE VIEW home_outcomes AS
SELECT league_shortcut, season_start_year, COUNT(*) AS matches,
       AVG((home_goals_ft > away_goals_ft)::INT) AS home_win,
       AVG((home_goals_ft = away_goals_ft)::INT) AS draw,
       AVG((home_goals_ft < away_goals_ft)::INT) AS away_win
FROM fact_match WHERE is_finished AND home_goals_ft IS NOT NULL
GROUP BY 1,2;

CREATE OR REPLACE VIEW model_test AS
SELECT m.league_shortcut, m.season_start_year, m.match_id, p.p_home, p.p_draw, p.p_away,
       c.baseline_home, c.baseline_draw, c.baseline_away,
       (m.home_goals_ft > m.away_goals_ft)::INT AS actual_home,
       (m.home_goals_ft = m.away_goals_ft)::INT AS actual_draw,
       (m.home_goals_ft < m.away_goals_ft)::INT AS actual_away
FROM match_prediction p JOIN fact_match m USING (match_id) JOIN model_config c USING (league_shortcut)
WHERE m.season_start_year BETWEEN 2019 AND 2025;

CREATE OR REPLACE VIEW brier_report AS
SELECT league_shortcut, COUNT(*) AS matches,
       AVG((p_home-actual_home)^2 + (p_draw-actual_draw)^2 + (p_away-actual_away)^2) AS elo_brier,
       AVG((baseline_home-actual_home)^2 + (baseline_draw-actual_draw)^2
           + (baseline_away-actual_away)^2) AS baseline_brier
FROM model_test GROUP BY league_shortcut;

CREATE OR REPLACE VIEW calibration AS
WITH predictions AS (
    SELECT league_shortcut, outcome, probability, actual,
           LEAST(9, FLOOR(probability*10)::INT) AS bucket
    FROM model_test CROSS JOIN LATERAL (VALUES ('Home',p_home,actual_home),
        ('Draw',p_draw,actual_draw), ('Away',p_away,actual_away)) p(outcome,probability,actual)
)
SELECT league_shortcut,outcome,bucket,COUNT(*) AS samples,AVG(probability) AS predicted,
       AVG(actual) AS observed
FROM predictions GROUP BY 1,2,3;


CREATE OR REPLACE FUNCTION rolling_form(selected_team INT DEFAULT NULL)
RETURNS TABLE (team_id INT, league_shortcut VARCHAR, season_start_year SMALLINT, match_id INT,
               kickoff_utc TIMESTAMPTZ, gf SMALLINT, ga SMALLINT, points INT, last_five_points BIGINT)
LANGUAGE SQL STABLE AS $$
    WITH fixtures AS (
        SELECT home_team_id AS team_id, league_shortcut,season_start_year,match_id,kickoff_utc,
               home_goals_ft AS gf,away_goals_ft AS ga
        FROM fact_match WHERE is_finished AND home_goals_ft IS NOT NULL
          AND (selected_team IS NULL OR home_team_id=selected_team)
        UNION ALL
        SELECT away_team_id,league_shortcut,season_start_year,match_id,kickoff_utc,away_goals_ft,home_goals_ft
        FROM fact_match WHERE is_finished AND home_goals_ft IS NOT NULL
          AND (selected_team IS NULL OR away_team_id=selected_team)
    ), scored AS (
        SELECT *, CASE WHEN gf>ga THEN 3 WHEN gf=ga THEN 1 ELSE 0 END AS points FROM fixtures
    )
    SELECT *,SUM(points) OVER (PARTITION BY team_id ORDER BY kickoff_utc,match_id
                              ROWS BETWEEN 4 PRECEDING AND CURRENT ROW)
    FROM scored
$$;



CREATE OR REPLACE VIEW pandemic_crowd_windows AS
SELECT league_shortcut,
       CASE WHEN kickoff_utc < '2020-03-11 00:00+01'::TIMESTAMPTZ
            THEN 'Before shutdown' ELSE 'Closed-door restart' END AS cohort,
       COUNT(*) AS matches, AVG((home_goals_ft>away_goals_ft)::INT) AS home_win
FROM fact_match
WHERE season_start_year=2019 AND is_finished AND home_goals_ft IS NOT NULL
      AND (kickoff_utc < '2020-03-11 00:00+01'::TIMESTAMPTZ
           OR kickoff_utc >= '2020-05-16 00:00+02'::TIMESTAMPTZ)
GROUP BY 1,2;

CREATE OR REPLACE VIEW reconciled_goal_match AS
WITH sequenced AS (
    SELECT g.*,LAG(score_home_after,1,0::SMALLINT) OVER w AS prior_home,
           LAG(score_away_after,1,0::SMALLINT) OVER w AS prior_away
    FROM fact_goal g WINDOW w AS (PARTITION BY match_id ORDER BY score_home_after+score_away_after,goal_id)
), totals AS (
    SELECT match_id,count(*) AS events,MAX(score_home_after) AS final_home,MAX(score_away_after) AS final_away,
           BOOL_AND((score_home_after-prior_home,score_away_after-prior_away) IN ((1,0),(0,1))) AS valid
    FROM sequenced GROUP BY match_id
)
SELECT m.match_id FROM fact_match m JOIN totals t USING (match_id)
WHERE m.is_finished AND t.valid AND t.events=m.home_goals_ft+m.away_goals_ft
      AND (t.final_home,t.final_away)=(m.home_goals_ft,m.away_goals_ft);

CREATE OR REPLACE VIEW sim_backtest AS
SELECT s.league_shortcut,COUNT(DISTINCT s.season_start_year) AS seasons,COUNT(*) AS club_seasons,
       AVG((p_title-(t.table_rank=1)::INT)^2) AS title_brier,
       AVG((1.0/18-(t.table_rank=1)::INT)^2) AS title_uniform,
       AVG((p_top4-(t.table_rank<=4)::INT)^2) AS top4_brier,
       AVG((4.0/18-(t.table_rank<=4)::INT)^2) AS top4_uniform,
       AVG((p_relegation-(t.table_rank>=16)::INT)^2) AS bottom3_brier,
       AVG((3.0/18-(t.table_rank>=16)::INT)^2) AS bottom3_uniform
FROM sim_results s JOIN season_standings t USING (league_shortcut,season_start_year,team_id)
JOIN dim_season d USING (league_shortcut,season_start_year)
WHERE s.as_of_matchday=24 AND s.season_start_year>=2019 AND d.is_complete
GROUP BY 1;
