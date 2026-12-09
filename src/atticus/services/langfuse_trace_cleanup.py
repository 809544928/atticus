"""Langfuse trace cleanup — delete old traces in oldest-first batches.

Driven by ``executor/handlers/langfuse_trace_cleanup_handler.py``. Always
deletes the oldest traces first by requesting ``orderBy=timestamp.asc`` from
``GET /api/public/traces`` with ``toTimestamp = now - retention_days``.

Key properties:
- **never raises**: any failure is logged and reflected in ``CleanupResult``
  counters; callers (the Yjob handler) should just log and move on.
- **bounded per run**: stops once ``max_delete_per_run`` traces have been
  enqueued for deletion, so a large backlog is consumed across multiple
  cron ticks instead of a single mega-run.
- **paced**: an optional sleep between batches gives Langfuse's background
  deletion queue (BullMQ → ClickHouse) room to drain.
- **cursor-by-timestamp**: each iteration uses the *previous batch's
  maximum timestamp* as the new lower bound. Naive "always page 1"
  pagination would re-fetch the same traces because Langfuse deletion
  is asynchronous — rows we just DELETE'd are still visible until the
  background worker drains the queue. Tracking a cursor avoids
  re-enqueuing identical IDs into the deletion queue.
- **dedup within a run**: even with the cursor, ties on ``timestamp``
  could cause overlap; we track seen IDs and skip them.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import httpx

from atticus.tools.langfuse_query.client import get_langfuse_client

logger = logging.getLogger(__name__)

# Lower bound for fromTimestamp — Langfuse public API requires a value, and
# we want "as old as it gets". We avoid 1970-01-01T00:00:00Z because
# Langfuse's ClickHouse layer rejects it as ``value 0 cannot be parsed as
# DateTime64(3)`` (HTTP 500). Year 2000 is safely before any real
# observability data and is accepted by ClickHouse.
_EPOCH_ISO = "2000-01-01T00:00:00Z"


@dataclass
class CleanupResult:
    cutoff: datetime
    scanned: int = 0
    deleted_batches: int = 0
    deleted_count: int = 0
    errors: list[str] = field(default_factory=list)


async def cleanup_old_traces(
    *,
    retention_days: int,
    batch_size: int,
    max_delete_per_run: int,
    interval_seconds: float = 1.0,
) -> CleanupResult:
    """Delete Langfuse traces older than ``now - retention_days``.

    Strategy:
    1. Compute ``cutoff = now(UTC) - retention_days``.
    2. Maintain a cursor ``from_ts`` starting at epoch. Each iteration calls
       ``list_traces(fromTimestamp=from_ts, toTimestamp=cutoff, page=1,
       limit=batch_size, orderBy=timestamp.asc)`` to get the oldest batch
       not yet seen this run.
    3. Filter out IDs we've already deleted in this run (defensive dedup
       against timestamp ties), then ``delete_traces([...])``.
    4. Advance ``from_ts`` to the batch's max timestamp so the next page
       skips traces we already enqueued — Langfuse deletion is async so
       those rows would otherwise stay visible and be re-enqueued.
    5. Sleep ``interval_seconds`` (skipped if 0) and loop until
       ``deleted_count`` reaches ``max_delete_per_run`` or a page is empty.

    All parameters must be sanitised by the caller (handler clamps them).
    """
    cutoff = datetime.now(timezone.utc) - timedelta(days=retention_days)
    cutoff_iso = cutoff.strftime("%Y-%m-%dT%H:%M:%SZ")
    result = CleanupResult(cutoff=cutoff)

    client = get_langfuse_client()
    if client is None:
        logger.info("langfuse_trace_cleanup: Langfuse client not configured, skip")
        return result

    seen_ids: set[str] = set()
    from_ts_iso = _EPOCH_ISO

    while result.deleted_count < max_delete_per_run:
        remaining = max_delete_per_run - result.deleted_count
        page_limit = min(batch_size, remaining)

        try:
            data = await client.list_traces(
                from_timestamp=from_ts_iso,
                to_timestamp=cutoff_iso,
                page=1,
                limit=page_limit,
                order_by="timestamp.asc",
            )
        except httpx.HTTPError as e:
            msg = f"list_traces failed: {e}"
            logger.warning("langfuse_trace_cleanup: %s", msg)
            result.errors.append(msg)
            break
        except Exception as e:  # noqa: BLE001 - service must not raise
            msg = f"list_traces unexpected error: {e}"
            logger.exception("langfuse_trace_cleanup: %s", msg)
            result.errors.append(msg)
            break

        traces = data.get("data") or []
        if not traces:
            logger.info("langfuse_trace_cleanup: no more traces older than %s", cutoff_iso)
            break

        # Collect (id, timestamp) pairs and dedup against seen_ids.
        candidates: list[tuple[str, str]] = []
        max_ts: str = from_ts_iso
        for t in traces:
            if not isinstance(t, dict):
                continue
            tid = t.get("id")
            ts = t.get("timestamp") or ""
            if not tid:
                continue
            if ts > max_ts:
                max_ts = ts
            if tid in seen_ids:
                continue
            candidates.append((tid, ts))

        # Defensive client-side cap: never delete past max_delete_per_run.
        if len(candidates) > page_limit:
            candidates = candidates[:page_limit]

        result.scanned += len(candidates)

        if not candidates:
            # All IDs already seen this run — advance cursor and continue.
            # If max_ts didn't move either we'd loop forever, so break.
            if max_ts == from_ts_iso:
                logger.info(
                    "langfuse_trace_cleanup: page yielded no new IDs and "
                    "cursor cannot advance; stopping"
                )
                break
            from_ts_iso = max_ts
            continue

        trace_ids = [c[0] for c in candidates]
        try:
            await client.delete_traces(trace_ids)
        except httpx.HTTPError as e:
            msg = f"delete_traces (batch of {len(trace_ids)}) failed: {e}"
            logger.warning("langfuse_trace_cleanup: %s", msg)
            result.errors.append(msg)
            break
        except Exception as e:  # noqa: BLE001 - service must not raise
            msg = f"delete_traces unexpected error: {e}"
            logger.exception("langfuse_trace_cleanup: %s", msg)
            result.errors.append(msg)
            break

        seen_ids.update(trace_ids)
        result.deleted_batches += 1
        result.deleted_count += len(trace_ids)
        logger.info(
            "langfuse_trace_cleanup: batch %d ok size=%d total_deleted=%d/%d cursor=%s",
            result.deleted_batches,
            len(trace_ids),
            result.deleted_count,
            max_delete_per_run,
            max_ts,
        )

        # Advance cursor so the next request skips what we just enqueued.
        # If for some reason max_ts didn't move (no timestamp fields), we
        # rely on seen_ids dedup; but break to avoid infinite loops.
        if max_ts == from_ts_iso:
            logger.info(
                "langfuse_trace_cleanup: cursor did not advance (no timestamps); stopping"
            )
            break
        from_ts_iso = max_ts

        # A short page (< requested) means we've drained what's currently
        # visible; no point asking again immediately.
        if len(traces) < page_limit:
            logger.info(
                "langfuse_trace_cleanup: short page (%d < %d), assuming tail reached",
                len(traces),
                page_limit,
            )
            break

        if interval_seconds > 0 and result.deleted_count < max_delete_per_run:
            await asyncio.sleep(interval_seconds)

    return result
