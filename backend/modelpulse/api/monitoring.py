from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query
from fastapi.responses import HTMLResponse, PlainTextResponse
from pydantic import AwareDatetime
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from modelpulse.api.deps import Db, Engineer, Viewer
from modelpulse.api.predictions import prediction_out
from modelpulse.config import get_settings
from modelpulse.errors import Invalid, NotFound
from modelpulse.models import (
    Alert,
    AlertKind,
    AlertRule,
    AlertStatus,
    Anomaly,
    FeatureDrift,
    Health,
    Model,
    MonitoringRun,
    Prediction,
    Report,
    RunStatus,
    Severity,
)
from modelpulse.schemas import (
    AlertAction,
    AlertDetail,
    AlertOut,
    AlertRuleOut,
    AlertRuleUpdate,
    AnomalyOut,
    FeatureDriftOut,
    Page,
    ReportDetail,
    ReportOut,
    RunCreate,
    RunDetail,
    RunOut,
)
from modelpulse.security import create_view_token, decode_view_token
from modelpulse.services import (
    alerts,
    comparison,
    evaluation,
    evidently_report,
    monitoring,
    registry,
    reports,
)

router = APIRouter(tags=["monitoring"])
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0)]


def _run(db: Db, run_id: str) -> MonitoringRun:
    run = db.get(MonitoringRun, run_id)
    if run is None:
        raise NotFound("Monitoring run not found.")
    return run


# --- runs -----------------------------------------------------------------------------------


@router.post("/versions/{version_id}/runs", response_model=RunDetail, status_code=202)
def create_run(_: Engineer, version_id: str, data: RunCreate, db: Db) -> MonitoringRun:
    """Queue a run. A worker executes it; poll GET /runs/{id} for the result."""
    return monitoring.enqueue(db, registry.get_version(db, version_id), data)


