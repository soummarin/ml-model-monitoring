"""Database schema (SQLAlchemy 2 typed mappings)."""

import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(column_0_label)s",
            "uq": "uq_%(table_name)s_%(column_0_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s",
            "pk": "pk_%(table_name)s",
        }
    )
    type_annotation_map = {
        datetime: DateTime(timezone=True),
        dict[str, Any]: JSONB,
        list[Any]: JSONB,
    }


def _uuid() -> str:
    return str(uuid.uuid4())


def _enum(e: type[enum.StrEnum]) -> Enum:
    # Stored as VARCHAR + CHECK: adding a value is a plain migration, no ALTER TYPE.
    return Enum(
        e,
        native_enum=False,
        length=32,
        create_constraint=True,
        name=e.__name__.lower(),
        values_callable=lambda x: [m.value for m in x],
    )


class Role(enum.StrEnum):
    admin = "admin"
    engineer = "engineer"
    viewer = "viewer"
    ingest = "ingest"  # API keys only: may write prediction events and labels, nothing else


class TaskType(enum.StrEnum):
    classification = "classification"
    regression = "regression"


class DatasetKind(enum.StrEnum):
    reference = "reference"
    production = "production"


class RunStatus(enum.StrEnum):
    queued = "queued"
    running = "running"
    succeeded = "succeeded"
    failed = "failed"


class Health(enum.StrEnum):
    healthy = "healthy"
    warning = "warning"
    critical = "critical"
    insufficient_data = "insufficient_data"


class Severity(enum.StrEnum):
    warning = "warning"
    critical = "critical"


class AlertKind(enum.StrEnum):
    performance_degradation = "performance_degradation"
    data_drift = "data_drift"
    prediction_drift = "prediction_drift"
    anomaly_frequency = "anomaly_frequency"
    missing_data = "missing_data"
    ingestion_failures = "ingestion_failures"


class AlertStatus(enum.StrEnum):
    open = "open"
    acknowledged = "acknowledged"
    resolved = "resolved"


class PkMixin:
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class User(PkMixin, Base):
    __tablename__ = "users"
    email: Mapped[str] = mapped_column(String(320), unique=True)
    password_hash: Mapped[str] = mapped_column(Text)
    role: Mapped[Role] = mapped_column(_enum(Role))
    is_active: Mapped[bool] = mapped_column(default=True)
    # Bumped on password change or deactivation, which revokes every issued token.
    token_version: Mapped[int] = mapped_column(default=0)


class ApiKey(PkMixin, Base):
    __tablename__ = "api_keys"
    name: Mapped[str] = mapped_column(String(120))
    prefix: Mapped[str] = mapped_column(String(12))
    key_hash: Mapped[str] = mapped_column(String(64), unique=True)
    role: Mapped[Role] = mapped_column(_enum(Role))
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    last_used_at: Mapped[datetime | None]
    revoked_at: Mapped[datetime | None]


class Model(PkMixin, Base):
    __tablename__ = "models"
    name: Mapped[str] = mapped_column(String(120), unique=True)
    description: Mapped[str] = mapped_column(Text, default="")
    task_type: Mapped[TaskType] = mapped_column(_enum(TaskType))
    is_active: Mapped[bool] = mapped_column(default=True)
    config: Mapped[dict[str, Any]] = mapped_column(default=dict)
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    versions: Mapped[list["ModelVersion"]] = relationship(
        back_populates="model", order_by="ModelVersion.created_at", cascade="all, delete-orphan"
    )


