"""Resilience engine: bounded retries, async timeouts, fallback routing, and observability metrics."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
import hashlib
import time
from typing import Any, Awaitable, Callable

import httpx

from app.models import ResilienceTrace


class ResponseTTLCache:
    """Lightweight deterministic TTL cache for measuring performance/latency optimization."""

    def __init__(self, max_size: int = 128, ttl_seconds: float = 300.0) -> None:
        self.max_size = max_size
        self.ttl_seconds = ttl_seconds
        self._store: OrderedDict[str, tuple[float, Any]] = OrderedDict()

    @staticmethod
    def build_key(route: str, query: str, session_id: str) -> str:
        normalized = f"{route}|{session_id}|{query.strip().lower()}"
        return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:24]

    def get(self, key: str) -> Any | None:
        item = self._store.get(key)
        if not item:
            return None
        ts, val = item
        if (time.time() - ts) > self.ttl_seconds:
            self._store.pop(key, None)
            return None
        self._store.move_to_end(key)
        return val

    def set(self, key: str, value: Any) -> None:
        self._store[key] = (time.time(), value)
        self._store.move_to_end(key)
        while len(self._store) > self.max_size:
            self._store.popitem(last=False)


class ObservabilityMetrics:
    """Tracks request latencies, cache hit ratios, tool executions, and resilience events."""

    def __init__(self) -> None:
        self.total_requests: int = 0
        self.cache_hits: int = 0
        self.cache_misses: int = 0
        self.security_blocks: int = 0
        self.fallbacks_activated: int = 0
        self.uncached_latencies_ms: list[float] = []
        self.cached_latencies_ms: list[float] = []
        self.route_counts: dict[str, int] = {}

    def record(
        self,
        route: str,
        latency_ms: float,
        cache_hit: bool,
        security_blocked: bool = False,
        fallback_used: bool = False,
    ) -> None:
        self.total_requests += 1
        self.route_counts[route] = self.route_counts.get(route, 0) + 1
        if security_blocked:
            self.security_blocks += 1
        if fallback_used:
            self.fallbacks_activated += 1
        if cache_hit:
            self.cache_hits += 1
            self.cached_latencies_ms.append(latency_ms)
        else:
            self.cache_misses += 1
            self.uncached_latencies_ms.append(latency_ms)

    def snapshot(self) -> dict[str, Any]:
        avg_uncached = (
            round(sum(self.uncached_latencies_ms) / len(self.uncached_latencies_ms), 2)
            if self.uncached_latencies_ms
            else 0.0
        )
        avg_cached = (
            round(sum(self.cached_latencies_ms) / len(self.cached_latencies_ms), 2)
            if self.cached_latencies_ms
            else 0.0
        )
        speedup = (
            round(avg_uncached / max(avg_cached, 0.05), 2)
            if avg_cached > 0 and avg_uncached > 0
            else 0.0
        )
        return {
            "total_requests": self.total_requests,
            "cache_hits": self.cache_hits,
            "cache_misses": self.cache_misses,
            "cache_hit_rate_pct": round(
                (self.cache_hits / max(self.total_requests, 1)) * 100, 2
            ),
            "avg_uncached_latency_ms": avg_uncached,
            "avg_cached_latency_ms": avg_cached,
            "latency_speedup_factor": speedup,
            "security_blocks": self.security_blocks,
            "fallbacks_activated": self.fallbacks_activated,
            "route_distribution": dict(self.route_counts),
        }


async def execute_with_resilience(
    primary_fn: Callable[[], Awaitable[Any]],
    fallback_fn: Callable[[str], Awaitable[Any]],
    timeout_seconds: float = 2.0,
    max_retries: int = 1,
    fallback_name: str = "local_contingency_rule_engine",
) -> tuple[Any, ResilienceTrace]:
    """
    Execute an async operation with strict timeout and bounded retries (never infinite loops).
    On failure or timeout, cleanly switches to fallback_fn without hallucinating results.
    """
    attempts = 0
    last_error_type: str | None = None
    last_error_msg: str = ""

    while attempts <= max_retries:
        attempts += 1
        try:
            result = await asyncio.wait_for(primary_fn(), timeout=timeout_seconds)
            return (
                result,
                ResilienceTrace(
                    fault_detected=False,
                    retries_attempted=attempts - 1,
                    fallback_activated=False,
                    degraded_mode=False,
                ),
            )
        except (asyncio.TimeoutError, httpx.TimeoutException) as exc:
            last_error_type = "UPSTREAM_TIMEOUT"
            last_error_msg = f"Timeout excedido ({timeout_seconds}s) en intento {attempts}: {type(exc).__name__}"
        except (httpx.HTTPError, ConnectionError, RuntimeError) as exc:
            last_error_type = "UPSTREAM_SERVICE_ERROR"
            last_error_msg = f"Fallo en servicio externo en intento {attempts}: {exc}"

    fallback_result = await fallback_fn(f"{last_error_type}: {last_error_msg}")
    return (
        fallback_result,
        ResilienceTrace(
            fault_detected=True,
            fault_type=last_error_type,
            retries_attempted=max_retries,
            fallback_activated=True,
            fallback_strategy=fallback_name,
            degraded_mode=True,
        ),
    )
