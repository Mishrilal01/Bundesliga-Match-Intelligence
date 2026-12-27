-- Q01 | Rebuilt final tables and champions
SELECT s.league_shortcut,s.season_start_year,s.table_rank,t.team_name,s.played,s.wins,s.draws,s.losses,
       s.gf,s.ga,s.gd,s.points,s.table_rank=1 AS champion
FROM season_standings s JOIN dim_team t USING (team_id)
ORDER BY 1,2,3;

-- Q02 | Seasonal outcomes and the lowest home win rate by division
SELECT *,DENSE_RANK() OVER (PARTITION BY league_shortcut ORDER BY home_win) = 1 AS lowest_home_win
FROM home_outcomes ORDER BY league_shortcut,season_start_year;

-- Q03 | Pandemic comparison and the attendance proxy
WITH samples AS (
    SELECT league_shortcut,season_start_year,'All fixtures'::TEXT AS sample,
           home_goals_ft>away_goals_ft AS home_win
    FROM fact_match WHERE season_start_year BETWEEN 2019 AND 2021
    AND is_finished AND home_goals_ft IS NOT NULL
    UNION ALL
    SELECT league_shortcut,season_start_year,CASE WHEN attendance>0 THEN 'Reported positive'
        WHEN attendance=0 THEN 'Reported zero' ELSE 'Missing attendance' END,
        home_goals_ft>away_goals_ft
    FROM fact_match WHERE season_start_year=2020 AND is_finished AND home_goals_ft IS NOT NULL
    UNION ALL
    SELECT league_shortcut,season_start_year,'Zero or missing proxy',
           home_goals_ft>away_goals_ft
    FROM fact_match WHERE season_start_year=2020 AND is_finished AND home_goals_ft IS NOT NULL
    AND COALESCE(attendance,0)=0
)
SELECT league_shortcut,season_start_year,sample,COUNT(*) AS matches,AVG(home_win::INT) AS home_win
FROM samples GROUP BY 1,2,3 ORDER BY 1,2,3;

-- Q04a | Goals per match
SELECT league_shortcut,season_start_year,COUNT(*) AS matches,
       AVG(home_goals_ft+away_goals_ft) AS goals_per_match
FROM fact_match WHERE is_finished AND home_goals_ft IS NOT NULL GROUP BY 1,2 ORDER BY 1,2;

-- Q04b | Goal events by 15-minute bucket
WITH buckets AS (
    SELECT league_shortcut,season_start_year,
           CASE WHEN minute IS NULL THEN 'Unknown'
                WHEN minute<=15 THEN '01–15' WHEN minute<=30 THEN '16–30'
                WHEN minute<=45 THEN '31–45+' WHEN minute<=60 THEN '46–60'
                WHEN minute<=75 THEN '61–75' ELSE '76–90+' END AS bucket
    FROM fact_goal JOIN fact_match USING (match_id) WHERE is_finished
)
SELECT league_shortcut,season_start_year,bucket,COUNT(*) AS goals
FROM buckets GROUP BY 1,2,3 ORDER BY 1,2,3;

-- Q05a | Trailed at halftime and won
SELECT m.league_shortcut,m.season_start_year,m.matchday,m.match_id,m.kickoff_utc,
       t.team_name AS comeback_winner,m.ht_gf,m.ht_ga,m.gf,m.ga
FROM fact_team_match m JOIN dim_team t USING (team_id)
WHERE m.ht_gf<m.ht_ga AND m.points=3 ORDER BY m.kickoff_utc,m.match_id;

-- Q05b | Half-time lead conversion
SELECT league_shortcut,is_home,COUNT(*) AS halftime_leads,
       COUNT(*) FILTER (WHERE points=3) AS converted,AVG((points=3)::INT) AS win_probability
FROM fact_team_match WHERE ht_gf>ht_ga GROUP BY 1,2 ORDER BY 1,2;

