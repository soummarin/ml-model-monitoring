"""Request and response contracts."""

import math
from datetime import datetime
from typing import Annotated, Any, Generic, Literal, TypeVar

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from modelpulse.models import (
    AlertKind,
    AlertStatus,
    DatasetKind,
    Health,
    Role,
    RunStatus,
    Severity,
    TaskType,
)

T = TypeVar("T")
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Slug = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*$", max_length=50)]


class In(BaseModel):
    model_config = ConfigDict(extra="forbid", protected_namespaces=())


class Out(BaseModel):
    model_config = ConfigDict(from_attributes=True, protected_namespaces=())


class Page(BaseModel, Generic[T]):
    items: list[T]
    total: int


# --- auth -----------------------------------------------------------------------------------


class Token(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"  # noqa: S105
    expires_in: int


Password = Annotated[str, StringConstraints(min_length=12, max_length=128)]


class UserCreate(In):
    email: EmailStr
    password: Password
    role: Literal[Role.admin, Role.engineer, Role.viewer]


class UserUpdate(In):
    role: Literal[Role.admin, Role.engineer, Role.viewer] | None = None
    is_active: bool | None = None


class PasswordChange(In):
    current_password: str
    new_password: Password


class UserOut(Out):
    id: str
    email: str
    role: Role
    is_active: bool
    created_at: datetime


class ApiKeyCreate(In):
    name: Name
    role: Literal[Role.engineer, Role.viewer, Role.ingest] = Role.ingest


class ApiKeyOut(Out):
    id: str
    name: str
    prefix: str
    role: Role
    created_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None


class ApiKeyCreated(ApiKeyOut):
    key: str


# --- registry -------------------------------------------------------------------------------


class MonitoringConfig(In):
    """How a model is evaluated. Alert limits live on the alert rules instead."""

    window_hours: float = Field(24, gt=0, le=24 * 366)
    min_samples: int = Field(50, ge=20, le=100_000)
    min_labels: int = Field(50, ge=20, le=100_000)
    alpha: float = Field(0.05, gt=0, lt=0.5)
    psi_threshold: float = Field(0.2, gt=0, le=5)
    js_threshold: float = Field(0.15, gt=0, le=1)
    missing_delta: float = Field(0.05, gt=0, le=1)
    primary_metric: str | None = None
    positive_class: str | None = None
    iqr_multiplier: float = Field(3.0, ge=1, le=20)
    isolation_forest: bool = True
    isolation_quantile: float = Field(0.995, ge=0.9, lt=1)
    low_confidence: float | None = Field(None, gt=0, lt=1)


class ModelCreate(In):
    name: Name
    description: str = Field("", max_length=4000)
    task_type: TaskType
    config: MonitoringConfig = MonitoringConfig()


class ModelUpdate(In):
    description: str | None = Field(None, max_length=4000)
    is_active: bool | None = None
    config: MonitoringConfig | None = None


class VersionCreate(In):
    version: Slug
    model_type: Name = Field(description="Model family, for example 'linear' or 'tree ensemble'")
    algorithm: Name
    framework: Name
    framework_version: str = Field("", max_length=40)
    reference_dataset_id: str
    class_labels: list[str] | None = None
    training_metadata: dict[str, Any] = Field(default_factory=dict)


class VersionUpdate(In):
    is_active: bool


class VersionOut(Out):
    id: str
    model_id: str
    version: str
    model_type: str
    algorithm: str
    framework: str
    framework_version: str
    is_active: bool
    reference_dataset_id: str
    class_labels: list[str] | None
    training_metadata: dict[str, Any]
    artifact: dict[str, Any] | None
    created_at: datetime

    @field_validator("artifact")
    @classmethod
    def _hide_storage_key(cls, v: dict[str, Any] | None) -> dict[str, Any] | None:
        return {k: x for k, x in v.items() if k != "key"} if v else None


class ModelOut(Out):
    id: str
    name: str
    description: str
    task_type: TaskType
    is_active: bool
    config: MonitoringConfig
    created_at: datetime
    versions: list[VersionOut]


# --- datasets -------------------------------------------------------------------------------


class DatasetOut(Out):
    id: str
    model_id: str
    version_id: str | None
    name: str
    kind: DatasetKind
    filename: str
    sha256: str
    size_bytes: int
    row_count: int
    column_count: int
    created_at: datetime


class DatasetDetail(DatasetOut):
    schema_: dict[str, Any] = Field(validation_alias="schema", serialization_alias="schema")
    profile: dict[str, Any]


# --- predictions ----------------------------------------------------------------------------

Scalar = str | bool | int | float


class PredictionEvent(In):
    """One prediction. ``actual`` is the observed outcome, never the model's own output."""

    prediction_id: str = Field(min_length=1, max_length=200)
    timestamp: AwareDatetime
    features: dict[str, Scalar | None]
    prediction: Scalar
    confidence: float | None = Field(None, ge=0, le=1)
    probabilities: dict[str, float] | None = None
    actual: Scalar | None = None
    latency_ms: float | None = Field(None, ge=0, allow_inf_nan=False)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _probabilities_sum_to_one(self) -> "PredictionEvent":
        p = self.probabilities
        if p is not None and (
            any(not 0 <= v <= 1 for v in p.values())
            or not math.isclose(sum(p.values()), 1, abs_tol=0.01)
        ):
            raise ValueError("probabilities must each be in [0, 1] and sum to 1")
        return self


class RoutedEvent(PredictionEvent):
    """An event that names its model version, as published to Kafka."""

    model: str
    version: str


class EventBatch(In):
    events: list[PredictionEvent] = Field(min_length=1, max_length=1000)


class LabelIn(In):
    prediction_id: str = Field(min_length=1, max_length=200)
    actual: Scalar
    observed_at: AwareDatetime | None = None


class LabelBatch(In):
    labels: list[LabelIn] = Field(min_length=1, max_length=5000)


class IngestResult(BaseModel):
    accepted: int
    duplicates: int


class LabelResult(BaseModel):
    updated: int
    unknown_prediction_ids: list[str]


class PredictionOut(Out):
    id: int
    prediction_id: str
    version_id: str
    occurred_at: datetime
    features: dict[str, Any]
    predicted: str | float | None
    confidence: float | None
    probabilities: dict[str, float] | None
    actual: str | float | None
    actual_at: datetime | None
    latency_ms: float | None
    metadata: dict[str, Any]
    source: str
    ingested_at: datetime


class IngestionFailureOut(Out):
    id: str
    version_id: str | None
    source: str
    reason: str
    detail: dict[str, Any]
    created_at: datetime


# --- monitoring -----------------------------------------------------------------------------


class RunCreate(In):
    """Omit both bounds to evaluate the model's configured window, ending now."""

    window_start: AwareDatetime | None = None
    window_end: AwareDatetime | None = None
    trigger: Literal["manual", "schedule", "demo"] = "manual"

    @model_validator(mode="after")
    def _bounds(self) -> "RunCreate":
        if (self.window_start is None) != (self.window_end is None):
            raise ValueError("give both window_start and window_end, or neither")
        if self.window_start and self.window_end and self.window_start >= self.window_end:
            raise ValueError("window_start must be before window_end")
        return self


class RunOut(Out):
    id: str
    version_id: str
    status: RunStatus
    trigger: str
    window_start: datetime
    window_end: datetime
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    error: str | None
    health: Health | None
    n_predictions: int | None
    n_labeled: int | None
    findings: list[Any] | None
    performance: dict[str, Any] | None
    data_drift: dict[str, Any] | None
    prediction_drift: dict[str, Any] | None
    anomaly_summary: dict[str, Any] | None


class RunDetail(RunOut):
    config: dict[str, Any]


class FeatureDriftOut(Out):
    feature: str
    verdict: str
    drifted: bool
    result: dict[str, Any]


class AnomalyOut(Out):
    id: int
    run_id: str
    score: float
    reasons: list[dict[str, Any]]
    prediction: PredictionOut


# --- alerts and reports ---------------------------------------------------------------------


class AlertRuleOut(Out):
    id: str
    kind: AlertKind
    severity: Severity
    threshold: float
    enabled: bool


class AlertRuleUpdate(In):
    severity: Severity | None = None
    threshold: float | None = Field(None, ge=0, allow_inf_nan=False)
    enabled: bool | None = None


class AlertEventOut(Out):
    event: str
    actor: str
    note: str
    created_at: datetime


class AlertOut(Out):
    id: str
    model_id: str
    model_name: str
    version_id: str
    version: str
    run_id: str | None
    kind: AlertKind
    severity: Severity
    status: AlertStatus
    message: str
    evidence: dict[str, Any]
    occurrences: int
    created_at: datetime
    last_seen_at: datetime


class AlertDetail(AlertOut):
    events: list[AlertEventOut]


class AlertAction(In):
    note: str = Field("", max_length=2000)


class ReportOut(Out):
    id: str
    run_id: str
    created_by: str
    created_at: datetime
    content: dict[str, Any]


class ReportDetail(ReportOut):
    markdown: str
