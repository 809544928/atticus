"""Tests for mcp_verify_service (调度 / 抢锁 / fail-open / 写回)."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from atticus.business.parsers import (
    STATUS_DISABLED_BY_DEDUP,
    STATUS_VERIFIED_NO_DUPLICATE,
    STATUS_VERIFY_FAILED,
)
from atticus.infra.builtin_capability import Classification, JudgeResult, ToolInfo
from atticus.infra.mcp_verify_service import (
    McpUnreachableError,
    _run_verify,
    scan_pending_and_reschedule,
    schedule_mcp_verify,
)


# ── schedule_mcp_verify ────────────────────────────────────────────────

class TestSchedule:

    @pytest.mark.asyncio
    async def test_no_args_noop(self):
        await schedule_mcp_verify("", "")  # 不崩即可
        await schedule_mcp_verify("id", "")

    @pytest.mark.asyncio
    async def test_lock_busy_skips_submit(self):
        with patch("atticus.infra.mcp_verify_service.try_acquire",
                   new=AsyncMock(return_value=False)), \
             patch("atticus.infra.mcp_verify_service.get_task_pool") as pool_getter:
            await schedule_mcp_verify("cfg1", "m1")
            pool_getter.assert_not_called()

    @pytest.mark.asyncio
    async def test_lock_acquired_submits_to_pool(self):
        pool = MagicMock()
        pool.submit = AsyncMock()
        with patch("atticus.infra.mcp_verify_service.try_acquire",
                   new=AsyncMock(return_value=True)), \
             patch("atticus.infra.mcp_verify_service.get_task_pool",
                   return_value=pool):
            await schedule_mcp_verify("cfg1", "m1")
            pool.submit.assert_called_once()

    @pytest.mark.asyncio
    async def test_submit_exception_releases_lock(self):
        pool = MagicMock()
        pool.submit = AsyncMock(side_effect=RuntimeError("boom"))
        release = AsyncMock()
        with patch("atticus.infra.mcp_verify_service.try_acquire",
                   new=AsyncMock(return_value=True)), \
             patch("atticus.infra.mcp_verify_service.get_task_pool",
                   return_value=pool), \
             patch("atticus.infra.mcp_verify_service.release", new=release):
            # 函数体内吞了异常并释放锁，不应该 raise 给调用方
            await schedule_mcp_verify("cfg1", "m1")
        release.assert_called()


# ── _run_verify ────────────────────────────────────────────────────────

def _make_store(doc: dict | None, update_ok: bool = True) -> MagicMock:
    store = MagicMock()
    store.get_config_by_id = AsyncMock(return_value=doc)
    store.update_mcp_verification_fields = AsyncMock(return_value=update_ok)
    return store


class TestRunVerify:

    @pytest.mark.asyncio
    async def test_missing_config_is_noop(self):
        store = _make_store(doc=None)
        release = AsyncMock()
        with patch("atticus.infra.mcp_verify_service.AgentConfigStore", return_value=store), \
             patch("atticus.infra.mcp_verify_service.release", new=release):
            await _run_verify("cfg", "mcp", "key")
        store.update_mcp_verification_fields.assert_not_called()
        release.assert_called_once_with("key")

    @pytest.mark.asyncio
    async def test_missing_mcp_entry_is_noop(self):
        store = _make_store(doc={"mcp_servers": [{"name": "other"}]})
        release = AsyncMock()
        with patch("atticus.infra.mcp_verify_service.AgentConfigStore", return_value=store), \
             patch("atticus.infra.mcp_verify_service.release", new=release):
            await _run_verify("cfg", "mcp", "key")
        store.update_mcp_verification_fields.assert_not_called()

    @pytest.mark.asyncio
    async def test_no_tools_marks_verified(self):
        store = _make_store(doc={
            "agent_name": "agent-a",
            "mcp_servers": [{"name": "mcp"}],
        })
        with patch("atticus.infra.mcp_verify_service.AgentConfigStore", return_value=store), \
             patch("atticus.infra.mcp_verify_service._list_mcp_tools",
                   new=AsyncMock(return_value=[])), \
             patch("atticus.infra.mcp_verify_service.release", new=AsyncMock()):
            await _run_verify("cfg", "mcp", "key")

        # 第一次调用是 verifying，第二次是 verified_no_duplicate
        calls = store.update_mcp_verification_fields.await_args_list
        assert len(calls) >= 2
        final_status = calls[-1].args[2]["verification_status"]
        assert final_status == STATUS_VERIFIED_NO_DUPLICATE

    @pytest.mark.asyncio
    async def test_duplicate_marks_disabled(self):
        store = _make_store(doc={
            "agent_name": "agent-a",
            "mcp_servers": [{"name": "mcp"}],
        })
        tools = [ToolInfo(name="t1", description="log")]
        classifications = [Classification(name="t1", capability="log", reason="r")]

        with patch("atticus.infra.mcp_verify_service.AgentConfigStore", return_value=store), \
             patch("atticus.infra.mcp_verify_service._list_mcp_tools",
                   new=AsyncMock(return_value=tools)), \
             patch("atticus.infra.mcp_verify_service.classify_mcp_tools",
                   new=AsyncMock(return_value=classifications)), \
             patch("atticus.infra.mcp_verify_service.judge_mcp_duplicate",
                   new=AsyncMock(return_value=JudgeResult(duplicate=True, reason="covered"))), \
             patch("atticus.infra.mcp_verify_service.release", new=AsyncMock()):
            await _run_verify("cfg", "mcp", "key")

        final_fields = store.update_mcp_verification_fields.await_args_list[-1].args[2]
        assert final_fields["verification_status"] == STATUS_DISABLED_BY_DEDUP
        assert final_fields["disabled_reason"] == "covered"
        assert "fingerprint" not in final_fields

    @pytest.mark.asyncio
    async def test_not_duplicate_marks_verified(self):
        store = _make_store(doc={
            "agent_name": "agent-a",
            "mcp_servers": [{"name": "mcp"}],
        })
        tools = [ToolInfo(name="t1", description="x")]
        with patch("atticus.infra.mcp_verify_service.AgentConfigStore", return_value=store), \
             patch("atticus.infra.mcp_verify_service._list_mcp_tools",
                   new=AsyncMock(return_value=tools)), \
             patch("atticus.infra.mcp_verify_service.classify_mcp_tools",
                   new=AsyncMock(return_value=[])), \
             patch("atticus.infra.mcp_verify_service.judge_mcp_duplicate",
                   new=AsyncMock(return_value=JudgeResult(duplicate=False, reason="unique"))), \
             patch("atticus.infra.mcp_verify_service.release", new=AsyncMock()):
            await _run_verify("cfg", "mcp", "key")

        final_fields = store.update_mcp_verification_fields.await_args_list[-1].args[2]
        assert final_fields["verification_status"] == STATUS_VERIFIED_NO_DUPLICATE
        assert final_fields["disabled_reason"] is None

    @pytest.mark.asyncio
    async def test_mcp_unreachable_marks_verify_failed(self):
        """MCP 不可达（list_tools 抛 McpUnreachableError）→ 标记 verify_failed，
        用户可手动重试，startup scan 不会自动拾起."""
        store = _make_store(doc={
            "agent_name": "agent-a",
            "mcp_servers": [{"name": "mcp"}],
        })
        with patch("atticus.infra.mcp_verify_service.AgentConfigStore", return_value=store), \
             patch("atticus.infra.mcp_verify_service._list_mcp_tools",
                   new=AsyncMock(side_effect=McpUnreachableError("timeout 15s"))), \
             patch("atticus.infra.mcp_verify_service.release", new=AsyncMock()):
            await _run_verify("cfg", "mcp", "key")

        final_fields = store.update_mcp_verification_fields.await_args_list[-1].args[2]
        assert final_fields["verification_status"] == STATUS_VERIFY_FAILED
        assert "timeout" in (final_fields.get("verify_error") or "")

    @pytest.mark.asyncio
    async def test_llm_failure_keeps_intermediate_state(self):
        """我方 LLM 异常 → **不写** verify_failed，状态保留为 verifying，
        由下次 Pod startup scan 自动重投."""
        store = _make_store(doc={
            "agent_name": "agent-a",
            "mcp_servers": [{"name": "mcp"}],
        })
        with patch("atticus.infra.mcp_verify_service.AgentConfigStore", return_value=store), \
             patch("atticus.infra.mcp_verify_service._list_mcp_tools",
                   new=AsyncMock(return_value=[ToolInfo(name="t")])), \
             patch("atticus.infra.mcp_verify_service.classify_mcp_tools",
                   new=AsyncMock(side_effect=RuntimeError("llm down"))), \
             patch("atticus.infra.mcp_verify_service.release", new=AsyncMock()):
            await _run_verify("cfg", "mcp", "key")

        # 只应发生一次写入：置 verifying；之后的 LLM 失败不再覆盖状态。
        written_statuses = [
            c.args[2].get("verification_status")
            for c in store.update_mcp_verification_fields.await_args_list
        ]
        assert written_statuses == ["verifying"]
        assert STATUS_VERIFY_FAILED not in written_statuses

    @pytest.mark.asyncio
    async def test_db_error_keeps_intermediate_state(self):
        """我方 DB 异常（get_config_by_id 抛异常）→ 不写任何状态，保留 pending."""
        store = MagicMock()
        store.get_config_by_id = AsyncMock(side_effect=RuntimeError("mongo down"))
        store.update_mcp_verification_fields = AsyncMock(return_value=True)
        with patch("atticus.infra.mcp_verify_service.AgentConfigStore", return_value=store), \
             patch("atticus.infra.mcp_verify_service.release", new=AsyncMock()):
            await _run_verify("cfg", "mcp", "key")

        store.update_mcp_verification_fields.assert_not_called()

    @pytest.mark.asyncio
    async def test_release_called_even_on_exception(self):
        store = _make_store(doc={
            "agent_name": "a",
            "mcp_servers": [{"name": "mcp"}],
        })
        release = AsyncMock()
        with patch("atticus.infra.mcp_verify_service.AgentConfigStore", return_value=store), \
             patch("atticus.infra.mcp_verify_service._list_mcp_tools",
                   new=AsyncMock(side_effect=McpUnreachableError("x"))), \
             patch("atticus.infra.mcp_verify_service.release", new=release):
            await _run_verify("cfg", "mcp", "lk")
        release.assert_called_once_with("lk")

    @pytest.mark.asyncio
    async def test_release_called_on_internal_exception(self):
        """我方异常路径也必须释放锁，否则下次 schedule 会被跳过."""
        store = MagicMock()
        store.get_config_by_id = AsyncMock(side_effect=RuntimeError("boom"))
        release = AsyncMock()
        with patch("atticus.infra.mcp_verify_service.AgentConfigStore", return_value=store), \
             patch("atticus.infra.mcp_verify_service.release", new=release):
            await _run_verify("cfg", "mcp", "lk")
        release.assert_called_once_with("lk")


# ── scan_pending_and_reschedule ────────────────────────────────────────

class TestScan:

    @pytest.mark.asyncio
    async def test_empty_is_noop(self):
        store = MagicMock()
        store.list_configs_with_pending_mcp = AsyncMock(return_value=[])
        schedule = AsyncMock()
        with patch("atticus.infra.mcp_verify_service.AgentConfigStore", return_value=store), \
             patch("atticus.infra.mcp_verify_service.schedule_mcp_verify", new=schedule):
            await scan_pending_and_reschedule()
        schedule.assert_not_called()

    @pytest.mark.asyncio
    async def test_schedules_pending_verifying_and_legacy_null(self):
        """扫描覆盖三类：pending / verifying / 历史 null 状态；终态不再扫。"""
        docs = [{
            "_id": "cfg1",
            "mcp_servers": [
                {"name": "a", "verification_status": "pending"},
                {"name": "b", "verification_status": "verifying"},
                {"name": "c", "verification_status": "verified_no_duplicate"},
                {"name": "d"},  # 历史数据：status 字段缺失，应被调度
                {"name": "e", "verification_status": None},  # 显式 null，应被调度
                {"name": "f", "verification_status": "disabled_by_dedup"},  # 终态，跳过
                {"name": "g", "verification_status": "verify_failed"},  # 失败态，跳过
                {"mcpServers": {"inner": {"type": "sse"}}},  # 嵌套 dict，跳过
                {"verification_status": "pending"},  # 无 name，跳过
            ],
        }]
        store = MagicMock()
        store.list_configs_with_pending_mcp = AsyncMock(return_value=docs)
        schedule = AsyncMock()
        with patch("atticus.infra.mcp_verify_service.AgentConfigStore", return_value=store), \
             patch("atticus.infra.mcp_verify_service.schedule_mcp_verify", new=schedule):
            await scan_pending_and_reschedule()

        names = [call.args[1] for call in schedule.await_args_list]
        assert sorted(names) == ["a", "b", "d", "e"]
