# ModelPulse

ModelPulse monitors machine learning models after they are deployed. It stores predictions and
ground truth, compares production data with reference data, measures performance, explains
predictions and raises alerts when something changes.

![Overview: each bar is one monitoring window, and taller means more severe](docs/screenshots/overview.png)

## Demo

![Demo of the main pages](docs/demo/demo.gif)

Recorded from the app after running `modelpulse demo`: real public datasets and trained models, with shifted timestamps and one injected fault.

## What it does

| Area | Implementation |
| --- | --- |
| Registry | Models, immutable versions, reference data, model files with checksums |
| Ingestion | REST events and batches, CSV files, Kafka. All paths share one validator and are idempotent |
| Performance | Classification and regression metrics, time trends, bootstrap intervals, per-class results |
| Drift | KS, chi-square or Fisher's exact test, plus PSI or Jensen-Shannon effect size, corrected for many features |
| Anomalies | Range, unseen-category and missing-value checks, and Isolation Forest. Every flag states its reason |
| Explainability | SHAP from the stored model file, global and per prediction, checked against the real model output |
| Alerts | Six rule types with severity, deduplication, acknowledgement, resolution and history |
| Reports | Built only from stored results, viewable in the app or as Markdown |
| Comparison | Two versions on the same requests, with an interval for the difference |

Three design choices matter most:

- **A feature is called drifted only when the change is statistically significant and large enough
  to matter.** With enough rows, a p-value alone flags everything.
