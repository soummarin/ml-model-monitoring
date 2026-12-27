# API

Base path: `/api/v1`. The interactive reference at `/api/docs` is generated from the code and is
always complete. This page covers the conventions and the main workflow.

## Authentication

| Client | Header | How to get it |
| --- | --- | --- |
| Person | `Authorization: Bearer <token>` | `POST /auth/login` with form fields `username` and `password` |
| Service | `X-API-Key: <key>` | An admin creates it in Settings or with `POST /api-keys` |

| Role | Can |
| --- | --- |
| `ingest` (keys only) | Send predictions and labels |
| `viewer` | Read everything except users and keys |
| `engineer` | Also manage models, data, runs, alerts and reports |
| `admin` | Also manage users and keys |

## Errors

Every error has the same shape. `details` lists individual problems when there are several.

```json
{"error": {"code": "invalid", "message": "2 of 50 events are invalid.",
           "details": [{"index": 3, "prediction_id": "a-3", "error": "missing features: age"}]}}
```

Codes: 401 not signed in, 403 role not allowed, 404 not found, 409 conflict, 413 too large, 422
invalid, 429 rate limited, 503 dependency unavailable.

## Workflow

| Step | Request |
| --- | --- |
| Register a model | `POST /models` |
| Upload reference data | `POST /models/{id}/reference-datasets` (multipart) |
| Add a version | `POST /models/{id}/versions` |
| Attach the model file | `PUT /versions/{id}/artifact` (multipart, once) |
| Send one prediction | `POST /versions/{id}/predictions` |
| Send up to 1,000 | `POST /versions/{id}/predictions/batch` |
| Send through Kafka | `POST /versions/{id}/predictions/stream` |
| Upload a CSV of predictions | `POST /versions/{id}/production-data` (multipart) |
| Send ground truth | `POST /versions/{id}/labels`, or `/labels/csv` |
| Start a run | `POST /versions/{id}/runs`, then poll `GET /runs/{id}` |
| Read results | `GET /runs/{id}/features`, `GET /runs/{id}/anomalies` |
| Performance over any period | `GET /versions/{id}/performance?start=&end=&bucket=day` |
| Compare versions | `GET /compare?a=&b=&start=&end=` |
| Explain | `GET /versions/{id}/importance`, `GET /predictions/{id}/explanation` |
| Handle alerts | `GET /alerts`, `POST /alerts/{id}/acknowledge`, `POST /alerts/{id}/resolve` |
| Create a report | `POST /runs/{id}/reports`, `GET /reports/{id}/markdown` |

A batch or file is accepted or rejected as a whole. Resending a `prediction_id` is safe: it is
counted as a duplicate and ignored.

## Files

**Production CSV** needs `prediction_id`, `timestamp` (ISO 8601 with an offset), `prediction` and
every feature. `confidence`, `actual` and `latency_ms` are optional. Other columns are ignored and
listed in the response.

**Reference CSV** may contain the target, and `prediction` and `confidence` columns. Blank cells are
missing values. Text columns are categorical. List numeric codes in `categorical`.

**Model files** receive numeric features as floats and categories as text. A `.skops` file should
hold the full pipeline, including preprocessing. Native XGBoost `.json` and `.ubj` files work only
with all-numeric features in the order of the reference file.

## Kafka

Topic `modelpulse.predictions`, one JSON event per message. The event is the same as for REST, plus
`model` (name) and `version`. Rejected messages go to `modelpulse.predictions.dlq` with a `reason`
header. The topic has no authentication of its own, so keep the broker on a private network.
