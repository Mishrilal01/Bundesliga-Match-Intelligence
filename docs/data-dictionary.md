# Schema and data dictionary

`sql/01_schema.sql` defines the exact column types, keys and checks. The warehouse uses one row per match and one row per usable goal event. Two views reshape fixtures for analysis without duplicating base facts.

```mermaid
erDiagram
    DIM_LEAGUE ||--o{ DIM_SEASON : includes
    DIM_SEASON ||--o{ FACT_MATCH : schedules
    DIM_TEAM ||--o{ FACT_MATCH : home_or_away
    DIM_VENUE o|--o{ FACT_MATCH : hosts
    FACT_MATCH ||--o{ FACT_GOAL : records
    FACT_MATCH ||--o{ ELO_RATING : rates
    FACT_MATCH ||--o| MATCH_PREDICTION : forecasts
    DIM_TEAM ||--o{ ELO_RATING : receives
    DIM_SEASON ||--o{ OFFICIAL_TABLE : reports
    DIM_TEAM ||--o{ OFFICIAL_TABLE : appears_in
    OFFICIAL_TABLE ||--o| TABLE_VALIDATION : reconciles
    OFFICIAL_TABLE ||--o| VALIDATION_EXCEPTION : documents
    DIM_SEASON ||--o{ SIM_RESULTS : snapshots
    DIM_TEAM ||--o{ SIM_RESULTS : forecasts
    DIM_SEASON ||--o| SOURCE_SNAPSHOT : tracks
    DIM_LEAGUE ||--o| MODEL_CONFIG : calibrates
    ETL_RUN_LOG ||--o{ DQ_RESULTS : records
```

| Relation | Grain and key | Column meanings |
| --- | --- | --- |
| `dim_league` | One division, `league_shortcut` | Original base league name and tier |
| `dim_season` | League and start year | Fixture count, finished count and computed 306-finished completeness flag |
| `dim_team` | Club, `team_id` | Latest observed official name, short name and badge URL metadata |
| `dim_venue` | Source location, `venue_id` | City and stadium as supplied. Venue IDs may represent spelling variants of the same site |
| `fact_match` | OpenLigaDB match, `match_id` | League-season, round, UTC kickoff, clubs, halftime and final goal counts, finished flag, nullable attendance/venue/update timestamp, rejected goal count and source payload fingerprint |
| `fact_goal` | OpenLigaDB goal, `goal_id` | Parent fixture, nullable minute and scorer, cumulative home and away scores, penalty, own-goal and added-time flags |
| `official_table` | League-season-club | Raw table order and reported played games, points, goals for and goals against |
| `table_validation` | League-season-club | Reported points, reconstructed points and generated difference |
| `validation_exception` | League-season-club | Expected exact nonzero difference and documented source diagnosis |
| `source_snapshot` | League-season | Match and standings payload fingerprints for incremental loads |
| `elo_rating` | Club and match | Rating before kickoff, rating after result settlement and the model K |
| `match_prediction` | Match | Pre-kickoff home-win, draw and away-win probabilities |
| `model_config` | League | Frozen K, home Elo bonus, neutral goal rate, three training baseline rates and training Brier |
| `sim_results` | League-season-round-club | Expected final points, title/top-four/bottom-three probabilities, simulation count and UTC run time |
| `etl_run_log` | Pipeline-step attempt | Step, start/end, status, read/written rows, execution mode and error |
| `dq_results` | Quality rule execution | Run foreign key, rule, table, severity, pass flag, failure count and check time |

| View or function | Meaning |
| --- | --- |
| `fact_team_match` | Home and away club perspectives on each scored match, including derived points |
| `season_fixture_team` | Distinct clubs with a scheduled fixture in the league-season |
| `standings_at(league, year, day)` | Historical league table using only fixtures available at the following round’s opening kickoff |
| `season_standings` | Final-position view of the same table at round 34 |
| `rolling_form(team_id)` | Current game plus four preceding games. A null club selects all clubs |
| `home_outcomes` and `pandemic_crowd_windows` | Outcome shares by season and by documented 2019/20 policy window |
| `model_test`, `brier_report`, `calibration` | Held-out outcome labels, scoring and probability reliability bins |

### Data conventions

- Seasons use their start year. For example, 2025 is 2025/26.
- Kickoffs use the source UTC timestamp. Where a timestamp has no offset, kickoff fallback and source update dates use Europe/Berlin local time. Match result availability is modeled as kickoff plus 135 minutes.
- Points equal three for a win, one for a draw and zero for a loss. Position uses points, goal difference, goals scored and a stable club ID tie-break. Administrative deductions and playoff results are outside the match-derived standings.
- Zero attendance is a reported value. Null attendance is unknown. Optional venues, scorer details, halftime results and minutes remain nullable.
- Four-decimal simulation odds use a fixed per-season and per-round seed and refer to the finish positions specified by the brief.