- **Missing labels are shown as missing.** No performance number appears without ground truth.
- **Pickle files are refused.** Loading one can run arbitrary code, so models are uploaded as
  [skops](https://skops.readthedocs.io) or native XGBoost files, which are checked first.

[docs/MONITORING.md](docs/MONITORING.md) explains every method, threshold and default.

## Architecture

```mermaid
flowchart LR
  client[Model services] -->|REST or CSV| api[FastAPI]
  client -->|events| kafka[(Kafka)] --> consumer[Consumer]
  browser[React app] --> api
  airflow[Airflow] -->|public API| api
  api --> pg[(PostgreSQL)]
  consumer --> pg
  worker[Monitoring worker] <-->|job queue and results| pg
  api --> files[(File storage)]
  worker --> files
  api -.->|rate limits| redis[(Redis)]
```

Python 3.12, FastAPI, SQLAlchemy, PostgreSQL, scikit-learn, XGBoost, SHAP, SciPy, Evidently,
React 19, TypeScript, Tailwind CSS, Recharts and TanStack Query. Kafka, Airflow and Redis are
optional. [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) covers the decisions, data flow and
database schema.

## Quick start with Docker

Requires Docker with Compose v2.24 or newer.

```bash
cp .env.example .env
# Edit .env: set the secret key, database password and admin password.
docker compose up --build -d --wait web worker
docker compose --profile demo run --rm demo
```

Open <http://localhost:8080> and sign in with the admin account from `.env`. The demo needs
internet access to download its two public datasets, and takes about a minute.

Optional services:

```bash
# Kafka ingestion. First set MODELPULSE_KAFKA_BOOTSTRAP_SERVERS=kafka:9092 in .env.
docker compose --profile streaming up -d

# Daily scheduling. First create an engineer key in Settings and set MODELPULSE_API_KEY in .env.
docker compose --profile airflow up -d
```

Airflow runs at <http://localhost:8081>. Its generated admin password is in
`docker compose logs airflow`.

## Local development

Requires [uv](https://docs.astral.sh/uv/), Node.js 22.22 or newer and PostgreSQL 14 or newer.

```bash
psql -U postgres -c "CREATE ROLE modelpulse LOGIN PASSWORD 'modelpulse' CREATEDB" \
                 -c "CREATE DATABASE modelpulse OWNER modelpulse"
cp .env.example backend/.env    # set the secret key and admin password
make install
make db-upgrade                 # migrations, then the first admin
```

Then run each of these in its own terminal:

```bash
make api       # http://localhost:8000, API docs at /api/docs
make worker    # executes monitoring runs
make web       # http://localhost:5173
make demo      # once, with the API and worker running
```

### Configuration

Every backend setting is an environment variable that starts with `MODELPULSE_`. The full list with
defaults is in [`backend/modelpulse/config.py`](backend/modelpulse/config.py). There is no default
secret key, so the API does not start without one.

| Variable | Purpose |
| --- | --- |
| `MODELPULSE_SECRET_KEY` | Signs sessions. Required, at least 32 characters |
| `MODELPULSE_DATABASE_URL` | PostgreSQL address |
| `MODELPULSE_STORAGE_DIR` | Uploaded data and model files. The API and worker must share it |
| `MODELPULSE_REDIS_URL` | Shares rate limits between API processes |
| `MODELPULSE_KAFKA_BOOTSTRAP_SERVERS` | Turns on streaming |
| `MODELPULSE_CORS_ORIGINS` | Allowed browser origins, separated by commas |
| `MODELPULSE_MAX_UPLOAD_MB` | CSV size limit, 50 by default |

## The demo

`modelpulse demo` trains four models and loads everything through the public API, as an outside
client would.

| | `customer-churn` | `bike-demand` |
| --- | --- | --- |
| Task | Classification | Regression |
| Data | IBM Telco Customer Churn | UCI Bike Sharing, Washington DC |
| Versions | Logistic regression, XGBoost | Random forest, XGBoost |
| Holdout result | F1 0.617 and 0.617, ROC AUC 0.842 and 0.844 | RMSE 38.2 and 33.3, R² 0.919 and 0.938 |
| What happens | An **injected** fault changes four inputs from day 7 | Trained on 2011, then replays **real** 2012 rows |
| What it shows | Drift, anomalies, and a performance drop once labels arrive | Error more than triples two windows before any input drifts, because demand grew |

| Real | Synthetic |
| --- | --- |
| Both datasets, all four trained models, predictions, labels, measured latencies and all monitoring results | Event timestamps, which are shifted to end now, and the churn fault in `inject_fault` |

Each event records its origin in its metadata. Downloads are pinned to a commit and verified by
SHA-256. Data under `backend/tests` and `frontend/e2e` is synthetic and used only for tests.

## Tests

```bash
make test    # backend, against a real PostgreSQL database, then frontend
make lint    # ruff, mypy, ESLint, TypeScript, Prettier
make e2e     # full browser workflow against a running stack
```

The Kafka test uses librdkafka's built-in mock broker unless `MODELPULSE_TEST_KAFKA` names a real
one. [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) has the details.

## Sending predictions

```bash
curl -X POST "http://localhost:8000/api/v1/versions/$VERSION_ID/predictions" \
  -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
  -d '{"prediction_id": "order-1", "timestamp": "2026-01-15T10:00:00Z",
       "features": {"tenure": 12, "Contract": "Month-to-month"},
       "prediction": "Yes", "confidence": 0.81, "latency_ms": 4.2}'
```

Send every feature in the schema, with `null` for a missing value. When the outcome is known, post
it to `/versions/{id}/labels`. See [docs/API.md](docs/API.md), or `/api/docs` for the complete
interactive reference.

## Screenshots

| | |
| --- | --- |
| ![Data drift page](docs/screenshots/drift.png) | ![Performance of a classifier](docs/screenshots/performance-classification.png) |
| ![Performance of a regressor in the dark theme](docs/screenshots/performance-regression-dark.png) | ![SHAP explanations](docs/screenshots/explain.png) |

## Limitations

- **One workspace.** Every signed-in user sees every model. There is no per-team isolation.
- **Tabular models only**, with a fixed schema for each reference dataset.
- **Model files:** scikit-learn through skops and native XGBoost. `HistGradientBoosting` models are
  refused, because their tree structure is not checked for safety yet. A version without a model
  file can still be monitored, but not explained.
- **SHAP** covers scikit-learn linear models, trees, forests and gradient boosting, and XGBoost.
  Preprocessing that mixes columns, such as PCA, is refused instead of attributed wrongly.
- **Row cap.** A run evaluates at most the newest 50,000 predictions in its window, and a
  50,000-row CSV takes about half a minute to import. Predictions are not partitioned or expired.
- **Alerts stay in the app.** There are no email or webhook notifications.
- **Reports are deterministic.** There is no language model summary.
- **File storage is a shared directory**, so the API and worker need a common volume.

## Possible next steps

Webhook notifications, S3-compatible storage, partitioning and retention for predictions, drift
within segments, and single sign-on.

## Troubleshooting

| Symptom | Cause and fix |
| --- | --- |
| `secret_key: Field required` | Set `MODELPULSE_SECRET_KEY` in `backend/.env` |
| Runs stay in progress | The worker is not running. Start `make worker` or check `docker compose logs worker` |
| `No admin exists` | Set both `MODELPULSE_BOOTSTRAP_ADMIN_*` variables and rerun `make db-upgrade` |
| `/health/ready` returns 503 | The database is unreachable or not migrated |
| `Streaming is not configured` | Set `MODELPULSE_KAFKA_BOOTSTRAP_SERVERS` and restart the API |
| Demo stops with a checksum error | The download was incomplete. Run it again |
| Demo says a model already exists | It never overwrites. Use an empty database to reload it |

## Data sources

- IBM, *Telco Customer Churn* sample dataset.
- Fanaee-T and Gama (2013), *Bike Sharing Dataset*, UCI Machine Learning Repository.

The data is downloaded when the demo runs and is not part of this repository.
