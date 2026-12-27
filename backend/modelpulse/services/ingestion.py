"""Prediction and label ingestion, shared by the REST, CSV and Kafka paths."""

import math
from datetime import UTC, datetime
from typing import Any, BinaryIO

import pandas as pd
from pydantic import ValidationError
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from modelpulse.config import get_settings
from modelpulse.db import session_factory
from modelpulse.errors import Conflict, Invalid
from modelpulse.logs import get_logger
from modelpulse.models import (
    Dataset,
    DatasetKind,
    IngestionFailure,
    Model,
    ModelVersion,
    Prediction,
    TaskType,
)
from modelpulse.schemas import IngestResult, LabelIn, LabelResult, PredictionEvent
from modelpulse.services import storage, tabular
from modelpulse.services.tabular import label_text

log = get_logger(__name__)
MAX_ERRORS = 20
CHUNK = 1000


def record_failure(
    source: str, reason: str, version_id: str | None = None, detail: dict[str, Any] | None = None
) -> None:
    """Persist in its own transaction, because the failing request is about to roll back."""
    with session_factory()() as db:
        db.add(
            IngestionFailure(
                source=source, reason=reason[:2000], version_id=version_id, detail=detail or {}
            )
        )
        db.commit()
    log.warning("ingestion_failure", source=source, reason=reason[:300], version_id=version_id)


def _outcome(value: Any, task: TaskType, field: str) -> str | float:
    if task == TaskType.classification:
        text = label_text(value)
        if not text or len(text) > 200:
            raise ValueError(f"{field} must be a class label of 1 to 200 characters")
        return text
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(f"{field} must be a number for a regression model")
    if not math.isfinite(value):
        raise ValueError(f"{field} must be finite")
    return float(value)


def _clean_features(features: dict[str, Any], kinds: dict[str, str]) -> dict[str, Any]:
    missing = [f for f in kinds if f not in features]
    extra = [f for f in features if f not in kinds]
    if missing:
        raise ValueError(f"missing features: {', '.join(missing[:10])} (send null for no value)")
    if extra:
        raise ValueError(f"features not in the schema: {', '.join(extra[:10])}")
    out: dict[str, Any] = {}
    for name, kind in kinds.items():
        v = features[name]
        if v is None:
            out[name] = None
        elif kind == "numeric":
            if isinstance(v, bool) or not isinstance(v, int | float) or not math.isfinite(v):
                raise ValueError(f"feature '{name}' must be a finite number, got {v!r}")
            out[name] = v
        else:
            out[name] = label_text(v)
    return out


def _outcome_columns(prefix: str, value: str | float | None) -> dict[str, Any]:
    return {
        f"{prefix}_label": value if isinstance(value, str) else None,
        f"{prefix}_value": value if isinstance(value, float) else None,
    }


def to_row(
    event: PredictionEvent, version: ModelVersion, source: str, dataset_id: str | None = None
) -> dict[str, Any]:
    """Validate one event against the version's schema. Raises ValueError with the reason."""
    task = version.model.task_type
    schema = version.reference_dataset.schema
    predicted = _outcome(event.prediction, task, "prediction")
    actual = None if event.actual is None else _outcome(event.actual, task, "actual")
    if task == TaskType.regression and (event.confidence is not None or event.probabilities):
        raise ValueError("confidence and probabilities only apply to classification models")
    confidence = event.confidence
    if event.probabilities is not None:
        if schema["classes"] and set(event.probabilities) != set(schema["classes"]):
            raise ValueError(f"probabilities must cover exactly: {', '.join(schema['classes'])}")
        if predicted not in event.probabilities:
            raise ValueError("probabilities must include the predicted class")
        if confidence is None:
            confidence = event.probabilities[str(predicted)]
    if actual is not None and schema["classes"] and actual not in schema["classes"]:
        raise ValueError(f"actual '{actual}' is not one of: {', '.join(schema['classes'])}")
    return {
        "version_id": version.id,
        "prediction_id": event.prediction_id,
        "occurred_at": event.timestamp,
        "features": _clean_features(event.features, tabular.kinds(schema)),
        **_outcome_columns("predicted", predicted),
        **_outcome_columns("actual", actual),
        "confidence": confidence,
        "probabilities": event.probabilities,
        "actual_at": datetime.now(UTC) if actual is not None else None,
        "latency_ms": event.latency_ms,
        "extra": event.metadata,
        "source": source,
        "dataset_id": dataset_id,
    }


