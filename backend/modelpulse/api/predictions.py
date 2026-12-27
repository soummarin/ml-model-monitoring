import csv
import io
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, File, Form, Query, UploadFile
from pydantic import ValidationError
from sqlalchemy import ColumnElement, func, select

from modelpulse import stream
from modelpulse.api.deps import Db, Engineer, Ingestor, Viewer
from modelpulse.config import get_settings
from modelpulse.errors import Invalid, NotFound, TooLarge
from modelpulse.models import IngestionFailure, ModelVersion, Prediction, TaskType
from modelpulse.schemas import (
    DatasetOut,
    EventBatch,
    IngestionFailureOut,
    IngestResult,
    LabelBatch,
    LabelIn,
    LabelResult,
    Page,
    PredictionEvent,
    PredictionOut,
    RoutedEvent,
)
from modelpulse.services import explainability, ingestion, registry

router = APIRouter(tags=["predictions"])


def prediction_out(p: Prediction) -> PredictionOut:
    return PredictionOut(
        id=p.id,
        prediction_id=p.prediction_id,
        version_id=p.version_id,
        occurred_at=p.occurred_at,
        features=p.features,
        predicted=p.predicted_label if p.predicted_label is not None else p.predicted_value,
        confidence=p.confidence,
        probabilities=p.probabilities,
        actual=p.actual_label if p.actual_label is not None else p.actual_value,
        actual_at=p.actual_at,
        latency_ms=p.latency_ms,
        metadata=p.extra,
        source=p.source,
        ingested_at=p.ingested_at,
    )


@router.post("/versions/{version_id}/predictions", status_code=201)
def ingest_one(_: Ingestor, version_id: str, event: PredictionEvent, db: Db) -> IngestResult:
    return ingestion.ingest_events(db, registry.get_version(db, version_id), [event])


@router.post("/versions/{version_id}/predictions/batch", status_code=201)
def ingest_batch(_: Ingestor, version_id: str, batch: EventBatch, db: Db) -> IngestResult:
    return ingestion.ingest_events(db, registry.get_version(db, version_id), batch.events)


@router.post("/versions/{version_id}/predictions/stream", status_code=202)
def publish(_: Ingestor, version_id: str, batch: EventBatch, db: Db) -> dict[str, int]:
    """Queue events on Kafka. They are validated by the consumer, not by this request."""
    v = registry.get_version(db, version_id)
    events = [
        RoutedEvent(model=v.model.name, version=v.version, **e.model_dump()) for e in batch.events
    ]
    stream.publish(events)
    return {"queued": len(events)}


@router.post("/versions/{version_id}/production-data", status_code=201)
def upload_production(
    _: Engineer,
    version_id: str,
    db: Db,
    file: Annotated[UploadFile, File()],
    name: Annotated[str, Form(min_length=1, max_length=200)],
) -> dict[str, Any]:
    dataset, result = ingestion.ingest_csv(
        db, registry.get_version(db, version_id), file.file, file.filename, name.strip()
    )
    db.refresh(dataset)
    return {
        "dataset": DatasetOut.model_validate(dataset),
        **result.model_dump(),
        "warnings": dataset.profile["warnings"],
    }


@router.post("/versions/{version_id}/labels")
def add_labels(_: Ingestor, version_id: str, batch: LabelBatch, db: Db) -> LabelResult:
    return ingestion.apply_labels(db, registry.get_version(db, version_id), batch.labels)


