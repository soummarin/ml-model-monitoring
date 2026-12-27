"""Background worker: executes queued monitoring runs and sweeps for silent failures."""

import signal
import threading
import time

from modelpulse.config import get_settings
from modelpulse.db import session_factory
from modelpulse.logs import get_logger
from modelpulse.services import alerts, monitoring

log = get_logger(__name__)


def run(once: bool = False) -> int:
    """Drain the queue. With ``once`` it returns when the queue is empty."""
    s = get_settings()
    stop = threading.Event()
    if not once:
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, lambda *_: stop.set())
    log.info("worker_started")
    processed, next_sweep = 0, 0.0
    while not stop.is_set():
        try:
            if time.monotonic() >= next_sweep:
                with session_factory()() as db:
                    alerts.sweep(db)
                    db.commit()
                next_sweep = time.monotonic() + s.worker_sweep_seconds
            if monitoring.process_next():
                processed += 1
                continue
        except Exception:
            if once:
                raise
            log.exception("worker_iteration_failed")  # for example, the database restarting
        if once:
            break
        stop.wait(s.worker_poll_seconds)
    log.info("worker_stopped", processed=processed)
    return processed
