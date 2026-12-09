"""Tests for mcp_verify_lock (_local_held 跟踪 / shutdown 释放)."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from atticus.infra import mcp_verify_lock
from atticus.infra.mcp_verify_lock import (
    lock_key,
    release,
    release_all_local,
    try_acquire,
)


@pytest.fixture(autouse=True)
def _reset_local_held():
    mcp_verify_lock._local_held.clear()
    yield
    mcp_verify_lock._local_held.clear()


def test_lock_key_format():
    assert lock_key("cfg1", "mcpA") == "atticus:mcp_verify_lock:cfg1:mcpA"


@pytest.mark.asyncio
async def test_try_acquire_adds_to_local_held_when_success():
    fake_redis = AsyncMock()
    fake_redis.set = AsyncMock(return_value=True)
    with patch("atticus.infra.mcp_verify_lock.get_redis_client", return_value=fake_redis):
        ok = await try_acquire("k1", "pod-1")
    assert ok is True
    assert "k1" in mcp_verify_lock._local_held


@pytest.mark.asyncio
async def test_try_acquire_skips_local_held_when_fail():
    fake_redis = AsyncMock()
    fake_redis.set = AsyncMock(return_value=None)  # NX 失败
    with patch("atticus.infra.mcp_verify_lock.get_redis_client", return_value=fake_redis):
        ok = await try_acquire("k2", "pod-1")
    assert ok is False
    assert "k2" not in mcp_verify_lock._local_held


@pytest.mark.asyncio
async def test_try_acquire_redis_none_does_not_track():
    """Redis 不可用时降级放行，但不把 key 加入本地集合（没有真锁可释放）."""
    with patch("atticus.infra.mcp_verify_lock.get_redis_client", return_value=None):
        ok = await try_acquire("k3", "pod-1")
    assert ok is True
    assert "k3" not in mcp_verify_lock._local_held


@pytest.mark.asyncio
async def test_release_removes_from_local_held():
    fake_redis = AsyncMock()
    fake_redis.set = AsyncMock(return_value=True)
    fake_redis.delete = AsyncMock()
    with patch("atticus.infra.mcp_verify_lock.get_redis_client", return_value=fake_redis):
        await try_acquire("k4", "pod-1")
        assert "k4" in mcp_verify_lock._local_held
        await release("k4")
    assert "k4" not in mcp_verify_lock._local_held
    fake_redis.delete.assert_awaited()


@pytest.mark.asyncio
async def test_release_all_local_batch_deletes_and_clears():
    fake_redis = AsyncMock()
    fake_redis.set = AsyncMock(return_value=True)
    fake_redis.delete = AsyncMock()
    with patch("atticus.infra.mcp_verify_lock.get_redis_client", return_value=fake_redis):
        await try_acquire("k5", "pod-1")
        await try_acquire("k6", "pod-1")
        assert mcp_verify_lock._local_held == {"k5", "k6"}
        await release_all_local()
    assert mcp_verify_lock._local_held == set()
    # 批量 delete 应该至少被调了一次
    assert fake_redis.delete.await_count >= 1
    args = fake_redis.delete.await_args_list[-1].args
    assert set(args) == {"k5", "k6"}


@pytest.mark.asyncio
async def test_release_all_local_noop_when_empty():
    fake_redis = AsyncMock()
    with patch("atticus.infra.mcp_verify_lock.get_redis_client", return_value=fake_redis):
        await release_all_local()
    fake_redis.delete.assert_not_called()


@pytest.mark.asyncio
async def test_release_all_local_tolerates_redis_failure():
    fake_redis = AsyncMock()
    fake_redis.set = AsyncMock(return_value=True)
    fake_redis.delete = AsyncMock(side_effect=RuntimeError("redis down"))
    with patch("atticus.infra.mcp_verify_lock.get_redis_client", return_value=fake_redis):
        await try_acquire("k7", "pod-1")
        # 不抛异常
        await release_all_local()
    # 即便 delete 报错也要清掉本地集合，避免下次 shutdown 重复释放
    assert mcp_verify_lock._local_held == set()