def insert_rows(db: Session, rows: list[dict[str, Any]]) -> IngestResult:
    """Insert and skip ids that already exist, so retries and redelivery are harmless."""
    accepted = 0
    for i in range(0, len(rows), CHUNK):
        stmt = (
            insert(Prediction)
            .values(rows[i : i + CHUNK])
            .on_conflict_do_nothing(index_elements=["version_id", "prediction_id"])
            .returning(Prediction.id)
        )
        accepted += len(db.scalars(stmt).all())
    return IngestResult(accepted=accepted, duplicates=len(rows) - accepted)


def _require_active(version: ModelVersion) -> None:
    if not (version.is_active and version.model.is_active):
        raise Conflict("This model version is deactivated and does not accept predictions.")


def ingest_events(
    db: Session, version: ModelVersion, events: list[PredictionEvent]
) -> IngestResult:
    """All or nothing: one invalid event rejects the batch and names every problem."""
    _require_active(version)
    rows: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    for i, e in enumerate(events):
        try:
            rows.append(to_row(e, version, "api"))
        except ValueError as exc:
            errors.append({"index": i, "prediction_id": e.prediction_id, "error": str(exc)})
    if errors:
        record_failure("api", errors[0]["error"], version.id, {"errors": errors[:MAX_ERRORS]})
        raise Invalid(f"{len(errors)} of {len(events)} events are invalid.", errors[:MAX_ERRORS])
    return insert_rows(db, rows)


def ingest_csv(
    db: Session, version: ModelVersion, stream: BinaryIO, filename: str | None, name: str
) -> tuple[Dataset, IngestResult]:
    _require_active(version)
    display = storage.safe_display_name(filename)
    key, sha, size = storage.save(stream, "datasets", "csv", get_settings().max_upload_mb)
    try:
        try:
            df = tabular.read_csv(storage.open_path(key))
            events = _csv_events(df, version)
        except Invalid as exc:
            record_failure(
                "batch", exc.message, version.id, {"file": display, "errors": exc.details}
            )
            raise
        ref = version.reference_dataset.schema
        schema = ref | {
            "target": "actual" if "actual" in df.columns else None,
            "ignored": [
                c for c in df.columns if c not in tabular.kinds(ref) and c not in tabular.RESERVED
            ],
        }
        prof = tabular.profile(df, schema)
        if schema["ignored"]:
            prof["warnings"].insert(
                0, f"Columns not in the model schema were ignored: {', '.join(schema['ignored'])}."
            )
        dataset = Dataset(
            model_id=version.model_id,
            version_id=version.id,
            name=name,
            kind=DatasetKind.production,
            filename=display,
            storage_key=key,
            sha256=sha,
            size_bytes=size,
            row_count=len(df),
            column_count=len(df.columns),
            schema=schema,
            profile=prof,
        )
        db.add(dataset)
        db.flush()
        rows = []
        errors = []
        for i, e in enumerate(events):
            try:
                rows.append(to_row(e, version, "batch", dataset.id))
            except ValueError as exc:
                errors.append({"line": i + 2, "error": str(exc)})
        if errors:
            message = f"{len(errors)} of {len(events)} rows are invalid. Nothing was imported."
            record_failure(
                "batch", message, version.id, {"file": display, "errors": errors[:MAX_ERRORS]}
            )
            raise Invalid(message, errors[:MAX_ERRORS])
        return dataset, insert_rows(db, rows)
    except BaseException:
        storage.delete(key)
        raise


