"""Daily monitoring: one mapped task per active model version, then a report for each run."""

from datetime import datetime, timedelta, timezone

import modelpulse_client as mp
from airflow.sdk import dag, get_current_context, task


@dag(
    dag_id="modelpulse_daily_monitoring",
    description="Evaluate every active model version and write a report",
    schedule="0 2 * * *",
    start_date=datetime(2026, 1, 1, tzinfo=timezone.utc),
    catchup=False,
    max_active_runs=1,
    default_args={"retries": 2, "retry_delay": timedelta(minutes=2)},
    tags=["modelpulse"],
)
def daily_monitoring():
    @task
    def list_versions() -> list[dict]:
        return mp.active_versions()

    # Mapped tasks fail and retry on their own, so one broken model does not stop the others.
    @task(max_active_tis_per_dag=4)
    def monitor(version: dict) -> str:
        # The window ends at the scheduled time, so a late or repeated run covers the same data.
        end = get_current_context().get("data_interval_end") or datetime.now(timezone.utc)
        start = end - timedelta(hours=version["window_hours"])
        run = mp.call("POST", f"/versions/{version['version_id']}/runs", {
            "window_start": start.isoformat(), "window_end": end.isoformat(),
            "trigger": "schedule",
        })
        done = mp.wait_for_run(run["id"])
        print(f"{version['name']}: {done['health']}, {len(done['findings'])} findings")
        return run["id"]

    @task
    def report(monitoring_run: str) -> str:
        return mp.call("POST", f"/runs/{monitoring_run}/reports", {})["id"]

    report.expand(monitoring_run=monitor.expand(version=list_versions()))


daily_monitoring()