@router.get("/versions/{version_id}/runs")
def list_runs(
    _: Viewer, version_id: str, db: Db, limit: Limit = 50, offset: Offset = 0
) -> Page[RunOut]:
    where = MonitoringRun.version_id == version_id
    total = db.scalar(select(func.count()).select_from(MonitoringRun).where(where)) or 0
    rows = db.scalars(
        select(MonitoringRun)
        .where(where)
        .order_by(MonitoringRun.window_end.desc(), MonitoringRun.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    return Page(items=[RunOut.model_validate(r) for r in rows], total=total)


@router.get("/runs/{run_id}", response_model=RunDetail)
def get_run(_: Viewer, run_id: str, db: Db) -> MonitoringRun:
    return _run(db, run_id)


@router.get("/runs/{run_id}/features", response_model=list[FeatureDriftOut])
def run_features(_: Viewer, run_id: str, db: Db) -> list[FeatureDrift]:
    rows = db.scalars(select(FeatureDrift).where(FeatureDrift.run_id == _run(db, run_id).id)).all()
    return sorted(rows, key=lambda r: (not r.drifted, -(r.result.get("effect") or 0)))


@router.get("/runs/{run_id}/anomalies")
def run_anomalies(
    _: Viewer,
    run_id: str,
    db: Db,
    rule: str | None = None,
    feature: str | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> Page[AnomalyOut]:
    where = [Anomaly.run_id == _run(db, run_id).id]
    if rule:
        where.append(Anomaly.reasons.contains([{"rule": rule}]))
    if feature:
        where.append(Anomaly.reasons.contains([{"feature": feature}]))
    total = db.scalar(select(func.count()).select_from(Anomaly).where(*where)) or 0
    rows = db.scalars(
        select(Anomaly)
        .where(*where)
        .options(selectinload(Anomaly.prediction))
        .order_by(Anomaly.score.desc(), Anomaly.id)
        .limit(limit)
        .offset(offset)
    )
    return Page(
        total=total,
        items=[
            AnomalyOut(
                id=a.id,
                run_id=a.run_id,
                score=a.score,
                reasons=a.reasons,
                prediction=prediction_out(a.prediction),
            )
            for a in rows
        ],
    )


@router.post("/runs/{run_id}/evidently-link")
def evidently_link(_: Viewer, run_id: str, db: Db) -> dict[str, str]:
    """A five-minute link to the report. An iframe cannot send an Authorization header."""
    return {"url": f"/api/v1/evidently/{create_view_token(_run(db, run_id).id)}"}


@router.get("/evidently/{token}", response_class=HTMLResponse)
def run_evidently(token: str, db: Db) -> HTMLResponse:
    """Standalone Evidently report. The sandbox gives its scripts an opaque origin."""
    run = _run(db, decode_view_token(token))
    return HTMLResponse(
        evidently_report.html(db, run),
        headers={"Content-Security-Policy": "sandbox allow-scripts"},
    )


# --- performance and comparison -------------------------------------------------------------


def _bounds(start: datetime, end: datetime) -> None:
    if start >= end:
        raise Invalid("start must be before end.")


@router.get("/versions/{version_id}/performance")
def performance(
    _: Viewer,
    version_id: str,
    db: Db,
    start: AwareDatetime,
    end: AwareDatetime,
    bucket: Literal["hour", "day", "week"] = "day",
) -> dict[str, Any]:
    """Metrics for any period, computed on request from the stored predictions."""
    _bounds(start, end)
    version = registry.get_version(db, version_id)
    w = evaluation.load_window(db, version, start, end, get_settings().max_run_predictions)
    min_labels = version.model.config["min_labels"]
    labeled = int(w.labeled.sum())
    status, reason = "evaluated", None
    if labeled == 0:
        status, reason = "labels_unavailable", "No ground-truth labels exist for this period."
    elif labeled < min_labels:
        status = "insufficient_labels"
        reason = f"{labeled} labels in this period; {min_labels} required."
    ok = status == "evaluated"
    return {
        "status": status,
        "reason": reason,
        "predictions": w.total,
        "evaluated_rows": len(w.ids),
        "labeled": labeled,
        "min_labels": min_labels,
        "primary_metric": version.model.config["primary_metric"],
        "result": evaluation.evaluate_window(version, w) if ok else None,
        "primary": evaluation.primary_change(version, w) if ok else None,
        "baseline": evaluation.baseline(version),
        "latency": evaluation.latency_summary(w),
        "trend": evaluation.trend(version, w, bucket, min_labels),
    }


@router.get("/versions/{version_id}/coverage")
def coverage(_: Viewer, version_id: str, db: Db) -> dict[str, Any]:
    """First and last prediction time, used to choose sensible default periods."""
    first, last, count, labeled = db.execute(
        select(
            func.min(Prediction.occurred_at),
            func.max(Prediction.occurred_at),
            func.count(),
            func.count(
                func.coalesce(
                    Prediction.actual_label,
                    func.cast(Prediction.actual_value, Prediction.actual_label.type),
                )
            ),
        ).where(Prediction.version_id == registry.get_version(db, version_id).id)
    ).one()
    return {"first": first, "last": last, "predictions": count, "labeled": labeled}


@router.get("/compare")
def compare(
    _: Viewer, a: str, b: str, start: AwareDatetime, end: AwareDatetime, db: Db
) -> dict[str, Any]:
    _bounds(start, end)
    return comparison.compare(
        db, registry.get_version(db, a), registry.get_version(db, b), start, end
    )


# --- alerts ---------------------------------------------------------------------------------


def _alert_out(a: Alert) -> dict[str, Any]:
    fields = (
        "id",
        "model_id",
        "version_id",
        "run_id",
        "kind",
        "severity",
        "status",
        "message",
        "evidence",
        "occurrences",
        "created_at",
        "last_seen_at",
    )
    return {f: getattr(a, f) for f in fields} | {
        "model_name": a.model.name,
        "version": a.version.version,
    }


def _alert(db: Db, alert_id: str) -> Alert:
    alert = db.get(Alert, alert_id, with_for_update=True)
    if alert is None:
        raise NotFound("Alert not found.")
    return alert


def _alert_detail(db: Db, alert: Alert) -> AlertDetail:
    db.flush()
    db.refresh(alert)
    return AlertDetail(**_alert_out(alert), events=alert.events)


@router.get("/alerts")
def list_alerts(
    _: Viewer,
    db: Db,
    status: AlertStatus | None = None,
    severity: Severity | None = None,
    kind: AlertKind | None = None,
    model_id: str | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> Page[AlertOut]:
    where = []
    for column, value in (
        (Alert.status, status),
        (Alert.severity, severity),
        (Alert.kind, kind),
        (Alert.model_id, model_id),
    ):
        if value is not None:
            where.append(column == value)
    total = db.scalar(select(func.count()).select_from(Alert).where(*where)) or 0
    rows = db.scalars(
        select(Alert)
        .where(*where)
        .options(selectinload(Alert.model), selectinload(Alert.version))
        .order_by(Alert.last_seen_at.desc())
        .limit(limit)
        .offset(offset)
    )
    return Page(items=[AlertOut(**_alert_out(a)) for a in rows], total=total)


@router.get("/alerts/{alert_id}")
def get_alert(_: Viewer, alert_id: str, db: Db) -> AlertDetail:
    return _alert_detail(db, _alert(db, alert_id))


@router.post("/alerts/{alert_id}/acknowledge")
def acknowledge_alert(p: Engineer, alert_id: str, data: AlertAction, db: Db) -> AlertDetail:
    alert = _alert(db, alert_id)
    alerts.acknowledge(db, alert, p.label, data.note)
    return _alert_detail(db, alert)


@router.post("/alerts/{alert_id}/resolve")
def resolve_alert(p: Engineer, alert_id: str, data: AlertAction, db: Db) -> AlertDetail:
    alert = _alert(db, alert_id)
    alerts.resolve(db, alert, p.label, data.note)
    return _alert_detail(db, alert)


@router.get("/models/{model_id}/alert-rules", response_model=list[AlertRuleOut])
def list_rules(_: Viewer, model_id: str, db: Db) -> list[AlertRule]:
    rules = alerts.rules_for(db, registry.get_model(db, model_id).id)
    return [rules[k] for k in AlertKind if k in rules]


@router.patch("/alert-rules/{rule_id}", response_model=AlertRuleOut)
def update_rule(_: Engineer, rule_id: str, data: AlertRuleUpdate, db: Db) -> AlertRule:
    rule = db.get(AlertRule, rule_id)
    if rule is None:
        raise NotFound("Alert rule not found.")
    for field, value in data.model_dump(exclude_none=True).items():
        setattr(rule, field, value)
    return rule


@router.post("/monitoring/sweep")
def sweep(_: Engineer, db: Db) -> dict[str, list[str]]:
    """Check for missing data and ingestion failures now, instead of waiting for the worker."""
    return {"raised": alerts.sweep(db)}


# --- reports --------------------------------------------------------------------------------


@router.post("/runs/{run_id}/reports", response_model=ReportDetail, status_code=201)
def create_report(p: Engineer, run_id: str, db: Db) -> Report:
    return reports.generate(db, _run(db, run_id), p.label)


@router.get("/reports")
def list_reports(
    _: Viewer, db: Db, version_id: str | None = None, limit: Limit = 50, offset: Offset = 0
) -> Page[ReportOut]:
    q = select(Report).join(MonitoringRun)
    if version_id:
        q = q.where(MonitoringRun.version_id == version_id)
    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
    rows = db.scalars(q.order_by(Report.created_at.desc()).limit(limit).offset(offset))
    return Page(items=[ReportOut.model_validate(r) for r in rows], total=total)


@router.get("/reports/{report_id}", response_model=ReportDetail)
def get_report(_: Viewer, report_id: str, db: Db) -> Report:
    report = db.get(Report, report_id)
    if report is None:
        raise NotFound("Report not found.")
    return report


@router.get("/reports/{report_id}/markdown", response_class=PlainTextResponse)
def report_markdown(_: Viewer, report_id: str, db: Db) -> PlainTextResponse:
    return PlainTextResponse(
        get_report(_, report_id, db).markdown,
        media_type="text/markdown",
        headers={"Content-Disposition": f'attachment; filename="report-{report_id[:8]}.md"'},
    )


# --- overview -------------------------------------------------------------------------------


@router.get("/overview")
def overview(_: Viewer, db: Db) -> dict[str, Any]:
    now = datetime.now(UTC)
    models = db.scalars(
        select(Model).options(selectinload(Model.versions)).order_by(Model.name)
    ).all()
    items: list[dict[str, Any]] = []
    for m in models:
        for v in m.versions:
            runs = db.scalars(
                select(MonitoringRun)
                .where(
                    MonitoringRun.version_id == v.id, MonitoringRun.status == RunStatus.succeeded
                )
                .order_by(MonitoringRun.window_end.desc(), MonitoringRun.created_at.desc())
                .limit(30)
            ).all()
            last = db.scalar(
                select(func.max(Prediction.occurred_at)).where(Prediction.version_id == v.id)
            )
            items.append(
                {
                    "model_id": m.id,
                    "model": m.name,
                    "task_type": m.task_type.value,
                    "version_id": v.id,
                    "version": v.version,
                    "algorithm": v.algorithm,
                    "active": v.is_active and m.is_active,
                    "last_prediction_at": last,
                    "history": [
                        {
                            "run_id": r.id,
                            "window_start": r.window_start,
                            "window_end": r.window_end,
                            "health": r.health,
                            "predictions": r.n_predictions,
                            "labeled": r.n_labeled,
                            "primary": (r.performance or {}).get("primary"),
                            "drift_share": (r.data_drift or {}).get("share"),
                            "drifted": (r.data_drift or {}).get("drifted"),
                            "anomaly_rate": (r.anomaly_summary or {}).get("rate"),
                            "finding_count": len(r.findings or []),
                        }
                        for r in reversed(runs)
                    ],
                }
            )
    by_status = dict(db.execute(select(Alert.status, func.count()).group_by(Alert.status)).all())
    health = [i["history"][-1]["health"] for i in items if i["history"] and i["active"]]
    return {
        "generated_at": now,
        "versions": items,
        "alerts": {s.value: by_status.get(s, 0) for s in AlertStatus},
        "health": {h.value: health.count(h) for h in Health},
        "predictions_24h": db.scalar(
            select(func.count())
            .select_from(Prediction)
            .where(
                Prediction.occurred_at >= now - timedelta(hours=24), Prediction.occurred_at <= now
            )
        ),
        "queued_runs": db.scalar(
            select(func.count())
            .select_from(MonitoringRun)
            .where(MonitoringRun.status.in_([RunStatus.queued, RunStatus.running]))
        ),
    }
