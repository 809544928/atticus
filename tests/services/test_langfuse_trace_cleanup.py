"""Tests for services/langfuse_trace_cleanup.cleanup_old_traces.

We mock ``get_langfuse_client`` so no HTTP is actually made; verify pagination
strategy (always page 1, oldest-first), max_delete_per_run early stop, empty
page break, short page break, and HTTP error handling that records into
``CleanupResult.errors`` without raising.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from atticus.services import langfuse_trace_cleanup
from atticus.services.langfuse_trace_cleanup import cleanup_old_traces


def _make_client(list_side_effects, delete_side_effects=None):
    client = MagicMock()
    client.list_traces = AsyncMock(side_effect=list_side_effects)
    if delete_side_effects is None:
        client.delete_traces = AsyncMock(return_value={"message": "ok"})
    else:
        client.delete_traces = AsyncMock(side_effect=delete_side_effects)
    return client


def _page(ids, *, base_ts: str = "2020-01-01T00:00:00.000Z"):
    """Build a fake page. IDs get increasing timestamps so the service can
    advance its cursor by ``max(timestamp)``."""
    # Lexicographically increasing ISO strings: 2020-01-01T00:00:0i.000Z
    items = []
    for idx, tid in enumerate(ids):
        # Use minute offsets so timestamps are distinct & monotonic.
        ts = f"2020-01-01T00:{idx:02d}:00.000Z"
        items.append({"id": tid, "timestamp": ts})
    # Override with later base for second page if caller passes a base.
    if base_ts != "2020-01-01T00:00:00.000Z":
        for idx, item in enumerate(items):
            item["timestamp"] = base_ts.replace("00:00:00", f"00:{idx:02d}:00")
    return {"data": items, "meta": {"totalPages": 1}}


@pytest.mark.asyncio
async def test_no_client_returns_empty_result():
    with patch.object(langfuse_trace_cleanup, "get_langfuse_client", return_value=None):
        result = await cleanup_old_traces(
            retention_days=60, batch_size=50, max_delete_per_run=100, interval_seconds=0
        )
    assert result.scanned == 0
    assert result.deleted_count == 0
    assert result.deleted_batches == 0
    assert result.errors == []


@pytest.mark.asyncio
async def test_happy_path_deletes_oldest_in_batches():
    client = _make_client([
        _page(["t1", "t2", "t3"]),
        _page(["t4", "t5", "t6"]),
        _page([]),
    ])
    with patch.object(langfuse_trace_cleanup, "get_langfuse_client", return_value=client):
        result = await cleanup_old_traces(
            retention_days=60,
            batch_size=3,
            max_delete_per_run=100,
            interval_seconds=0,
        )

    assert result.scanned == 6
    assert result.deleted_count == 6
    assert result.deleted_batches == 2
    assert result.errors == []
    # Verify oldest-first ordering parameter
    for call in client.list_traces.await_args_list:
        kwargs = call.kwargs
        assert kwargs["order_by"] == "timestamp.asc"
        assert kwargs["page"] == 1
    assert [c.args[0] for c in client.delete_traces.await_args_list] == [
        ["t1", "t2", "t3"],
        ["t4", "t5", "t6"],
    ]


@pytest.mark.asyncio
async def test_max_delete_per_run_stops_early():
    client = _make_client([
        _page(["a", "b", "c"]),
        _page(["d", "e", "f"]),
    ])
    with patch.object(langfuse_trace_cleanup, "get_langfuse_client", return_value=client):
        result = await cleanup_old_traces(
            retention_days=60,
            batch_size=3,
            max_delete_per_run=5,
            interval_seconds=0,
        )

    # First batch deletes 3, second batch is asked with limit=2 (remaining=2)
    assert result.deleted_count == 5
    assert result.deleted_batches == 2
    # The second list_traces call must use limit=2 because that's what's left.
    second_call_limit = client.list_traces.await_args_list[1].kwargs["limit"]
    assert second_call_limit == 2


@pytest.mark.asyncio
async def test_short_page_breaks_loop():
    # Second page returns fewer items than requested -> treat as tail and stop.
    client = _make_client([
        _page(["a", "b", "c"]),
        _page(["d"]),
    ])
    with patch.object(langfuse_trace_cleanup, "get_langfuse_client", return_value=client):
        result = await cleanup_old_traces(
            retention_days=60,
            batch_size=3,
            max_delete_per_run=100,
            interval_seconds=0,
        )

    assert result.deleted_count == 4
    assert result.deleted_batches == 2
    # No third call: short page breaks
    assert len(client.list_traces.await_args_list) == 2


@pytest.mark.asyncio
async def test_empty_first_page_returns_zero():
    client = _make_client([_page([])])
    with patch.object(langfuse_trace_cleanup, "get_langfuse_client", return_value=client):
        result = await cleanup_old_traces(
            retention_days=60, batch_size=50, max_delete_per_run=100, interval_seconds=0
        )
    assert result.scanned == 0
    assert result.deleted_count == 0
    client.delete_traces.assert_not_awaited()


@pytest.mark.asyncio
async def test_list_traces_http_error_recorded_not_raised():
    client = _make_client([httpx.HTTPError("boom")])
    with patch.object(langfuse_trace_cleanup, "get_langfuse_client", return_value=client):
        result = await cleanup_old_traces(
            retention_days=60, batch_size=50, max_delete_per_run=100, interval_seconds=0
        )
    assert result.deleted_count == 0
    assert len(result.errors) == 1
    assert "list_traces failed" in result.errors[0]


@pytest.mark.asyncio
async def test_delete_traces_http_error_breaks_after_first_batch():
    client = _make_client(
        list_side_effects=[_page(["a", "b"]), _page(["c", "d"])],
        delete_side_effects=[{"message": "ok"}, httpx.HTTPError("rate limit")],
    )
    with patch.object(langfuse_trace_cleanup, "get_langfuse_client", return_value=client):
        result = await cleanup_old_traces(
            retention_days=60,
            batch_size=2,
            max_delete_per_run=100,
            interval_seconds=0,
        )

    assert result.deleted_count == 2
    assert result.deleted_batches == 1
    assert len(result.errors) == 1
    assert "delete_traces" in result.errors[0]


@pytest.mark.asyncio
async def test_cutoff_uses_retention_days():
    """Confirm cutoff = now - retention_days within a tight tolerance."""
    from datetime import datetime, timedelta, timezone

    client = _make_client([_page([])])
    before = datetime.now(timezone.utc)
    with patch.object(langfuse_trace_cleanup, "get_langfuse_client", return_value=client):
        result = await cleanup_old_traces(
            retention_days=45, batch_size=10, max_delete_per_run=10, interval_seconds=0
        )
    after = datetime.now(timezone.utc)

    expected_low = before - timedelta(days=45)
    expected_high = after - timedelta(days=45)
    assert expected_low <= result.cutoff <= expected_high
