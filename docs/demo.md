# Ten-minute capstone demo

Start Streamlit with the populated PostgreSQL database. Use Bundesliga 2025/26 unless a step calls for a different selection. Keep the report and SQL result archive open so the audience can inspect the evidence.

| Time | Screen and action | What to explain |
| --- | --- | --- |
| 0:00–0:50 | Start on **Time Machine**. Move from matchday 34 to matchday 24. | The project collects both tiers for sixteen seasons. The table is rebuilt from goals and scores available at the selected round cutoff. |
| 0:50–2:00 | Open **Team Profile**, pick Bayern, and show career Elo and the latest results. | Rating updates use chronological pre-match strength, a fitted home bonus and a goal-difference multiplier. Five-match form is computed in SQL. |
| 2:00–3:00 | Use **Match Predictor** to select two different clubs. | Walk through three-way probabilities and the most likely scorelines. Reversing home and away changes the inputs. This view uses closing ratings for the selected season. |
| 3:00–4:20 | Open **Title Race** with round 24 selected. Toggle **Top four** and **Bottom three**. | Each round runs 10,000 draws. Bottom three includes the playoff place. The model keeps strengths fixed at the cutoff in each simulated remainder. |
| 4:20–5:45 | Show **Home Advantage** and scroll to the 2019/20 restart. | Compare the two leagues and distinguish attendance coverage from documented stadium policy. The estimated change is descriptive. |
| 5:45–7:10 | Open **Model Report Card**. Compare the baseline, calibration bins and expected points. | 2010/11–2018/19 fits the model and 2019/20–2025/26 measures its held-out performance. Lower Brier is better. The calibration markers scale by sample size. |
| 7:10–8:35 | In **Data Health**, select 2. Bundesliga and 2010/11. Open each tab. | Explain the all-zero source table, exact documented differences, goal and attendance warnings, and unchanged incremental load. |
| 8:35–9:30 | Point to the schema and the before/after query plans in the report. | Explain the raw-to-SQL path, atomic goal replacement, quality gate and the filtered rolling-form access path. |
| 9:30–10:00 | Return to **Title Race**. | Close with where the model helps, plus assumptions about schedule, fixture outcomes and playoff positions. |

If the database is unavailable during the presentation, use the report screenshots and the SQL evidence exports for the same sequence.

