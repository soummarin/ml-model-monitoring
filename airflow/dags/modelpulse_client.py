"""Small API client for the DAGs. Uses only the standard library.

The DAGs drive ModelPulse through its public API with an engineer key. They hold no database
credentials and contain no monitoring logic, so a scheduled run and a manual run are the same.
"""

import json
import os
import time
import urllib.error
import urllib.request
from typing import Any


class ApiError(RuntimeError):
    pass


def call(method: str, path: str, body: dict[str, Any] | None = None) -> Any:
    base = os.environ.get("MODELPULSE_API_URL", "http://localhost:8000")
    if not base.startswith(("http://", "https://")):
        raise ApiError("MODELPULSE_API_URL must be an http or https address.")
    request = urllib.request.Request(  # noqa: S310 - scheme checked above
        f"{base}/api/v1{path}",
        method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={
            "X-API-Key": os.environ["MODELPULSE_API_KEY"],
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310
            return json.load(response)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:500]
        raise ApiError(f"{method} {path} returned {exc.code}: {detail}") from exc


def active_versions() -> list[dict[str, Any]]:
    return [
        {"version_id": v["id"], "name": f"{m['name']} {v['version']}",
         "window_hours": m["config"]["window_hours"]}
        for m in call("GET", "/models")
        if m["is_active"]
        for v in m["versions"]
        if v["is_active"]
    ]


def wait_for_run(run_id: str, timeout: float = 900, poll: float = 3) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while True:
        run = call("GET", f"/runs/{run_id}")
        if run["status"] == "succeeded":
            return run
        if run["status"] == "failed":
            raise ApiError(f"Run {run_id} failed: {run['error']}")
        if time.monotonic() > deadline:
            raise ApiError(f"Run {run_id} did not finish in {timeout:.0f} s. Is the worker up?")
        time.sleep(poll)
