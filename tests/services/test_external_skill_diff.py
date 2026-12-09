"""Tests for external_skill_diff.sync_external_skills_diff ─ ref_count + GC 路径。"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from atticus.services.external_skill_diff import sync_external_skills_diff


def _ref(item: str, sha: str) -> dict:
    return {"item_id": item, "commit_sha": sha, "name": "n", "description": "d"}


@pytest.fixture
def mock_store():
    """模拟 ExternalSkillStore 单例。"""
    store = MagicMock()
    store.incr_ref_count = AsyncMock(return_value=True)
    store.decr_ref_count = AsyncMock(return_value=0)
    store.delete_version = AsyncMock(return_value=True)
    with patch(
        "atticus.services.external_skill_diff.get_external_skill_store",
        return_value=store,
    ):
        yield store


@pytest.fixture
def mock_oss_delete():
    """模拟 OSS delete helper。"""
    with patch(
        "atticus.services.external_skill_diff.delete_external_skill",
        return_value=True,
    ) as m:
        yield m


@pytest.mark.asyncio
async def test_create_scenario_only_increments(mock_store, mock_oss_delete):
    """create 场景：existing=None，只对 new 项 ++。"""
    await sync_external_skills_diff(
        new_external_skills=[_ref("a", "1"), _ref("b", "2")],
        existing_external_skills=None,
    )
    assert mock_store.incr_ref_count.await_count == 2
    mock_store.incr_ref_count.assert_any_await("a", "1")
    mock_store.incr_ref_count.assert_any_await("b", "2")
    mock_store.decr_ref_count.assert_not_awaited()
    mock_oss_delete.assert_not_called()


@pytest.mark.asyncio
async def test_no_diff_does_nothing(mock_store, mock_oss_delete):
    """new == existing：不动 ref_count。"""
    await sync_external_skills_diff(
        new_external_skills=[_ref("a", "1")],
        existing_external_skills=[_ref("a", "1")],
    )
    mock_store.incr_ref_count.assert_not_awaited()
    mock_store.decr_ref_count.assert_not_awaited()


@pytest.mark.asyncio
async def test_replace_increments_new_decrements_old(mock_store, mock_oss_delete):
    """new 与 existing 差集分别 ++ 和 --，触发 GC（ref_count==0）。"""
    mock_store.decr_ref_count.return_value = 0  # 模拟 GC 触发
    await sync_external_skills_diff(
        new_external_skills=[_ref("b", "2")],
        existing_external_skills=[_ref("a", "1")],
    )
    mock_store.incr_ref_count.assert_awaited_once_with("b", "2")
    mock_store.decr_ref_count.assert_awaited_once_with("a", "1")
    # ref_count 归 0 ─ 删 OSS + 删版本表
    mock_oss_delete.assert_called_once_with("a", "1")
    mock_store.delete_version.assert_awaited_once_with("a", "1")


@pytest.mark.asyncio
async def test_decrement_not_zero_does_not_gc(mock_store, mock_oss_delete):
    """ref_count 减完仍 >0：不删 OSS 不删条目（共享场景）。"""
    mock_store.decr_ref_count.return_value = 1
    await sync_external_skills_diff(
        new_external_skills=[],
        existing_external_skills=[_ref("a", "1")],
    )
    mock_store.decr_ref_count.assert_awaited_once_with("a", "1")
    mock_oss_delete.assert_not_called()
    mock_store.delete_version.assert_not_awaited()


@pytest.mark.asyncio
async def test_malformed_entries_silently_skipped(mock_store, mock_oss_delete):
    """缺主键的脏数据静默跳过，不影响合法项。"""
    await sync_external_skills_diff(
        new_external_skills=[
            _ref("a", "1"),
            {"item_id": "no_sha"},
            {"commit_sha": "no_item"},
            "not a dict",  # type: ignore[list-item]
        ],
        existing_external_skills=None,
    )
    mock_store.incr_ref_count.assert_awaited_once_with("a", "1")


@pytest.mark.asyncio
async def test_increment_failure_does_not_abort(mock_store, mock_oss_delete):
    """incr_ref_count 抛异常时不阻塞后续项处理。"""
    mock_store.incr_ref_count.side_effect = [True, RuntimeError("boom")]
    await sync_external_skills_diff(
        new_external_skills=[_ref("a", "1"), _ref("b", "2")],
        existing_external_skills=None,
    )
    assert mock_store.incr_ref_count.await_count == 2