class Dataset(PkMixin, Base):
    __tablename__ = "datasets"
    model_id: Mapped[str] = mapped_column(ForeignKey("models.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[DatasetKind] = mapped_column(_enum(DatasetKind))
    filename: Mapped[str] = mapped_column(String(255))
    storage_key: Mapped[str] = mapped_column(String(100))
    sha256: Mapped[str] = mapped_column(String(64))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    row_count: Mapped[int]
    column_count: Mapped[int]
    schema: Mapped[dict[str, Any]]
    profile: Mapped[dict[str, Any]]
    version_id: Mapped[str | None] = mapped_column(
        ForeignKey("model_versions.id", ondelete="CASCADE", use_alter=True)
    )


class ModelVersion(PkMixin, Base):
    __tablename__ = "model_versions"
    __table_args__ = (UniqueConstraint("model_id", "version"),)
    model_id: Mapped[str] = mapped_column(ForeignKey("models.id", ondelete="CASCADE"), index=True)
    version: Mapped[str] = mapped_column(String(50))
    model_type: Mapped[str] = mapped_column(String(80))
    algorithm: Mapped[str] = mapped_column(String(120))
    framework: Mapped[str] = mapped_column(String(80))
    framework_version: Mapped[str] = mapped_column(String(40), default="")
    is_active: Mapped[bool] = mapped_column(default=True)
    reference_dataset_id: Mapped[str] = mapped_column(ForeignKey("datasets.id"))
    # Encoded class order for artifacts that only emit class indices (native XGBoost).
    class_labels: Mapped[list[Any] | None]
    training_metadata: Mapped[dict[str, Any]] = mapped_column(default=dict)
    artifact: Mapped[dict[str, Any] | None]  # key, format, sha256, size_bytes, estimator
    model: Mapped[Model] = relationship(back_populates="versions")
    reference_dataset: Mapped[Dataset] = relationship(foreign_keys=[reference_dataset_id])


class Prediction(Base):
    __tablename__ = "predictions"
    __table_args__ = (
        # Makes every ingestion path idempotent, which at-least-once Kafka delivery needs.
        UniqueConstraint("version_id", "prediction_id", name="uq_predictions_version_prediction"),
        Index("ix_predictions_version_time", "version_id", "occurred_at"),
        CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)", name="confidence_range"
        ),
        CheckConstraint("latency_ms IS NULL OR latency_ms >= 0", name="latency_nonnegative"),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    version_id: Mapped[str] = mapped_column(ForeignKey("model_versions.id", ondelete="CASCADE"))
    prediction_id: Mapped[str] = mapped_column(String(200))
    occurred_at: Mapped[datetime]
    features: Mapped[dict[str, Any]]
    # Labels are text for classification and number for regression; exactly one pair is used.
    predicted_label: Mapped[str | None] = mapped_column(String(200))
    predicted_value: Mapped[float | None]
    confidence: Mapped[float | None]
    probabilities: Mapped[dict[str, Any] | None]
    actual_label: Mapped[str | None] = mapped_column(String(200))
    actual_value: Mapped[float | None]
    actual_at: Mapped[datetime | None]
    latency_ms: Mapped[float | None]
    extra: Mapped[dict[str, Any]] = mapped_column(default=dict)
    source: Mapped[str] = mapped_column(String(16))  # api | batch | kafka
    dataset_id: Mapped[str | None] = mapped_column(ForeignKey("datasets.id", ondelete="SET NULL"))
    ingested_at: Mapped[datetime] = mapped_column(server_default=func.now())


class IngestionFailure(PkMixin, Base):
    __tablename__ = "ingestion_failures"
    # Null when the event named a model or version that does not exist.
    version_id: Mapped[str | None] = mapped_column(
        ForeignKey("model_versions.id", ondelete="CASCADE"), index=True
    )
    source: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str] = mapped_column(Text)
    detail: Mapped[dict[str, Any]] = mapped_column(default=dict)


class MonitoringRun(PkMixin, Base):
    """One evaluation of one version over one window. Also serves as the job queue row."""

    __tablename__ = "monitoring_runs"
    __table_args__ = (
        Index("ix_monitoring_runs_version_end", "version_id", "window_end"),
        Index(
            "ix_monitoring_runs_pending",
            "created_at",
            postgresql_where=text("status IN ('queued','running')"),
        ),
        CheckConstraint("window_end > window_start", name="window_order"),
    )
    version_id: Mapped[str] = mapped_column(ForeignKey("model_versions.id", ondelete="CASCADE"))
    status: Mapped[RunStatus] = mapped_column(_enum(RunStatus), default=RunStatus.queued)
    trigger: Mapped[str] = mapped_column(String(32), default="manual")
    window_start: Mapped[datetime]
    window_end: Mapped[datetime]
    config: Mapped[dict[str, Any]]  # snapshot, so a past result stays interpretable
    attempts: Mapped[int] = mapped_column(default=0)
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    error: Mapped[str | None] = mapped_column(Text)
    health: Mapped[Health | None] = mapped_column(_enum(Health))
    n_predictions: Mapped[int | None]
    n_labeled: Mapped[int | None]
    performance: Mapped[dict[str, Any] | None]
    data_drift: Mapped[dict[str, Any] | None]
    prediction_drift: Mapped[dict[str, Any] | None]
    anomaly_summary: Mapped[dict[str, Any] | None]
    findings: Mapped[list[Any] | None]
    version: Mapped[ModelVersion] = relationship()


