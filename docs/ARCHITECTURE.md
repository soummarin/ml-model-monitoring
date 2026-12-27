# Architecture

ModelPulse is a modular monolith. One Python package runs as three processes (API, worker and Kafka
consumer) that share one database schema and one set of services.

## Layers

| Layer | Location | Responsibility |
| --- | --- | --- |
| API | `modelpulse/api` | HTTP, authentication, roles, response shapes |
| Services | `modelpulse/services` | Registry, ingestion, evaluation, monitoring, alerts, reports |
| Engines | `modelpulse/engines` | Statistics, metrics, drift, anomalies, SHAP. Pure functions with no I/O |
| Processes | `worker.py`, `stream.py`, `cli.py` | Job execution, Kafka, commands |

Dependencies point downward only. Engines never touch the database, which is why their results can
be tested against hand calculations and reference libraries.

## Data flow

```mermaid
sequenceDiagram
  participant S as Model service
  participant A as API or consumer
  participant P as PostgreSQL
  participant W as Worker
  participant U as User
  S->>A: prediction event
  A->>A: validate against the reference schema
  A->>P: insert, skipping known prediction ids
  S->>A: ground-truth label, later
  A->>P: update the stored prediction
  U->>A: request a run (or Airflow does)
  A->>P: insert a queued run
  W->>P: claim it with SKIP LOCKED
  W->>W: performance, drift, prediction drift, anomalies
  W->>P: results and alerts in one transaction
  U->>A: view results, acknowledge, create a report
```

## Database schema

```mermaid
erDiagram
  models ||--o{ model_versions : has
  models ||--o{ datasets : owns
  models ||--o{ alert_rules : configures
  datasets ||--o{ model_versions : "is reference for"
  model_versions ||--o{ predictions : makes
  model_versions ||--o{ monitoring_runs : "is evaluated by"
  model_versions ||--o| global_explanations : caches
  model_versions ||--o{ ingestion_failures : rejects
  model_versions ||--o{ alerts : raises
  monitoring_runs ||--o{ feature_drift : contains
  monitoring_runs ||--o{ anomalies : finds
  monitoring_runs ||--o{ reports : "is summarised by"
  monitoring_runs |o--o{ alerts : triggers
  predictions ||--o{ anomalies : "is flagged as"
  alerts ||--o{ alert_events : records
  users ||--o{ api_keys : creates

  predictions {
    bigint id PK
    uuid version_id FK
    text prediction_id "unique per version"
    timestamptz occurred_at
    jsonb features
    text predicted_label "classification"
    float predicted_value "regression"
    float confidence
    text actual_label "null until known"
    float actual_value "null until known"
    float latency_ms
    text source "api, batch or kafka"
  }
  monitoring_runs {
    uuid id PK
    text status "queued, running, succeeded, failed"
    timestamptz window_start
    timestamptz window_end
    jsonb config "settings used"
    text health
    jsonb performance
    jsonb data_drift
    jsonb prediction_drift
    jsonb anomaly_summary
    jsonb findings
  }
```

Predictions and labels are separate columns, so one can never be mistaken for the other. Results
whose shape depends on the test or task are stored as JSON. Anything filtered or joined on is a
column.

## Decisions

**PostgreSQL is the job queue.** Runs are claimed with `FOR UPDATE SKIP LOCKED`, so several workers
can share the queue. A run, its results and its alerts commit together, which a separate broker
could not guarantee. If a worker dies, its run is requeued after 15 minutes and fails after three
attempts.

**Kafka is at least once, and storage is idempotent.** The consumer commits offsets after the
database transaction. A unique constraint on version and prediction id turns redelivery into a
no-op. Events that can never succeed are recorded as ingestion failures and copied to a dead-letter
topic, so one bad event does not block a partition.

**Airflow only calls the public API.** Its DAG holds no database credentials and no monitoring
logic. It adds scheduling, per-model retries and history.

**Redis only holds rate-limit counters.** They are the one piece of state that API processes need to
share and can afford to lose. If Redis is down, limits fall back to one per process.

**Model files are treated as hostile.** Pickle is refused. skops files may contain only an
allow-list of types, and decision trees are checked for out-of-range node indices, because
scikit-learn's compiled prediction code trusts them. Every file must also score real reference rows
before it is accepted. Versions are immutable once a file is attached.

**ModelPulse decides, Evidently cross-checks.** Verdicts come from ModelPulse's own engine, because
it combines significance, effect size and multiple-test correction. Evidently receives the same
thresholds and provides an independent report for each run. A test checks that both agree.

**pandas stays below version 3**, because Evidently 0.7 imports pandas internals that version 3
removed.

## Security

| Concern | Measure |
| --- | --- |
| Passwords | Argon2id. Unknown accounts take the same time to reject as wrong passwords |
| Sessions | One-hour JWT, revoked by a password change or deactivation. Kept in session storage |
| API keys | Shown once and stored as SHA-256. The `ingest` role can only send events and labels |
| Roles | Viewer, engineer and admin, checked on every route. A test walks all routes without a token |
| Uploads | Streamed with a size limit and stored under generated names |
| Errors | Validation errors name the field but never repeat the submitted value |
| Logs | Structured JSON with request ids. Keys that look like credentials are redacted |
| Browser | Strict content security policy. Evidently reports run in a sandbox with no access to the app |
| Rate limits | 10 sign-in attempts a minute per account, and 1,200 requests a minute per address |

TLS is not included. Put a reverse proxy with TLS in front of `web` before exposing it.

## Main risks and how they are handled

| Risk | Handling |
| --- | --- |
| False alarms from testing many features | Benjamini-Hochberg correction plus a minimum effect size |
| Noise mistaken for a performance drop | The bootstrap interval must exclude the baseline |
| Baseline that is too optimistic | The interface and docs ask for held-out reference data |
| Dependency conflicts in the ML stack | A lock file for each language |
| Explanation of the wrong model | Each row is re-scored and compared with the recorded prediction |
