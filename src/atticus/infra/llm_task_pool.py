"""Process-local LLM task pool with priority-based queuing.

Controls per-Pod LLM concurrency: tasks within the limit run immediately
(identical to a bare ``asyncio.create_task``); excess tasks are queued in
a priority queue and drained as slots free up.

Priority values (lower = higher priority):
  0 — alert_analysis / alert_reanalyze  (core business)
  1 — chat_send / alert_discuss / inspection_discuss  (interactive)
  2 — agent_run  (generic agent run)
  3 — background_check  (async MCP dedup verification, lowest priority)

Note: inspection and recovery handlers run in YJob executor threads with
their own event loops, so they bypass this pool.  Their LLM concurrency
is naturally low (scheduled tasks, not user-driven).

Pod-crash safety: ``register_trace`` is called *before* ``submit()``, so
queued tasks that are lost when a Pod dies are recovered by the existing
``TraceRecoveryJob`` — no changes needed there.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Callable, Coroutine

from atticus.infra.config import dynamic_settings

logger = logging.getLogger(__name__)

PRIORITY_ALERT_ANALYSIS = 0
PRIORITY_CHAT = 1
PRIORITY_AGENT_RUN = 2
PRIORITY_BACKGROUND_CHECK = 3

_pool: LLMTaskPool | None = None


class LLMTaskPool:
    """Process-local pool that caps LLM concurrency and queues overflow."""

    def __init__(self, max_concurrent: int | None = None):
        self._max_concurrent = max_concurrent or _read_max_concurrent()
        self._running = 0
        # PriorityQueue items: (priority, timestamp, trace_id, coro_factory)
        self._queue: asyncio.PriorityQueue[tuple[int, float, str, Callable[[], Coroutine]]] = (
            asyncio.PriorityQueue()
        )
        self._started = False

    @property
    def max_concurrent(self) -> int:
        return self._max_concurrent

    def reload_config(self) -> None:
        """Re-read max_concurrent from dynamic config (hot-reload friendly)."""
        self._max_concurrent = _read_max_concurrent()

    async def start(self) -> None:
        if self._started:
            return
        self._started = True
        asyncio.create_task(self._drain_loop())
        logger.info("LLMTaskPool started (max_concurrent=%d)", self._max_concurrent)

    async def shutdown(self) -> None:
        self._started = False
        logger.info(
            "LLMTaskPool shutdown (running=%d, queued=%d)",
            self._running, self._queue.qsize(),
        )

    async def submit(
        self,
        trace_id: str,
        coro_factory: Callable[[], Coroutine],
        priority: int = PRIORITY_CHAT,
    ) -> None:
        """Submit a task. Runs immediately if under limit, otherwise queues."""
        self.reload_config()

        if self._running < self._max_concurrent:
            self._running += 1
            asyncio.create_task(self._run_and_release(trace_id, coro_factory))
        else:
            logger.info(
                "LLM pool full (%d/%d), queuing trace_id=%s priority=%d",
                self._running, self._max_concurrent, trace_id, priority,
            )
            await self._queue.put((priority, time.monotonic(), trace_id, coro_factory))

    async def _run_and_release(
        self,
        trace_id: str,
        coro_factory: Callable[[], Coroutine],
    ) -> None:
        try:
            await coro_factory()
        except asyncio.CancelledError:
            logger.warning("LLMTaskPool: task cancelled trace_id=%s", trace_id)
        except Exception:
            logger.exception("LLMTaskPool: task failed trace_id=%s", trace_id)
        finally:
            self._running -= 1
            self._try_dequeue()

    def _try_dequeue(self) -> None:
        """Attempt to start the next queued task if a slot is available."""
        self.reload_config()
        if self._running >= self._max_concurrent:
            return
        try:
            priority, ts, trace_id, coro_factory = self._queue.get_nowait()
        except asyncio.QueueEmpty:
            return
        self._running += 1
        asyncio.create_task(self._run_and_release(trace_id, coro_factory))
        logger.info(
            "LLM pool dequeued trace_id=%s priority=%d (waited %.1fs)",
            trace_id, priority, time.monotonic() - ts,
        )

    async def _drain_loop(self) -> None:
        """Background loop that periodically drains the queue.

        Serves as a safety net in case ``_try_dequeue`` misses a slot
        (e.g. config hot-reload lowered max_concurrent then raised it).
        """
        while self._started:
            await asyncio.sleep(2)
            while self._running < self._max_concurrent and not self._queue.empty():
                self._try_dequeue()

    def stats(self) -> dict[str, Any]:
        return {
            "running": self._running,
            "queued": self._queue.qsize(),
            "max_concurrent": self._max_concurrent,
        }


def _read_max_concurrent() -> int:
    val = getattr(dynamic_settings, "llm_max_concurrent_per_pod", None)
    if val is not None:
        try:
            return max(int(val), 1)
        except (TypeError, ValueError):
            pass
    return 10


def get_task_pool() -> LLMTaskPool:
    """Return the singleton task pool (created lazily)."""
    global _pool
    if _pool is None:
        _pool = LLMTaskPool()
    return _pool
