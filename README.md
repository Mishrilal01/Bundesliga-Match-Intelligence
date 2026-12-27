# Bundesliga Match Intelligence

A PostgreSQL and Streamlit platform for exploring German football results, club strength, home advantage and season forecasts. The project covers the Bundesliga and 2. Bundesliga from 2010/11 through 2025/26.

## Run locally

Install Python 3.10 or later and PostgreSQL 16 or later. The provided Docker Compose file is the quickest way to start a new database. An existing PostgreSQL installation also works with the database URL set for that instance.

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
Copy-Item .env.example .env
docker compose up -d
.venv\Scripts\python -m src.pipeline --mode full --offline
.venv\Scripts\python -m streamlit run app/main.py
```

Use `--offline` with the cached submission bundle. For a fresh code checkout, omit `--offline` for the initial run to fetch the 32 season feeds and 32 standings responses. The app opens at [localhost:8501](http://localhost:8501). On macOS or Linux, replace `.venv\Scripts\python` with `.venv/bin/python` and use `cp .env.example .env`.

## Deploy to Streamlit Community Cloud

The dashboard requires a reachable PostgreSQL database; the PostgreSQL server on your computer is not accessible to Streamlit Cloud. Provision a hosted PostgreSQL database, then add its connection URL as `DATABASE_URL` in the app's Streamlit Cloud **Settings > Secrets**:

```toml
DATABASE_URL = "postgresql+psycopg2://USER:PASSWORD@HOST:PORT/DATABASE"
```

From a trusted local machine with the project dependencies installed, set `DATABASE_URL` to that same hosted database URL and run `.venv\Scripts\python -m src.pipeline --mode full --offline` to create the schema and load the bundled snapshots. Keep the connection URL private; do not commit it to the repository. Then deploy `app/main.py` from the repository root.

A full run rebuilds the warehouse and marts from the effective cached snapshots. A repeat incremental run on unchanged data performs checks and writes its audit rows while keeping warehouse and mart row counts stable. On an open season, incremental mode polls matchday change dates and downloads only new, unfinished or changed day payloads. Completed historical seasons use their cached snapshots. Use a new raw directory when deliberately collecting a fresh archive. Set `OPENLIGADB_CONTACT` to a contact address or project URL for online requests, and schedule the centralized refresh sparingly according to OpenLigaDB’s terms.

```powershell
.venv\Scripts\python -m src.pipeline --mode incremental
.venv\Scripts\python -m src.pipeline --mode incremental --offline --prefect
```

## Dashboard

| View | What it shows |
| --- | --- |
| Time Machine | Tables reconstructed at historical round cutoffs, including postponements |
| Team Profile | Cross-season Elo, home and away points, last 10 results and rolling form |
| Match Predictor | Three-way probabilities and a Poisson scoreline heatmap |
| Title Race | Title, top-four and bottom-three forecasts before kickoff and after each round |
| Home Advantage | Seasonal results, reported attendance and the 2019/20 closed-door restart |
| Model Report Card | Held-out Brier scores, calibration and actual versus expected points |
| Data Health | Validation exceptions, complete-season status, 23 checks and pipeline history |

## Verify and reproduce

```powershell
$env:RUN_POSTGRES_TESTS = "1"
.venv\Scripts\python -m pytest -q
.venv\Scripts\python -m src.evidence
```

The PostgreSQL test builds its hand-calculated fixture in a temporary test schema and rolls it back. The Streamlit test exercises all seven views. The evidence command executes each numbered SQL statement and benchmarks rolling form by dropping and recreating the two form indexes in one transaction. Run it on a local evaluation database.

The PostgreSQL 18 dump in the submission uses the custom format. Restore it into an empty database with PostgreSQL 18 or newer tools using `pg_restore --no-owner --no-privileges -d DATABASE_NAME bundesliga.dump`. For the provided PostgreSQL 16 Docker image, rebuild with the bundled raw snapshots and the pipeline above.

- [Technical report](output/pdf/bundesliga-match-intelligence.pdf)
- [Complete SQL analysis](sql/03_analysis_queries.sql)
- [SQL result exports](docs/evidence/sql_results.zip)
- [Schema and data dictionary](docs/data-dictionary.md)
- [API exploration notebook](docs/api-exploration.ipynb)
- [Ten-minute live demo](docs/demo.md)
- [OpenLigaDB data attribution and license](docs/DATA-LICENSE.txt)

OpenLigaDB provides the source data under ODbL 1.0. Its table endpoint is the comparison source for the warehouse. The report explains the archived 2010/11 2. Bundesliga exception. [OpenLigaDB API and Swagger](https://api.openligadb.de/) · [Provider terms](https://openligadb.de/en/terms-of-use)