def _csv_events(df: pd.DataFrame, version: ModelVersion) -> list[PredictionEvent]:
    kinds = tabular.kinds(version.reference_dataset.schema)
    regression = version.model.task_type == TaskType.regression
    required = ["prediction_id", "timestamp", "prediction", *kinds]
    missing = [c for c in required if c not in df.columns]
    if missing:
        raise Invalid(f"Missing required columns: {', '.join(missing)}.", {"missing": missing})
    if df["prediction_id"].duplicated().any():
        raise Invalid("prediction_id contains duplicates within the file.")

    errors: list[dict[str, Any]] = []

    def bad_rows(mask: pd.Series, message: str) -> None:
        for i in mask[mask].index[:MAX_ERRORS]:
            errors.append({"line": int(i) + 2, "error": message})

    times = pd.to_datetime(df["timestamp"], errors="coerce", utc=True, format="ISO8601")
    naive = ~df["timestamp"].astype(str).str.contains(r"(?:Z|[+-]\d{2}:?\d{2})$", regex=True)
    bad_rows(times.isna() | naive, "timestamp must be ISO 8601 with a UTC offset")
    numeric = [f for f, k in kinds.items() if k == "numeric"]
    numeric += [c for c in ("confidence", "latency_ms") if c in df.columns]
    if regression:
        numeric += [c for c in ("prediction", "actual") if c in df.columns]
    typed = df.copy()
    for c in numeric:
        num, bad = tabular.to_number(df[c])
        bad_rows(bad, f"'{c}' must be a number")
        typed[c] = pd.Series([None if pd.isna(v) else float(v) for v in num], dtype=object)
    if errors:
        raise Invalid("Some rows have invalid values. Nothing was imported.", errors[:MAX_ERRORS])

    events = []
    for i, r in enumerate(typed.to_dict("records")):
        try:
            events.append(
                PredictionEvent(
                    prediction_id=r["prediction_id"],
                    timestamp=times.iloc[i].to_pydatetime(),
                    features={f: r[f] for f in kinds},
                    prediction=r["prediction"],
                    confidence=r.get("confidence"),
                    actual=r.get("actual"),
                    latency_ms=r.get("latency_ms"),
                )
            )
        except ValidationError as exc:
            err = exc.errors()[0]
            field = ".".join(str(p) for p in err["loc"][:2])
            errors.append({"line": i + 2, "error": f"{field}: {err['msg']}"})
    if errors:
        raise Invalid("Some rows have invalid values. Nothing was imported.", errors[:MAX_ERRORS])
    return events


def apply_labels(db: Session, version: ModelVersion, labels: list[LabelIn]) -> LabelResult:
    """Attach ground truth to stored predictions. A later label replaces an earlier one."""
    task, classes = version.model.task_type, version.reference_dataset.schema["classes"]
    clean: dict[str, tuple[str | float, datetime]] = {}
    errors = []
    for i, item in enumerate(labels):
        try:
            v = _outcome(item.actual, task, "actual")
            if classes and v not in classes:
                raise ValueError(f"actual '{v}' is not one of: {', '.join(classes)}")
            clean[item.prediction_id] = (v, item.observed_at or datetime.now(UTC))
        except ValueError as exc:
            errors.append({"index": i, "prediction_id": item.prediction_id, "error": str(exc)})
    if errors:
        raise Invalid(f"{len(errors)} labels are invalid.", errors[:MAX_ERRORS])
    known = {
        pid: pk
        for pk, pid in db.execute(
            select(Prediction.id, Prediction.prediction_id).where(
                Prediction.version_id == version.id, Prediction.prediction_id.in_(clean)
            )
        )
    }
    if known:
        db.execute(
            update(Prediction),
            [
                {"id": pk, **_outcome_columns("actual", clean[pid][0]), "actual_at": clean[pid][1]}
                for pid, pk in known.items()
            ],
        )
    unknown = [pid for pid in clean if pid not in known]
    return LabelResult(updated=len(known), unknown_prediction_ids=unknown[:100])


def find_version(db: Session, model: str, version: str) -> ModelVersion | None:
    return db.scalar(
        select(ModelVersion).join(Model).where(Model.name == model, ModelVersion.version == version)
    )
