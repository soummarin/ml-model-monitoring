"""Fixed-window rate limiting.

Redis holds the counters when configured, so the limit is shared by every API process.
Without Redis the counters are per process, which is adequate for a single-process setup.
"""

import threading
import time
from functools import lru_cache

import redis

from modelpulse.config import get_settings
from modelpulse.errors import RateLimited
from modelpulse.logs import get_logger

log = get_logger(__name__)


class RateLimiter:
    def __init__(self, redis_url: str | None) -> None:
        self._redis = (
            redis.Redis.from_url(redis_url, socket_timeout=0.5, socket_connect_timeout=0.5)
            if redis_url
            else None
        )
        self._local: dict[str, tuple[int, int]] = {}
        self._lock = threading.Lock()

    def _count(self, key: str, window: int) -> int:
        if self._redis is not None:
            try:
                pipe = self._redis.pipeline()
                pipe.incr(f"modelpulse:rl:{key}:{window}")
                pipe.expire(f"modelpulse:rl:{key}:{window}", 120)
                return int(pipe.execute()[0])
            except redis.RedisError as exc:
                log.warning("rate_limiter_redis_unavailable", error=str(exc))
        with self._lock:
            if len(self._local) > 10_000:
                self._local = {k: v for k, v in self._local.items() if v[0] == window}
            current, count = self._local.get(key, (window, 0))
            count = count + 1 if current == window else 1
            self._local[key] = (window, count)
            return count

    def hit(self, key: str, limit: int) -> None:
        now = time.time()
        if self._count(key, int(now // 60)) > limit:
            wait = 60 - int(now % 60)
            raise RateLimited(f"Too many requests. Try again in {wait} seconds.", {"retry": wait})


@lru_cache
def get_limiter() -> RateLimiter:
    return RateLimiter(get_settings().redis_url)