@router.post("/versions/{version_id}/labels/csv")
def upload_labels(
    _: Engineer, version_id: str, db: Db, file: Annotated[UploadFile, File()]
) -> LabelResult:
    """CSV with prediction_id and actual columns, and optionally observed_at."""
    version = registry.get_version(db, version_id)
    limit = get_settings().max_upload_mb << 20
    data = file.file.read(limit + 1)
    if len(data) > limit:
        raise TooLarge(f"The file is larger than the {get_settings().max_upload_mb} MB limit.")
    try:
        reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig")), strict=True)
        if not {"prediction_id", "actual"} <= set(reader.fieldnames or []):
            raise Invalid("The file needs prediction_id and actual columns.")
        labels = []
        for row in reader:
            actual: Any = row["actual"]
            if version.model.task_type == TaskType.regression:
                try:
                    actual = float(actual)
                except (TypeError, ValueError) as exc:
                    raise Invalid(f"Line {reader.line_num}: actual must be a number.") from exc
            labels.append(
                LabelIn(
                    prediction_id=row["prediction_id"],
                    actual=actual,
                    observed_at=row.get("observed_at") or None,
                )
            )
    except (UnicodeDecodeError, csv.Error) as exc:
        raise Invalid("The file is not a valid UTF-8 CSV.") from exc
    except ValidationError as exc:
        raise Invalid(f"Line {reader.line_num}: {exc.errors()[0]['msg']}") from exc
    if not labels:
        raise Invalid("The file has no rows.")
    out = LabelResult(updated=0, unknown_prediction_ids=[])
    for i in range(0, len(labels), 5000):
        part = ingestion.apply_labels(db, version, labels[i : i + 5000])
        out.updated += part.updated
        out.unknown_prediction_ids += part.unknown_prediction_ids
    out.unknown_prediction_ids = out.unknown_prediction_ids[:100]
    return out


@router.get("/versions/{version_id}/predictions")
def list_predictions(
    _: Viewer,
    version_id: str,
    db: Db,
    start: datetime | None = None,
    end: datetime | None = None,
    outcome: Literal["labeled", "unlabeled", "correct", "incorrect"] | None = None,
    predicted: str | None = None,
    search: Annotated[str | None, Query(max_length=200)] = None,
    sort: Literal["newest", "oldest", "least_confident", "slowest", "largest_error"] = "newest",
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[PredictionOut]:
    version: ModelVersion = registry.get_version(db, version_id)
    cls = version.model.task_type == TaskType.classification
    P = Prediction
    actual = P.actual_label if cls else P.actual_value
    where = [P.version_id == version_id]
    if start:
        where.append(P.occurred_at >= start)
    if end:
        where.append(P.occurred_at < end)
    if search:
        where.append(P.prediction_id.startswith(search, autoescape=True))
    if predicted is not None:
        if not cls:
            raise Invalid("Filtering by predicted class needs a classification model.")
        where.append(P.predicted_label == predicted)
    if outcome == "unlabeled":
        where.append(actual.is_(None))
    elif outcome:
        where.append(actual.is_not(None))
        if outcome != "labeled":
            if not cls:
                raise Invalid("Correct and incorrect only apply to classification.")
            same = P.predicted_label == P.actual_label
            where.append(same if outcome == "correct" else ~same)
    orders: dict[str, ColumnElement[Any]] = {
        "newest": P.occurred_at.desc(),
        "oldest": P.occurred_at.asc(),
        "least_confident": P.confidence.asc().nulls_last(),
        "slowest": P.latency_ms.desc().nulls_last(),
        "largest_error": func.abs(P.predicted_value - P.actual_value).desc().nulls_last(),
    }
    total = db.scalar(select(func.count()).select_from(P).where(*where)) or 0
    rows = db.scalars(
        select(P).where(*where).order_by(orders[sort], P.id.desc()).limit(limit).offset(offset)
    )
    return Page(items=[prediction_out(r) for r in rows], total=total)


def _get(db: Db, pk: int) -> Prediction:
    p = db.get(Prediction, pk)
    if p is None:
        raise NotFound("Prediction not found.")
    return p


@router.get("/predictions/{pk}")
def get_prediction(_: Viewer, pk: int, db: Db) -> PredictionOut:
    return prediction_out(_get(db, pk))


@router.get("/predictions/{pk}/explanation")
def explain_prediction(_: Viewer, pk: int, db: Db) -> dict[str, Any]:
    p = _get(db, pk)
    return explainability.local(p, registry.get_version(db, p.version_id))


@router.get("/ingestion-failures")
def list_failures(
    _: Viewer,
    db: Db,
    version_id: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> Page[IngestionFailureOut]:
    where = [IngestionFailure.version_id == version_id] if version_id else []
    total = db.scalar(select(func.count()).select_from(IngestionFailure).where(*where)) or 0
    rows = db.scalars(
        select(IngestionFailure)
        .where(*where)
        .order_by(IngestionFailure.created_at.desc())
        .limit(limit)
    )
    return Page(items=[IngestionFailureOut.model_validate(r) for r in rows], total=total)