class FeatureDrift(Base):
    __tablename__ = "feature_drift"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    run_id: Mapped[str] = mapped_column(
        ForeignKey("monitoring_runs.id", ondelete="CASCADE"), index=True
    )
    feature: Mapped[str] = mapped_column(String(255))
    verdict: Mapped[str] = mapped_column(String(32))
    drifted: Mapped[bool]
    result: Mapped[dict[str, Any]]


class Anomaly(Base):
    __tablename__ = "anomalies"
    __table_args__ = (UniqueConstraint("run_id", "prediction_pk"),)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("monitoring_runs.id", ondelete="CASCADE"))
    prediction_pk: Mapped[int] = mapped_column(
        ForeignKey("predictions.id", ondelete="CASCADE"), index=True
    )
    score: Mapped[float]
    reasons: Mapped[list[Any]]
    prediction: Mapped[Prediction] = relationship()


class GlobalExplanation(PkMixin, Base):
    __tablename__ = "global_explanations"
    version_id: Mapped[str] = mapped_column(
        ForeignKey("model_versions.id", ondelete="CASCADE"), unique=True
    )
    result: Mapped[dict[str, Any]]


class AlertRule(PkMixin, Base):
    __tablename__ = "alert_rules"
    __table_args__ = (UniqueConstraint("model_id", "kind"),)
    model_id: Mapped[str] = mapped_column(ForeignKey("models.id", ondelete="CASCADE"))
    kind: Mapped[AlertKind] = mapped_column(_enum(AlertKind))
    severity: Mapped[Severity] = mapped_column(_enum(Severity))
    threshold: Mapped[float]
    enabled: Mapped[bool] = mapped_column(default=True)


class Alert(PkMixin, Base):
    __tablename__ = "alerts"
    __table_args__ = (
        # At most one live alert per version and condition; repeats increment `occurrences`.
        Index(
            "uq_alerts_live",
            "version_id",
            "kind",
            unique=True,
            postgresql_where=text("status <> 'resolved'"),
        ),
        Index("ix_alerts_status_created", "status", "created_at"),
    )
    model_id: Mapped[str] = mapped_column(ForeignKey("models.id", ondelete="CASCADE"))
    version_id: Mapped[str] = mapped_column(ForeignKey("model_versions.id", ondelete="CASCADE"))
    run_id: Mapped[str | None] = mapped_column(
        ForeignKey("monitoring_runs.id", ondelete="SET NULL")
    )
    kind: Mapped[AlertKind] = mapped_column(_enum(AlertKind))
    severity: Mapped[Severity] = mapped_column(_enum(Severity))
    status: Mapped[AlertStatus] = mapped_column(_enum(AlertStatus), default=AlertStatus.open)
    message: Mapped[str] = mapped_column(Text)
    evidence: Mapped[dict[str, Any]] = mapped_column(default=dict)
    occurrences: Mapped[int] = mapped_column(default=1)
    last_seen_at: Mapped[datetime] = mapped_column(server_default=func.now())
    model: Mapped[Model] = relationship()
    version: Mapped[ModelVersion] = relationship()
    events: Mapped[list["AlertEvent"]] = relationship(
        order_by="AlertEvent.created_at", cascade="all, delete-orphan"
    )


class AlertEvent(PkMixin, Base):
    __tablename__ = "alert_events"
    alert_id: Mapped[str] = mapped_column(ForeignKey("alerts.id", ondelete="CASCADE"), index=True)
    event: Mapped[str] = mapped_column(String(32))  # created | repeated | acknowledged | resolved
    actor: Mapped[str] = mapped_column(String(320))
    note: Mapped[str] = mapped_column(Text, default="")


class Report(PkMixin, Base):
    __tablename__ = "reports"
    run_id: Mapped[str] = mapped_column(
        ForeignKey("monitoring_runs.id", ondelete="CASCADE"), index=True
    )
    created_by: Mapped[str] = mapped_column(String(320))
    content: Mapped[dict[str, Any]]
    markdown: Mapped[str] = mapped_column(Text)
    run: Mapped[MonitoringRun] = relationship()
