"""Tests for ``atticus.infra.influx_writer``.

The guiding invariants (see ``specs/langfuse-quality-metrics/sketch.md``
Section "链路隔离 SLA"):

- ``emit()`` never raises and never blocks
- When ``influx_write_config`` is missing/invalid, the writer runs in
  no-op mode (no background task, no HTTP calls)
- When InfluxDB is unreachable, the business path is unaffected
- Queue overflow drops the oldest point rather than blocking producers
- The background flush loop self-heals from unexpected exceptions
- ``stop()`` is time-bounded, even if InfluxDB is unresponsive
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any
from unittest.mock import patch

import httpx
import pytest

from atticus.infra.influx_writer import (
    InfluxPoint,
    InfluxWriter,
    point_to_line,
    reset_influx_writer_for_tests,
)


@pytest.fixture(autouse=True)
def _reset_singleton():
    reset_influx_writer_for_tests()
    yield
    reset_influx_writer_for_tests()


class _FakeSettings:
    """Minimal stand-in for ``dynamic_settings`` used in the writer tests."""

    def __init__(self, influx_write_config: str = ""):
        self.influx_write_config = influx_write_config


def _patch_settings(cfg_value: str):
    """Return a context manager that patches dynamic_settings.influx_write_config."""
    return patch(
        "atticus.infra.influx_writer.dynamic_settings",
        _FakeSettings(cfg_value),
    )


def _valid_config() -> str:
    return json.dumps(
        {
            "url": "http://influx.test",
            "db": "atticus",
            "rp": "one_month",
            "username": "u",
            "password": "p",
        }
    )


class TestLineProtocol:
    def test_basic_point_serializes(self):
        p = InfluxPoint(
            measurement="m",
            tags={"a": "1", "b": "two words"},
            fields={"v": 3.5, "n": 10, "s": "hello"},
            timestamp_ns=1_700_000_000_000_000_000,
        )
        line = point_to_line(p)
        assert line is not None
        assert line.startswith("m,a=1,b=two\\ words ")
        assert "v=3.5" in line
        assert "n=10i" in line
        assert 's="hello"' in line
        assert line.endswith(" 1700000000000000000")

    def test_tag_values_are_escaped(self):
        p = InfluxPoint(
            measurement="m",
            tags={"key=k": "v,1"},
            fields={"x": 1},
            timestamp_ns=1,
        )
        line = point_to_line(p)
        assert "key\\=k=v\\,1" in line

    def test_empty_tag_values_are_skipped(self):
        p = InfluxPoint(
            measurement="m",
            tags={"a": "", "b": "x"},
            fields={"x": 1},
            timestamp_ns=1,
        )
        line = point_to_line(p)
        assert "a=" not in line.split(" ", 1)[0]
        assert "b=x" in line

    def test_no_fields_returns_none(self):
        p = InfluxPoint(measurement="m", tags={}, fields={}, timestamp_ns=1)
        assert point_to_line(p) is None

    def test_non_finite_float_is_dropped(self):
        p = InfluxPoint(
            measurement="m",
            tags={},
            fields={"good": 1.0, "bad": float("inf")},
            timestamp_ns=1,
        )
        line = point_to_line(p)
        assert "good=1.0" in line
        assert "bad=" not in line

    def test_bool_field(self):
        p = InfluxPoint(
            measurement="m",
            tags={},
            fields={"ok": True, "ng": False},
            timestamp_ns=1,
        )
        line = point_to_line(p)
        assert "ok=true" in line
        assert "ng=false" in line


@pytest.mark.asyncio
class TestNoOpMode:
    """When ``influx_write_config`` is absent/invalid, writer must be fully inert."""

    async def test_empty_config_runs_in_noop(self):
        with _patch_settings(""):
            w = InfluxWriter()
            await w.start()
            try:
                assert w.enabled is False
                assert w._flush_task is None
                w.emit(InfluxPoint.now("m", fields={"x": 1}))
                assert w.stats["queue_size"] == 0
            finally:
                await w.stop()

    async def test_invalid_json_runs_in_noop(self):
        with _patch_settings("{not json"):
            w = InfluxWriter()
            await w.start()
            try:
                assert w.enabled is False
                w.emit(InfluxPoint.now("m", fields={"x": 1}))
            finally:
                await w.stop()

    async def test_missing_db_runs_in_noop(self):
        with _patch_settings(json.dumps({"url": "http://x"})):
            w = InfluxWriter()
            await w.start()
            try:
                assert w.enabled is False
            finally:
                await w.stop()


@pytest.mark.asyncio
class TestNonBlockingEmit:
    async def test_emit_does_not_await_and_is_fast(self):
        with _patch_settings(_valid_config()):
            w = InfluxWriter(queue_maxsize=10_000)
            with patch("atticus.infra.influx_writer.httpx.AsyncClient"):
                await w.start()
                try:
                    start = time.perf_counter()
                    for _ in range(5_000):
                        w.emit(InfluxPoint.now("m", fields={"x": 1}))
                    elapsed = time.perf_counter() - start
                    assert elapsed < 0.5, f"emit too slow: {elapsed:.3f}s for 5000 points"
                finally:
                    await w.stop(timeout=0.1)

    async def test_emit_never_raises_when_writer_not_started(self):
        w = InfluxWriter()
        w.emit(InfluxPoint.now("m", fields={"x": 1}))  # should be a no-op, never raise


@pytest.mark.asyncio
class TestBackPressure:
    async def test_queue_full_drops_oldest(self):
        with _patch_settings(_valid_config()):
            w = InfluxWriter(queue_maxsize=5)
            with patch("atticus.infra.influx_writer.httpx.AsyncClient"):
                await w.start()
                try:
                    # Pause the flush loop to ensure the queue really fills.
                    assert w._flush_task is not None
                    w._flush_task.cancel()
                    try:
                        await w._flush_task
                    except BaseException:
                        pass
                    w._flush_task = None

                    for i in range(100):
                        w.emit(InfluxPoint.now("m", fields={"i": i}))

                    assert w.stats["dropped"] > 0
                    assert w._queue is not None
                    assert w._queue.qsize() <= 5
                finally:
                    await w.stop(timeout=0.1)


class _FakeResponse:
    def __init__(self, status_code: int, text: str = ""):
        self.status_code = status_code
        self.text = text


class _RecordingClient:
    """Fake ``httpx.AsyncClient`` capturing each POST for assertions."""

    def __init__(self, *args, **kwargs):
        self.calls: list[dict[str, Any]] = []
        self.response_factory = lambda: _FakeResponse(204)

    async def post(self, url, *, content=None, auth=None, headers=None):
        self.calls.append(
            {
                "url": url,
                "content": content,
                "auth": auth,
                "headers": headers,
            }
        )
        result = self.response_factory()
        if isinstance(result, BaseException):
            raise result
        return result

    async def aclose(self):
        pass


@pytest.mark.asyncio
class TestFlushBehavior:
    async def test_successful_flush_records_stats(self):
        client = _RecordingClient()
        with _patch_settings(_valid_config()):
            with patch(
                "atticus.infra.influx_writer.httpx.AsyncClient",
                lambda *a, **kw: client,
            ):
                w = InfluxWriter(batch_size=3, flush_interval_seconds=0.05)
                await w.start()
                try:
                    for i in range(3):
                        w.emit(InfluxPoint.now("m", fields={"i": i}))
                    for _ in range(20):
                        await asyncio.sleep(0.05)
                        if w.stats["flushed"] >= 3:
                            break
                    assert w.stats["flushed"] == 3
                    assert len(client.calls) == 1
                    body = client.calls[0]["content"]
                    assert body.count("\n") == 2  # 3 lines joined by 2 newlines
                finally:
                    await w.stop(timeout=0.5)

    async def test_write_url_and_auth_are_used(self):
        client = _RecordingClient()
        with _patch_settings(_valid_config()):
            with patch(
                "atticus.infra.influx_writer.httpx.AsyncClient",
                lambda *a, **kw: client,
            ):
                w = InfluxWriter(batch_size=1, flush_interval_seconds=0.05)
                await w.start()
                try:
                    w.emit(InfluxPoint.now("m", fields={"x": 1}))
                    for _ in range(20):
                        await asyncio.sleep(0.05)
                        if client.calls:
                            break
                    assert client.calls
                    call = client.calls[0]
                    assert call["url"] == "http://influx.test/write?db=atticus&rp=one_month"
                    assert call["auth"] == ("u", "p")
                finally:
                    await w.stop(timeout=0.5)

    async def test_http_failure_retries_then_drops_without_raising(self):
        client = _RecordingClient()
        client.response_factory = lambda: httpx.ConnectError("boom")
        with _patch_settings(_valid_config()):
            with patch(
                "atticus.infra.influx_writer.httpx.AsyncClient",
                lambda *a, **kw: client,
            ):
                w = InfluxWriter(batch_size=1, flush_interval_seconds=0.05)
                await w.start()
                try:
                    w.emit(InfluxPoint.now("m", fields={"x": 1}))
                    for _ in range(20):
                        await asyncio.sleep(0.05)
                        if w.stats["failed"] >= 1:
                            break
                    assert w.stats["failed"] >= 1
                    assert w.stats["dropped"] >= 1
                    # 2 attempts (1 original + 1 retry)
                    assert len(client.calls) >= 2
                    # Producer is still unaffected:
                    w.emit(InfluxPoint.now("m", fields={"x": 2}))
                finally:
                    await w.stop(timeout=0.5)

    async def test_http_5xx_triggers_retry_and_drop(self):
        client = _RecordingClient()
        client.response_factory = lambda: _FakeResponse(500, "server down")
        with _patch_settings(_valid_config()):
            with patch(
                "atticus.infra.influx_writer.httpx.AsyncClient",
                lambda *a, **kw: client,
            ):
                w = InfluxWriter(batch_size=1, flush_interval_seconds=0.05)
                await w.start()
                try:
                    w.emit(InfluxPoint.now("m", fields={"x": 1}))
                    for _ in range(20):
                        await asyncio.sleep(0.05)
                        if w.stats["failed"] >= 1:
                            break
                    assert w.stats["failed"] >= 1
                    assert len(client.calls) >= 2
                finally:
                    await w.stop(timeout=0.5)


@pytest.mark.asyncio
class TestShutdown:
    async def test_stop_is_time_bounded_when_influx_hangs(self):
        class _HangingClient:
            async def post(self, *args, **kwargs):
                await asyncio.sleep(60)
                return _FakeResponse(204)

            async def aclose(self):
                pass

        with _patch_settings(_valid_config()):
            with patch(
                "atticus.infra.influx_writer.httpx.AsyncClient",
                lambda *a, **kw: _HangingClient(),
            ):
                w = InfluxWriter(batch_size=1, flush_interval_seconds=0.05)
                await w.start()
                w.emit(InfluxPoint.now("m", fields={"x": 1}))
                start = time.perf_counter()
                await w.stop(timeout=0.3)
                elapsed = time.perf_counter() - start
                assert elapsed < 2.0, f"stop should be time-bounded, took {elapsed:.2f}s"
