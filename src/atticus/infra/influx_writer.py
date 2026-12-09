"""Async batch writer for InfluxDB 1.x.

Design goals (see ``specs/langfuse-quality-metrics/sketch.md``):

1. **Non-blocking emit** — ``emit()`` is a sync method that only calls
   ``Queue.put_nowait``. It never awaits, never raises.
2. **Fire-and-forget** — business code is the *source* of metrics and must
   never be slowed down or broken by Influx availability.
3. **No-op when unconfigured** — if ``influx_write_config`` is empty or
   malformed, the writer doesn't start a background task and ``emit`` is a
   pure no-op, so local/test environments require zero Influx dependency.
4. **Back-pressure safe** — the queue has a fixed size; when full, the
   oldest point is dropped (logged, rate-limited) rather than blocking the
   producer.
5. **Self-healing background loop** — the flush loop catches all
   exceptions and continues, ensuring a single bad batch cannot stop
   metric delivery.

The writer is a process-local singleton managed by ``main.py::lifespan``.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Optional

import httpx

from atticus.infra.config import dynamic_settings

logger = logging.getLogger(__name__)

_DEFAULT_QUEUE_MAXSIZE = 2000
_DEFAULT_BATCH_SIZE = 100
_DEFAULT_MAX_BATCH_SIZE = 500
_DEFAULT_FLUSH_INTERVAL_SECONDS = 5.0
_DEFAULT_HTTP_TIMEOUT_SECONDS = 3.0
_DROP_LOG_THROTTLE_SECONDS = 30.0


@dataclass(frozen=True)
class InfluxPoint:
    """A single data point to be written in line protocol format.

    Timestamp is unix-nanoseconds; use ``InfluxPoint.from_datetime`` or
    ``InfluxPoint.now`` to construct.
    """

    measurement: str
    tags: dict[str, str] = field(default_factory=dict)
    fields: dict[str, object] = field(default_factory=dict)
    timestamp_ns: Optional[int] = None

    @classmethod
    def now(
        cls,
        measurement: str,
        tags: Optional[dict[str, str]] = None,
        fields: Optional[dict[str, object]] = None,
    ) -> InfluxPoint:
        return cls(
            measurement=measurement,
            tags=tags or {},
            fields=fields or {},
            timestamp_ns=time.time_ns(),
        )


@dataclass
class _Connection:
    """Resolved Influx 1.x write connection."""

    url: str
    db: str
    rp: Optional[str]
    username: Optional[str]
    password: Optional[str]

    @property
    def write_url(self) -> str:
        params = [("db", self.db)]
        if self.rp:
            params.append(("rp", self.rp))
        qs = "&".join(f"{k}={v}" for k, v in params)
        base = self.url.rstrip("/")
        return f"{base}/write?{qs}"

    @property
    def basic_auth(self) -> Optional[tuple[str, str]]:
        if self.username and self.password:
            return (self.username, self.password)
        return None


def _resolve_connection() -> Optional[_Connection]:
    """Parse ``influx_write_config`` JSON into a ``_Connection`` or None.

    Returns None (writer runs in no-op) when:
    - config is empty / whitespace
    - JSON parse fails
    - required fields (``url``, ``db``) are missing

    All errors are logged at warning level — they do NOT propagate.
    """
    raw = dynamic_settings.influx_write_config or ""
    if isinstance(raw, str):
        raw = raw.strip()
    if not raw:
        return None

    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except Exception as exc:
        logger.warning("influx_write_config: invalid JSON, writer stays disabled: %s", exc)
        return None

    if not isinstance(data, dict):
        logger.warning("influx_write_config: expected JSON object, got %s", type(data).__name__)
        return None

    url = (data.get("url") or "").strip()
    db = (data.get("db") or "").strip()
    if not url or not db:
        logger.warning("influx_write_config: 'url' or 'db' missing, writer stays disabled")
        return None

    return _Connection(
        url=url,
        db=db,
        rp=(data.get("rp") or None),
        username=(data.get("username") or None),
        password=(data.get("password") or None),
    )


def _escape_tag(value: str) -> str:
    """Line protocol tag key/value escaping: spaces, commas, equals."""
    return (
        str(value).replace("\\", "\\\\").replace(" ", "\\ ").replace(",", "\\,").replace("=", "\\=")
    )


def _escape_measurement(value: str) -> str:
    return str(value).replace("\\", "\\\\").replace(" ", "\\ ").replace(",", "\\,")


def _escape_field_key(value: str) -> str:
    return (
        str(value).replace("\\", "\\\\").replace(" ", "\\ ").replace(",", "\\,").replace("=", "\\=")
    )


def _format_field_value(value: object) -> Optional[str]:
    """Format a field value per line protocol. Returns None to skip the field."""
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return f"{value}i"
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            return None
        return repr(value)
    if isinstance(value, str):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    escaped = str(value).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def point_to_line(point: InfluxPoint) -> Optional[str]:
    """Serialize a point to line protocol. Returns None if the point has no valid fields."""
    try:
        measurement = _escape_measurement(point.measurement)
        if not measurement:
            return None

        tag_parts: list[str] = []
        for k, v in sorted(point.tags.items()):
            if k is None or v is None or v == "":
                continue
            tag_parts.append(f"{_escape_tag(k)}={_escape_tag(v)}")
        tags_str = "," + ",".join(tag_parts) if tag_parts else ""

        field_parts: list[str] = []
        for k, v in point.fields.items():
            formatted = _format_field_value(v)
            if formatted is None:
                continue
            field_parts.append(f"{_escape_field_key(k)}={formatted}")
        if not field_parts:
            return None
        fields_str = ",".join(field_parts)

        ts = point.timestamp_ns if point.timestamp_ns is not None else time.time_ns()
        return f"{measurement}{tags_str} {fields_str} {ts}"
    except Exception as exc:
        logger.warning("point_to_line failed, dropping point: %s", exc)
        return None


class InfluxWriter:
    """Async batch writer. See module docstring for invariants."""

    def __init__(
        self,
        queue_maxsize: int = _DEFAULT_QUEUE_MAXSIZE,
        batch_size: int = _DEFAULT_BATCH_SIZE,
        max_batch_size: int = _DEFAULT_MAX_BATCH_SIZE,
        flush_interval_seconds: float = _DEFAULT_FLUSH_INTERVAL_SECONDS,
        http_timeout_seconds: float = _DEFAULT_HTTP_TIMEOUT_SECONDS,
    ) -> None:
        self._queue_maxsize = queue_maxsize
        self._batch_size = batch_size
        self._max_batch_size = max_batch_size
        self._flush_interval_seconds = flush_interval_seconds
        self._http_timeout_seconds = http_timeout_seconds

        self._queue: Optional[asyncio.Queue[InfluxPoint]] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._flush_task: Optional[asyncio.Task] = None
        self._client: Optional[httpx.AsyncClient] = None
        self._connection: Optional[_Connection] = None
        self._started = False
        self._closed = False
        self._last_drop_log_ts: float = 0.0

        self._dropped_count = 0
        self._flushed_count = 0
        self._failed_count = 0

    @property
    def enabled(self) -> bool:
        return self._started and self._connection is not None

    @property
    def stats(self) -> dict[str, int]:
        return {
            "dropped": self._dropped_count,
            "flushed": self._flushed_count,
            "failed": self._failed_count,
            "queue_size": self._queue.qsize() if self._queue else 0,
        }

    async def start(self) -> None:
        """Start the background flush loop. Idempotent. Safe to call without config."""
        if self._started:
            return
        self._started = True
        self._closed = False

        self._connection = _resolve_connection()
        if self._connection is None:
            logger.info("InfluxWriter: no valid influx_write_config, running in no-op mode")
            return

        self._loop = asyncio.get_running_loop()
        self._queue = asyncio.Queue(maxsize=self._queue_maxsize)
        self._client = httpx.AsyncClient(timeout=self._http_timeout_seconds)
        self._flush_task = asyncio.create_task(self._flush_loop())
        logger.info(
            "InfluxWriter started (url=%s db=%s rp=%s queue=%d batch=%d flush=%.1fs)",
            self._connection.url,
            self._connection.db,
            self._connection.rp or "-",
            self._queue_maxsize,
            self._batch_size,
            self._flush_interval_seconds,
        )

    async def stop(self, timeout: float = 5.0) -> None:
        """Drain the queue (best-effort, time-bounded) and shut down.

        Guaranteed to complete within ~``timeout`` seconds even if InfluxDB
        is unavailable.
        """
        if not self._started:
            return
        self._started = False
        self._closed = True

        if self._flush_task is not None:
            try:
                await asyncio.wait_for(self._drain_remaining(), timeout=timeout)
            except asyncio.TimeoutError:
                pending = self._queue.qsize() if self._queue else 0
                logger.warning(
                    "InfluxWriter.stop: drain timed out, dropping %d queued points", pending
                )
            finally:
                self._flush_task.cancel()
                try:
                    await self._flush_task
                except (asyncio.CancelledError, Exception):
                    pass
                self._flush_task = None

        if self._client is not None:
            try:
                await self._client.aclose()
            except Exception:
                pass
            self._client = None

        logger.info(
            "InfluxWriter stopped (flushed=%d dropped=%d failed_batches=%d)",
            self._flushed_count,
            self._dropped_count,
            self._failed_count,
        )

    def emit(self, point: InfluxPoint) -> None:
        """Non-blocking enqueue. Never raises; never awaits.

        No-op when the writer isn't started or has no valid connection.
        On queue-full, drops the oldest point to make room.
        """
        try:
            queue = self._queue
            if queue is None or self._closed:
                return
            try:
                queue.put_nowait(point)
            except asyncio.QueueFull:
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
                self._dropped_count += 1
                self._log_drop()
                try:
                    queue.put_nowait(point)
                except asyncio.QueueFull:
                    self._dropped_count += 1
        except Exception as exc:
            logger.debug("InfluxWriter.emit unexpected error (ignored): %s", exc)

    def _log_drop(self) -> None:
        now = time.monotonic()
        if now - self._last_drop_log_ts < _DROP_LOG_THROTTLE_SECONDS:
            return
        self._last_drop_log_ts = now
        logger.warning(
            "InfluxWriter: queue full, dropping oldest points (total_dropped=%d queue_maxsize=%d)",
            self._dropped_count,
            self._queue_maxsize,
        )

    async def _flush_loop(self) -> None:
        """Background loop: flush periodically or when batch size is reached."""
        assert self._queue is not None
        while not self._closed:
            try:
                batch = await self._collect_batch()
                if batch:
                    await self._flush_batch(batch)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("InfluxWriter flush loop: unexpected error, will retry")
                await asyncio.sleep(self._flush_interval_seconds)

    async def _collect_batch(self) -> list[InfluxPoint]:
        """Wait for at least one point, then drain up to batch_size within a time budget."""
        assert self._queue is not None
        batch: list[InfluxPoint] = []
        try:
            first = await asyncio.wait_for(self._queue.get(), timeout=self._flush_interval_seconds)
            batch.append(first)
        except asyncio.TimeoutError:
            return batch

        while len(batch) < self._batch_size:
            try:
                batch.append(self._queue.get_nowait())
            except asyncio.QueueEmpty:
                break

        if len(batch) > self._max_batch_size:
            extra = batch[self._max_batch_size :]
            for p in extra:
                try:
                    self._queue.put_nowait(p)
                except asyncio.QueueFull:
                    self._dropped_count += 1
            batch = batch[: self._max_batch_size]

        return batch

    async def _drain_remaining(self) -> None:
        """Flush all remaining points before shutdown (best-effort)."""
        assert self._queue is not None
        while True:
            batch: list[InfluxPoint] = []
            while len(batch) < self._max_batch_size:
                try:
                    batch.append(self._queue.get_nowait())
                except asyncio.QueueEmpty:
                    break
            if not batch:
                return
            try:
                await self._flush_batch(batch)
            except Exception:
                logger.exception("InfluxWriter: error during final drain")

    async def _flush_batch(self, batch: list[InfluxPoint]) -> None:
        """POST one batch to Influx. Retries once on failure, then drops."""
        assert self._connection is not None
        assert self._client is not None

        lines = [line for line in (point_to_line(p) for p in batch) if line]
        if not lines:
            return
        body = "\n".join(lines)

        attempt = 0
        last_error: Optional[Exception] = None
        while attempt < 2:
            try:
                resp = await self._client.post(
                    self._connection.write_url,
                    content=body,
                    auth=self._connection.basic_auth,
                    headers={"Content-Type": "application/octet-stream"},
                )
                if 200 <= resp.status_code < 300:
                    self._flushed_count += len(lines)
                    return
                last_error = RuntimeError(
                    f"influx write HTTP {resp.status_code}: {resp.text[:200]}"
                )
            except Exception as exc:
                last_error = exc
            attempt += 1

        self._failed_count += 1
        self._dropped_count += len(lines)
        logger.warning(
            "InfluxWriter: write failed after retry, dropping %d points: %s",
            len(lines),
            last_error,
        )


_writer: Optional[InfluxWriter] = None


def get_influx_writer() -> InfluxWriter:
    """Return the process-local singleton writer (creates on first call)."""
    global _writer
    if _writer is None:
        _writer = InfluxWriter()
    return _writer


def reset_influx_writer_for_tests() -> None:
    """Drop the singleton — for pytest fixtures only."""
    global _writer
    _writer = None
