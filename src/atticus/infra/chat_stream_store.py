"""Redis-backed store for real-time chat stream events.

Each trace gets two Redis keys (hash tag {trace_id} 保证集群下同 trace 在同一 slot，pipeline 可用):
  - `chat:{trace_id}:stream`   — a list of JSON-encoded event dicts (append-only)
  - `chat:{trace_id}:done`     — "1" when the agent has finished processing

Both keys expire after STREAM_TTL_SECONDS so Redis doesn't grow unbounded.
The final answer text is persisted only in MongoDB (not streamed via Redis).

Write side (called from background task):
    store = ChatStreamStore()
    await store.push_event(trace_id, {"type": "tool_start", "tool": "search", ...})
    await store.mark_done(trace_id)

Read side (called from pendingTrace endpoint):
    snapshot = await store.get_snapshot(trace_id)
    # snapshot.events   — list of event dicts
    # snapshot.done     — True when agent finished
"""

import json
import logging
from dataclasses import dataclass, field
from typing import Any, Optional

from atticus.infra.redis_client import get_redis_client

logger = logging.getLogger(__name__)

# Keys expire after 10 minutes — plenty of time for polling; final answer
# lives in MongoDB so we don't need Redis to be durable.
STREAM_TTL_SECONDS = 600

_KEY_EVENTS = "atticus:{trace_id}:stream"
_KEY_DONE = "atticus:{trace_id}:done"


@dataclass
class StreamSnapshot:
    """A point-in-time snapshot of the stream for a trace."""
    events: list[dict[str, Any]] = field(default_factory=list)
    done: bool = False


class ChatStreamStore:
    """Read/write streaming events for a single chat trace via Redis."""

    # ------------------------------------------------------------------
    # Write side
    # ------------------------------------------------------------------

    async def push_event(self, trace_id: str, event: dict[str, Any]) -> None:
        """Append a stream event (tool_start, tool_end, etc.)."""
        r = get_redis_client()
        if r is None:
            return
        key = _KEY_EVENTS.format(trace_id=trace_id)
        try:
            await r.rpush(key, json.dumps(event, ensure_ascii=False))
            await r.expire(key, STREAM_TTL_SECONDS)
        except Exception:
            logger.warning("Failed to push stream event for %s", trace_id, exc_info=True)

    async def mark_done(self, trace_id: str) -> None:
        """Signal that the agent has finished processing this trace."""
        r = get_redis_client()
        if r is None:
            return
        key = _KEY_DONE.format(trace_id=trace_id)
        try:
            await r.set(key, "1", ex=STREAM_TTL_SECONDS)
        except Exception:
            logger.warning("Failed to mark done for %s", trace_id, exc_info=True)

    # ------------------------------------------------------------------
    # Read side
    # ------------------------------------------------------------------

    async def get_snapshot(self, trace_id: str) -> Optional[StreamSnapshot]:
        """Read the latest snapshot for a trace.

        Returns None if Redis is unavailable (caller should fall back to MongoDB).
        """
        r = get_redis_client()
        if r is None:
            return None

        try:
            pipe = r.pipeline(transaction=False)
            pipe.lrange(_KEY_EVENTS.format(trace_id=trace_id), 0, -1)
            pipe.get(_KEY_DONE.format(trace_id=trace_id))
            raw_events, done_flag = await pipe.execute()

            events = []
            for raw in (raw_events or []):
                try:
                    events.append(json.loads(raw))
                except json.JSONDecodeError:
                    pass

            return StreamSnapshot(
                events=events,
                done=done_flag == "1",
            )
        except Exception:
            logger.warning("Failed to get stream snapshot for %s", trace_id, exc_info=True)
            return None