-- Q06 | Winners who overcame a deficit of at least two goals
WITH states AS (
    SELECT match_id,score_home_after-score_away_after AS margin
    FROM fact_goal JOIN reconciled_goal_match USING (match_id)
    UNION ALL
    SELECT match_id,home_goals_ht-away_goals_ht FROM fact_match WHERE home_goals_ht IS NOT NULL
), deficits AS (
    SELECT match_id,min(margin) AS min_margin,max(margin) AS max_margin FROM states GROUP BY 1
), winners AS (
    SELECT m.*,CASE WHEN is_home THEN -min_margin ELSE max_margin END AS deficit
    FROM fact_team_match m JOIN deficits d USING (match_id)
    WHERE points=3 AND CASE WHEN is_home THEN -min_margin ELSE max_margin END>=2
)
SELECT w.league_shortcut,w.season_start_year,w.matchday,w.match_id,t.team_name AS winner,
       o.team_name AS opponent,w.deficit,w.gf,w.ga
FROM winners w JOIN dim_team t USING (team_id) JOIN dim_team o ON o.team_id=w.opponent_id
ORDER BY deficit DESC,kickoff_utc,match_id;

-- Q07 | Late goals that changed the live result
WITH sequences AS (
    SELECT g.*,LAG(score_home_after,1,0::SMALLINT) OVER w AS prior_home,
           LAG(score_away_after,1,0::SMALLINT) OVER w AS prior_away
    FROM fact_goal g
    WINDOW w AS (PARTITION BY match_id ORDER BY score_home_after+score_away_after,goal_id)
)
SELECT m.league_shortcut,m.season_start_year,m.matchday,m.match_id,seq.goal_id,seq.minute,seq.scorer_name,
       prior_home,prior_away,score_home_after,score_away_after,
       SIGN(prior_home-prior_away) AS outcome_before,
       SIGN(score_home_after-score_away_after) AS outcome_after,
       SIGN(m.home_goals_ft-m.away_goals_ft)=SIGN(score_home_after-score_away_after) AS matched_final_outcome
FROM sequences seq JOIN fact_match m USING (match_id)
JOIN reconciled_goal_match r USING (match_id)
WHERE m.is_finished AND seq.minute>85 AND
      (seq.score_home_after-seq.prior_home,seq.score_away_after-seq.prior_away) IN ((1,0),(0,1))
      AND SIGN(prior_home-prior_away)<>SIGN(score_home_after-score_away_after)
ORDER BY m.kickoff_utc,match_id,seq.score_home_after+seq.score_away_after;

-- Q08 | Top scorers and their penalty share
WITH totals AS (
    SELECT m.league_shortcut,m.season_start_year,g.scorer_id,
           CASE WHEN g.scorer_id IS NULL THEN lower(g.scorer_name) END AS fallback_name,
           (array_agg(g.scorer_name ORDER BY m.kickoff_utc DESC,g.goal_id DESC)
              FILTER (WHERE g.scorer_name IS NOT NULL))[1] AS scorer,
           COUNT(*) AS goals,COUNT(*) FILTER (WHERE g.is_penalty) AS penalties
    FROM fact_goal g JOIN fact_match m USING (match_id)
    WHERE m.is_finished AND NOT g.is_own_goal AND (g.scorer_id IS NOT NULL OR g.scorer_name IS NOT NULL)
    GROUP BY 1,2,3,4
), ranked AS (
    SELECT *,ROW_NUMBER() OVER (PARTITION BY league_shortcut,season_start_year
           ORDER BY goals DESC, scorer_id NULLS LAST, fallback_name) AS scorer_rank
    FROM totals
)
SELECT league_shortcut,season_start_year,scorer_rank,scorer_id,scorer,goals,penalties,
       penalties::NUMERIC/goals AS penalty_share
FROM ranked WHERE scorer_rank<=10 ORDER BY 1,2,3;

-- Q09a | Stadium attendance, known observations only
SELECT v.venue_id,v.stadium,v.city,COUNT(*) AS matches,COUNT(m.attendance) AS known,
       ROUND(AVG(m.attendance),1) AS average_attendance
