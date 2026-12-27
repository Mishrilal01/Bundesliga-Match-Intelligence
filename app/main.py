"""Interactive, SQL-backed Bundesliga Match Intelligence dashboard."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
from sqlalchemy import text
import streamlit as st

from src.load import engine
from src.model import Model, probabilities, scorelines

st.set_page_config(page_title="Bundesliga Match Intelligence", page_icon="⚽",
                   layout="wide", initial_sidebar_state="expanded")

RED = "#B5253C"
INK = "#18243B"
TEAL = "#087E78"
SLATE = "#526680"
GOLD = "#BA741D"
LEAGUES = {"bl1": "Bundesliga", "bl2": "2. Bundesliga"}
PAGES = ("Time Machine", "Team Profile", "Match Predictor", "Title Race",
         "Home Advantage", "Model Report Card", "Data Health")

st.markdown("""
<style>
[data-testid="stAppViewContainer"] {background: #f5f7fb;}
[data-testid="stHeader"] {background: rgba(245,247,251,.92);}
[data-testid="stSidebar"] {border-right: 1px solid #e1e6ee;}
[data-testid="stMetric"] {background: white; border: 1px solid #e1e6ee;
  border-radius: 14px; padding: .85rem 1rem;}
.block-container {max-width: 1380px; padding-top: 2.5rem;}
h1, h2, h3 {letter-spacing: -.035em;}
header + div {scroll-margin-top: 3rem;}
</style>
""", unsafe_allow_html=True)


@st.cache_resource
def database():
    return engine()


@st.cache_data(ttl=120, show_spinner=False)
def query(sql, **parameters):
    with database().connect() as conn:
        return pd.read_sql(text(sql), conn, params=parameters)


def season_name(year):
    return f"{year}/{str(year+1)[-2:]}"


def chart(fig, y_percent=False, height=390):
    fig.update_layout(template="plotly_white", height=height, margin=dict(l=12,r=12,t=22,b=14),
                      font=dict(family="Arial", color=INK), paper_bgcolor="white",
                      legend_title_text="", legend_orientation="h", legend_y=-.19)
    fig.update_yaxes(gridcolor="#e9edf4", tickformat=".0%" if y_percent else None)
    st.plotly_chart(fig, width="stretch", config={"displaylogo": False})


def results(frame, **formatting):
    st.dataframe(frame, hide_index=True, width="stretch",
                 column_config=formatting or None)


def season_clubs(league, year):
    clubs = query("""
        SELECT team_id,team_name FROM season_fixture_team JOIN dim_team USING (team_id)
        WHERE league_shortcut=:league AND season_start_year=:year ORDER BY team_name
    """, league=league, year=year)
    return dict(zip(clubs.team_id, clubs.team_name))


def time_machine(league, year):
    st.caption("Rebuild the table from scored fixtures at each historical round cutoff.")
    day = st.slider("Matchday", 0, 34, 34, help="0 shows the preseason table.")
    table = query("""
        SELECT table_rank AS "Pos",team_name AS "Club",played AS "P",wins AS "W",draws AS "D",
               losses AS "L",gf AS "GF",ga AS "GA",gd AS "GD",points AS "Pts"
        FROM standings_at(:league,:year,:day) JOIN dim_team USING (team_id) ORDER BY table_rank
    """, league=league, year=year, day=day)
    if table.empty:
        st.info("There are no fixtures for this selection.")
        return
    cols = st.columns(3)
    cols[0].metric("Leader", table.iloc[0]["Club"] if day else "Preseason")
    cols[1].metric("Fixtures counted", int(table.P.sum() / 2))
    cols[2].metric("Goals scored", int(table.GF.sum()))
    results(table, Pts=st.column_config.ProgressColumn("Pts", min_value=0,
            max_value=max(3, int(table.Pts.max())), format="%d"))
    st.caption("Ranking uses points, goal difference and goals scored. Equal teams are ordered by team ID.")
    if league == "bl2" and year == 2010:
        st.warning("This fixture-based table excludes administrative deductions. The archived OpenLigaDB table returns zero for all clubs.")


def team_profile(league, year):
    clubs = season_clubs(league, year)
    team = st.selectbox("Club", clubs.keys(), format_func=clubs.__getitem__)
    career = query("""
        SELECT e.rating_after AS "Elo",m.kickoff_utc AS "Date",m.league_shortcut AS "Tier"
        FROM elo_rating e JOIN fact_match m USING (match_id)
        WHERE e.team_id=:team ORDER BY m.kickoff_utc,m.match_id
    """, team=team)
    season = query("""
        SELECT is_home,COUNT(*) AS played,SUM(points) AS points
        FROM fact_team_match WHERE team_id=:team AND league_shortcut=:league
          AND season_start_year=:year GROUP BY is_home
    """, team=team, league=league, year=year)
    last = query("""
        SELECT f.kickoff_utc::date AS "Date",d.team_name AS "Opponent",
               CASE WHEN f.is_home THEN 'Home' ELSE 'Away' END AS "Venue",
               f.gf || '–' || f.ga AS "Score",f.points AS "Pts",r.last_five_points AS "Last five"
        FROM fact_team_match f JOIN dim_team d ON d.team_id=f.opponent_id
        JOIN rolling_form(:team) r ON r.team_id=f.team_id AND r.match_id=f.match_id
        WHERE f.team_id=:team AND f.league_shortcut=:league AND f.season_start_year=:year
        ORDER BY f.kickoff_utc DESC,f.match_id DESC LIMIT 10
    """, team=team, league=league, year=year)
    cols = st.columns(3)
    cols[0].metric("Peak career Elo", f"{career.Elo.max():.0f}" if not career.empty else "—")
    for col, home in zip(cols[1:], [True, False]):
        points = season.loc[season.is_home == home, "points"].sum()
        col.metric("Home points" if home else "Away points", int(points))
    st.subheader("Elo history")
    career["Tier"] = career["Tier"].map(LEAGUES)
    fig = px.scatter(career, x="Date", y="Elo", color="Tier",
                     color_discrete_map={LEAGUES["bl1"]: RED, LEAGUES["bl2"]: TEAL})
    fig.update_traces(marker_size=4)
    fig.add_hline(y=1500, line_dash="dot", line_color=SLATE)
    chart(fig)
    st.subheader("Last 10 results in selected season")
    results(last)


def predictor(league, year):
    clubs = season_clubs(league, year)
    left, right = st.columns(2)
    home = left.selectbox("Home club", clubs.keys(), format_func=clubs.__getitem__)
    away = right.selectbox("Away club", [club for club in clubs if club != home],
                           format_func=clubs.__getitem__)
    config = query("SELECT * FROM model_config WHERE league_shortcut=:league", league=league)
    estimates = query("""
        SELECT DISTINCT ON (e.team_id) e.team_id,e.rating_after,m.kickoff_utc
        FROM elo_rating e JOIN fact_match m USING (match_id)
        WHERE e.team_id IN (:home,:away) AND m.league_shortcut=:league AND m.season_start_year=:year
        ORDER BY e.team_id,m.kickoff_utc DESC,m.match_id DESC
    """, league=league, year=year, home=home, away=away)
    if config.empty or len(estimates) != 2:
        st.info("Run the pipeline to make team ratings available.")
        return
    lookup = estimates.set_index("team_id").rating_after
    params = config.iloc[0]
    model = Model(params.k_factor, params.home_bonus, params.neutral_mean)
    forecast = probabilities(lookup[home], lookup[away], model)
    for column, label, chance in zip(st.columns(3), ("Home win", "Draw", "Away win"), forecast):
        column.metric(label, f"{chance:.1%}")
    st.caption(f"Hypothetical fixture using the clubs’ closing {season_name(year)} ratings. "
               f"{clubs[home]} {lookup[home]:.0f} Elo · {clubs[away]} {lookup[away]:.0f} Elo.")
    matrix = scorelines(lookup[home], lookup[away], model, 7)
    a, b = matrix.shape
    labels = [[f"{matrix[h,k]:.1%}" for h in range(a)] for k in range(b)]
    fig = go.Figure(go.Heatmap(z=matrix.T, x=list(range(a)), y=list(range(b)), text=labels,
                               texttemplate="%{text}", colorscale=[[0,"#eef3f8"],[1,RED]],
                               colorbar=dict(tickformat=".0%"),
                               hovertemplate="Home %{x} · Away %{y}<br>%{z:.2%}<extra></extra>"))
    fig.update_xaxes(title=f"{clubs[home]} goals", dtick=1)
    fig.update_yaxes(title=f"{clubs[away]} goals", dtick=1)
    chart(fig, height=420)
    ranked = sorted(((matrix[h,k],h,k) for h in range(a) for k in range(b)), reverse=True)[:3]
    st.caption("Most likely scorelines · " + "  /  ".join(f"{h}–{k} ({p:.1%})" for p,h,k in ranked))


def title_race(league, year):
    history = query("""
        SELECT s.as_of_matchday AS "Round",t.team_name AS "Club",s.expected_points::float AS "Expected pts",
               s.p_title::float AS "Title",s.p_top4::float AS "Top four",s.p_relegation::float AS "Bottom three",
               s.n_sims
        FROM sim_results s JOIN dim_team t USING (team_id)
        WHERE league_shortcut=:league AND season_start_year=:year ORDER BY 1,3 DESC,2
    """, league=league, year=year)
    if history.empty:
        st.info("Season simulations have not been published for this selection.")
        return
    maximum = int(history.Round.max())
    left, right = st.columns([1, 2])
    metric = left.radio("Forecast", ["Title", "Top four", "Bottom three"], horizontal=True)
    day = right.slider("Snapshot round", 0, maximum, min(24, maximum)) if maximum else 0
    snapshot = history[history.Round == day].sort_values([metric,"Expected pts"], ascending=False)
    clubs = st.multiselect("Clubs on chart", sorted(history.Club.unique()), list(snapshot.Club.iloc[:4]))
    if clubs:
        fig = px.line(history[history.Club.isin(clubs)], x="Round", y=metric, color="Club",
                      color_discrete_sequence=[RED,TEAL,SLATE,GOLD,"#684B8D","#397EAC"], markers=True)
        fig.add_vline(x=day, line_dash="dot", line_color=SLATE)
        chart(fig, y_percent=True)
    st.caption(f"{int(snapshot.n_sims.iloc[0]):,} simulations per round. Bottom three includes the playoff place.")
    results(snapshot.drop(columns=["n_sims","Round"]),
            **{m: st.column_config.NumberColumn(m, format="percent")
               for m in ["Title", "Top four", "Bottom three"]})


def advantage(league):
    history = query("""
        SELECT season_start_year AS year,home_win::float AS "Home",draw::float AS "Draw",
               away_win::float AS "Away",matches FROM home_outcomes
        WHERE league_shortcut=:league ORDER BY season_start_year
    """, league=league)
    if history.empty:
        return
    worst = history.loc[history.Home.idxmin()]
    pandemic = history[history.year == 2020].iloc[0]
    cols = st.columns(3)
    cols[0].metric("Lowest home win rate", f"{worst.Home:.1%}", season_name(int(worst.year)))
    cols[1].metric("2020/21 home wins", f"{pandemic.Home:.1%}")
    cols[2].metric("Fixtures observed", f"{history.matches.sum():,}")
    history["Season"] = history.year.map(season_name)
    fig = px.line(history, x="Season", y=["Home","Draw","Away"], markers=True,
                  labels={"value": "Share of matches", "variable": "Result"},
                  color_discrete_sequence=[RED,SLATE,TEAL])
    fig.add_annotation(x="2020/21", y=pandemic.Home, text="2020/21", showarrow=True, ay=-42)
    chart(fig, y_percent=True)
    st.subheader("Attendance context")
    cohorts = query("""
        SELECT season_start_year AS year, CASE
          WHEN season_start_year<>2020 THEN 'All fixtures'
          WHEN attendance>0 THEN 'Reported positive'
          WHEN attendance=0 THEN 'Reported zero'
          ELSE 'Missing attendance' END AS "Cohort", COUNT(*) AS "Matches",
          AVG((home_goals_ft>away_goals_ft)::int)::float AS "Home win rate"
        FROM fact_match WHERE league_shortcut=:league AND season_start_year BETWEEN 2019 AND 2021
        AND is_finished AND home_goals_ft IS NOT NULL GROUP BY 1,2 ORDER BY 1,2
    """, league=league)
    cohorts.insert(0, "Season", cohorts.pop("year").map(season_name))
    results(cohorts, **{"Home win rate": st.column_config.NumberColumn(format="percent")})
    st.caption("Unknown attendance is shown separately. Pandemic-season comparisons are descriptive.")
    policy = query("""SELECT cohort AS "Period",matches AS "Fixtures",home_win::float AS "Home win rate"
                     FROM pandemic_crowd_windows WHERE league_shortcut=:league ORDER BY cohort""",
                   league=league)
    st.subheader("2019/20 shutdown and closed-door restart")
    results(policy, **{"Home win rate": st.column_config.NumberColumn(format="percent")})


def report_card(league, year):
    metrics = query("SELECT * FROM brier_report WHERE league_shortcut=:league", league=league)
    if metrics.empty:
        st.info("Run the pipeline to publish the held-out report.")
        return
    m = metrics.iloc[0]
    cols = st.columns(3)
    cols[0].metric("Elo Brier score", f"{m.elo_brier:.4f}")
    cols[1].metric("Historical baseline", f"{m.baseline_brier:.4f}")
    cols[2].metric("Held-out matches", f"{m.matches:,}")
    st.caption("Lower is better. Fit on 2010/11–2018/19 and assessed on 2019/20–2025/26.")
    cal = query("""SELECT outcome AS "Outcome",bucket AS "Bucket",samples AS "Matches",
                 predicted::float AS "Predicted",observed::float AS "Observed" FROM calibration
                 WHERE league_shortcut=:league ORDER BY 1,2""", league=league)
    fig = px.scatter(cal, x="Predicted", y="Observed", size="Matches", color="Outcome",
                     color_discrete_map={"Home":RED,"Draw":SLATE,"Away":TEAL}, hover_data=["Bucket"])
    fig.add_shape(type="line",x0=0,x1=1,y0=0,y1=1,line=dict(color=SLATE,dash="dot"))
    fig.update_xaxes(tickformat=".0%",range=[0,1])
    fig.update_yaxes(range=[0,1])
    chart(fig,y_percent=True)
    with st.expander("Calibration table"):
        results(cal, Predicted=st.column_config.NumberColumn(format="percent"),
                Observed=st.column_config.NumberColumn(format="percent"))
    with st.expander("Round 24 season forecast backtest"):
        sim = query("SELECT * FROM sim_backtest WHERE league_shortcut=:league", league=league).iloc[0]
        st.caption(f"{int(sim.seasons)} held-out seasons. Binary Brier scores use each club as one observation.")
        results(pd.DataFrame({"Finish": ["Title", "Top four", "Bottom three"],
                              "Forecast": [sim.title_brier,sim.top4_brier,sim.bottom3_brier],
                              "Uniform odds": [sim.title_uniform,sim.top4_uniform,sim.bottom3_uniform]}),
                Forecast=st.column_config.NumberColumn(format="%.4f"),
                **{"Uniform odds": st.column_config.NumberColumn(format="%.4f")})
    if year >= 2019:
        st.subheader(f"Points versus match expectations · {season_name(year)}")
        expected = query("""
            SELECT t.team_name AS "Club",SUM(f.points) AS "Actual",
                   SUM(3*CASE WHEN f.is_home THEN p.p_home ELSE p.p_away END+p.p_draw) AS "Expected",
                   SUM(f.points-(3*CASE WHEN f.is_home THEN p.p_home ELSE p.p_away END+p.p_draw)) AS "Difference"
            FROM fact_team_match f JOIN match_prediction p USING (match_id) JOIN dim_team t USING (team_id)
            WHERE f.league_shortcut=:league AND f.season_start_year=:year GROUP BY 1 ORDER BY 4 DESC
        """, league=league, year=year)
        results(expected, Expected=st.column_config.NumberColumn(format="%.1f"),
                Difference=st.column_config.NumberColumn(format="%+.1f"))


def data_health(league, year):
    status = query("""
        SELECT COUNT(*) AS seasons, SUM(match_count)::int AS fixtures,
               COUNT(*) FILTER (WHERE is_complete) AS complete FROM dim_season
    """).iloc[0]
    cols = st.columns(3)
    cols[0].metric("Fixtures in warehouse", f"{status.fixtures or 0:,}")
    cols[1].metric("Complete league-seasons", f"{status.complete} of {status.seasons}")
    cols[2].metric("Active selection", season_name(year))
    exceptions, quality, pipeline = st.tabs(["Table reconciliation", "Quality checks", "Pipeline log"])
    with exceptions:
        issues = query("""
            SELECT t.team_name AS "Club",v.official_points AS "API pts",v.computed_points AS "Rebuilt pts",
                   v.points_diff AS "Difference",COALESCE(e.reason,'Unexplained') AS "Reason"
            FROM table_validation v JOIN dim_team t USING (team_id)
            LEFT JOIN validation_exception e USING (league_shortcut,season_start_year,team_id)
            WHERE v.league_shortcut=:league AND v.season_start_year=:year AND v.points_diff<>0
            ORDER BY abs(v.points_diff) DESC,t.team_name
        """, league=league, year=year)
        if issues.empty:
            st.success("No API points discrepancies in the selected league-season.")
        else:
            results(issues)
        coverage = query("""SELECT season_start_year AS "Season start",match_count AS "Fixtures",
                         finished_count AS "Finished",is_complete AS "Complete" FROM dim_season
                         WHERE league_shortcut=:league ORDER BY 1 DESC""", league=league)
        results(coverage)
    with quality:
        q = query("""
            SELECT DISTINCT ON (rule_name) rule_name AS "Rule",severity AS "Severity",passed AS "Passed",
                   failed_rows AS "Affected rows",checked_at AS "Checked at"
            FROM dq_results ORDER BY rule_name,checked_at DESC,check_id DESC
        """)
        results(q.sort_values(["Passed","Severity","Rule"]))
    with pipeline:
        results(query("""
            SELECT run_id AS "Run",pipeline_step AS "Step",status AS "Status",started_at AS "Started",
                   ROUND(EXTRACT(EPOCH FROM finished_at-started_at)::numeric,2) AS "Seconds",
                   rows_extracted AS "Read",rows_loaded AS "Written",error_message AS "Error"
            FROM etl_run_log ORDER BY run_id DESC LIMIT 36
        """))


try:
    seasons = query("SELECT league_shortcut,season_start_year FROM dim_season ORDER BY season_start_year DESC")
except Exception:
    st.error("PostgreSQL is unavailable or the schema is missing. Check DATABASE_URL and run the pipeline.")
    st.stop()
if seasons.empty:
    st.info("Run the pipeline to load the first season.")
    st.stop()

with st.sidebar:
    st.markdown("## Match Intelligence")
    st.caption("German league football · 2010/11–2025/26")
    page = st.radio("Dashboard", PAGES)
    league = st.selectbox("League", LEAGUES, format_func=LEAGUES.__getitem__)
    years = seasons.loc[seasons.league_shortcut == league,"season_start_year"].tolist()
    year = st.selectbox("Season", years, format_func=season_name)
    st.divider()
    st.markdown("[Data source · OpenLigaDB](https://www.openligadb.de/)")
    if st.button("Refresh SQL data", width="stretch"):
        query.clear()
        st.rerun()

st.caption(f"{LEAGUES[league]}  /  {season_name(year)}")
st.title(page)
if page == "Time Machine":
    time_machine(league, year)
elif page == "Team Profile":
    team_profile(league, year)
elif page == "Match Predictor":
    predictor(league, year)
elif page == "Title Race":
    title_race(league, year)
elif page == "Home Advantage":
    advantage(league)
elif page == "Model Report Card":
    report_card(league, year)
else:
    data_health(league, year)