FROM dim_venue v JOIN fact_match m USING (venue_id) WHERE m.is_finished
GROUP BY 1,2,3 ORDER BY average_attendance DESC NULLS LAST,v.venue_id;

-- Q09b | Attendance and home points correlation
SELECT m.league_shortcut,COUNT(m.attendance) AS attendance_observations,COUNT(*) AS matches,
       CORR(m.attendance,t.points) AS pearson_r
FROM fact_match m JOIN fact_team_match t USING (match_id)
WHERE t.is_home GROUP BY 1 ORDER BY 1;

-- Q10 | Highest-scoring matchdays, including ties
WITH days AS (
    SELECT league_shortcut,season_start_year,matchday,COUNT(*) AS matches,
           SUM(home_goals_ft+away_goals_ft) AS goals
    FROM fact_match WHERE is_finished AND home_goals_ft IS NOT NULL GROUP BY 1,2,3
)
SELECT *, 1 AS goal_rank
FROM days WHERE goals=(SELECT MAX(goals) FROM days) ORDER BY league_shortcut,season_start_year,matchday;

-- Q11 | Each unmatched API points total and exact reason
SELECT v.league_shortcut,v.season_start_year,t.team_name,v.official_points,v.computed_points,
       v.points_diff, o.official_played,e.reason
FROM table_validation v JOIN dim_team t USING (team_id)
JOIN official_table o USING (league_shortcut,season_start_year,team_id)
LEFT JOIN validation_exception e USING (league_shortcut,season_start_year,team_id)
WHERE v.points_diff<>0 ORDER BY v.league_shortcut,v.season_start_year,v.points_diff DESC,t.team_name;

-- Q12 | Goal-event reconciliation and main discrepancy categories
WITH events AS (SELECT match_id,count(*) n FROM fact_goal GROUP BY match_id),
counts AS (
    SELECT m.league_shortcut,m.home_goals_ft+m.away_goals_ft AS final_total,
           COALESCE(e.n,0) AS event_total,m.rejected_goals
    FROM fact_match m LEFT JOIN events e USING (match_id)
    WHERE m.is_finished AND m.home_goals_ft IS NOT NULL
)
SELECT league_shortcut,COUNT(*) AS matches,COUNT(*) FILTER (WHERE event_total<>final_total) AS mismatches,
       AVG((event_total<>final_total)::INT) AS fraction_mismatch,
       COUNT(*) FILTER (WHERE event_total=0 AND final_total>0) AS no_events,
       COUNT(*) FILTER (WHERE event_total>0 AND event_total<final_total) AS too_few_events,
       COUNT(*) FILTER (WHERE event_total>final_total) AS extra_events,
       SUM(rejected_goals) AS rejected_goal_records
FROM counts GROUP BY GROUPING SETS ((),(league_shortcut)) ORDER BY league_shortcut NULLS FIRST;

-- Q13 | Longest unbeaten streak per club, gaps and islands
WITH sequence AS (
    SELECT *,LAG(season_start_year) OVER w AS prior_season
    FROM fact_team_match WINDOW w AS (PARTITION BY team_id ORDER BY kickoff_utc,match_id)
), islands AS (
    SELECT *,SUM((points=0 OR COALESCE(season_start_year-prior_season,0)>1)::INT) OVER
           (PARTITION BY team_id ORDER BY kickoff_utc,match_id ROWS UNBOUNDED PRECEDING) AS island
    FROM sequence
), streaks AS (
    SELECT team_id,COUNT(*) AS matches,MIN(kickoff_utc) AS first_kickoff,MAX(kickoff_utc) AS last_kickoff
    FROM islands WHERE points>0 GROUP BY team_id,island
), best AS (
    SELECT *,ROW_NUMBER() OVER (PARTITION BY team_id ORDER BY matches DESC,first_kickoff) AS rank
    FROM streaks
)
SELECT t.team_name,b.matches,b.first_kickoff,b.last_kickoff
FROM best b JOIN dim_team t USING (team_id) WHERE rank=1 ORDER BY b.matches DESC,t.team_name;

-- Q14 | Rolling points in each club's last five matches
SELECT * FROM rolling_form(NULL) ORDER BY team_id,kickoff_utc,match_id;

-- Q15 | Pre-promotion Elo versus first top-flight season points
SELECT upper.season_start_year,t.team_name,prev.rating_after AS pre_promotion_elo,
       prev.kickoff_utc AS last_lower_tier_match,upper.points AS first_bl1_points,upper.table_rank
FROM season_standings upper JOIN dim_team t USING (team_id)
JOIN LATERAL (
    SELECT e.rating_after,m.kickoff_utc FROM elo_rating e JOIN fact_match m USING (match_id)
    WHERE e.team_id=upper.team_id AND m.league_shortcut='bl2'
          AND m.season_start_year=upper.season_start_year-1
    ORDER BY m.kickoff_utc DESC,m.match_id DESC LIMIT 1
) prev ON true WHERE upper.league_shortcut='bl1' ORDER BY 1,2;

-- Q16 | Ten highest post-match Elo readings
SELECT t.team_name,m.league_shortcut,m.season_start_year,m.match_id,m.kickoff_utc,e.rating_after
FROM elo_rating e JOIN fact_match m USING (match_id) JOIN dim_team t USING (team_id)
ORDER BY rating_after DESC,m.kickoff_utc,e.team_id LIMIT 10;

-- Q17 | Test seasons and the stronger side's win rate
SELECT league_shortcut,COUNT(*) AS matches_with_favourite,
       COUNT(*) FILTER (WHERE (p_home>p_away AND actual_home=1)
                          OR (p_away>p_home AND actual_away=1)) AS favourites_won,
       AVG(CASE WHEN p_home>p_away THEN actual_home ELSE actual_away END) AS favourite_win_rate
FROM model_test WHERE abs(p_home-p_away)>1e-10 GROUP BY 1 ORDER BY 1;

-- Q18 | Indexed rolling-form probe. Run before and after sql/02_indexes.sql.
EXPLAIN (ANALYZE,BUFFERS) SELECT * FROM rolling_form(40) ORDER BY kickoff_utc,match_id;

-- Q19 | Actual and Elo expected points from the held-out match forecasts
WITH team_expectations AS (
    SELECT m.league_shortcut,m.season_start_year,x.team_id,
           3*x.win+p.p_draw AS expected_points,x.points
    FROM fact_match m JOIN match_prediction p USING (match_id)
    CROSS JOIN LATERAL (VALUES
        (m.home_team_id,p.p_home,CASE WHEN m.home_goals_ft>m.away_goals_ft THEN 3
                                     WHEN m.home_goals_ft=m.away_goals_ft THEN 1 ELSE 0 END),
        (m.away_team_id,p.p_away,CASE WHEN m.home_goals_ft<m.away_goals_ft THEN 3
                                     WHEN m.home_goals_ft=m.away_goals_ft THEN 1 ELSE 0 END)
    ) x(team_id,win,points) WHERE m.season_start_year>=2019
)
SELECT e.league_shortcut,e.season_start_year,t.team_name,SUM(e.points) AS actual_points,
       SUM(e.expected_points) AS expected_points,SUM(e.points-e.expected_points) AS points_above_model
FROM team_expectations e JOIN dim_team t USING (team_id)
GROUP BY 1,2,3 ORDER BY 1,2,points_above_model DESC;

-- Q20 | Held-out Brier performance
SELECT * FROM brier_report ORDER BY league_shortcut;

-- Q21 | Held-out probability calibration
SELECT * FROM calibration ORDER BY league_shortcut,outcome,bucket;



-- Q22 | Attendance-policy comparison surrounding the 2019/20 suspension
SELECT * FROM pandemic_crowd_windows ORDER BY league_shortcut,cohort;


-- Q23 | Held-out round 24 simulation accuracy against uniform position odds
SELECT * FROM sim_backtest ORDER BY league_shortcut;
