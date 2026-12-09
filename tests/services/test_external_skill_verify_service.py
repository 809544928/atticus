"""Tests for external_skill_verify_service ─ 异步调度与写回逻辑。

通过 mock 掉 ``validate_skill_for_agent`` / OSS / AgentConfigStore，跑 ``_run_verify``
检查不同分支会写哪些字段。
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from atticus.services.external_skill_llm_validator import SkillValidationResult
from atticus.services.external_skill_verify_service import _run_verify


_AGENT_ID = "507f1f77bcf86cd799439011"
_ITEM_ID = "ps-abc"
_SHA = "deadbeefcafebabe1234567890abcdef12345678"


def _agent_doc(
    *, status: str = "verifying", extra_skill_fields: dict | None = None
) -> dict:
    skill = {
        "item_id": _ITEM_ID,
        "commit_sha": _SHA,
        "name": "demo",
        "mcp_tools": ["server_a.get_x"],
        "verification_status": status,
    }
    if extra_skill_fields:
        skill.update(extra_skill_fields)
    return {
        "_id": _AGENT_ID,
        "agent_name": "demo-agent",
        "mcp_servers": [{"name": "server_a"}],
        "external_skills": [skill],
    }


def _patch_store(doc: dict | None, update_calls: list[dict]):
    """Patch AgentConfigStore so get_config_by_id returns ``doc`` and update writes go to ``update_calls``."""
    mock_store_cls = MagicMock()
    mock_store = MagicMock()
    mock_store.get_config_by_id = AsyncMock(return_value=doc)

    async def _capture_update(config_id, item_id, commit_sha, fields):
        update_calls.append(
            {
                "config_id": config_id,
                "item_id": item_id,
                "commit_sha": commit_sha,
                "fields": fields,
            }
        )
        return True

    mock_store.update_external_skill_verification_fields = AsyncMock(
        side_effect=_capture_update
    )
    mock_store_cls.return_value = mock_store
    return patch(
        "atticus.services.external_skill_verify_service.AgentConfigStore",
        mock_store_cls,
    )


def _patch_oss(return_value):
    return patch(
        "atticus.services.external_skill_verify_service.read_external_skill",
        return_value=return_value,
    )


def _patch_release():
    return patch(
        "atticus.services.external_skill_verify_service.release",
        new=AsyncMock(),
    )


# ---------------------------------------------------------------------------
# _run_verify branches
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_verified_when_content_pass_and_no_missing():
    """content=pass & mcp_missing=[] → status=verified."""
    update_calls: list[dict] = []
    result = SkillValidationResult(
        content_verdict="pass",
        content_reason="",
        content_issues=[],
        mcp_resolved=[{"tool": "server_a.get_x", "server": "server_a"}],
        mcp_missing=[],
    )
    with _patch_store(_agent_doc(), update_calls), _patch_oss("md"), _patch_release(), patch(
        "atticus.services.external_skill_verify_service.validate_skill_for_agent",
        new=AsyncMock(return_value=result),
    ):
        await _run_verify(_AGENT_ID, _ITEM_ID, _SHA, "lock-key")

    assert len(update_calls) == 1
    fields = update_calls[0]["fields"]
    assert fields["verification_status"] == "verified"
    assert fields["mcp_missing"] == []
    assert fields["mcp_resolved"] == [{"tool": "server_a.get_x", "server": "server_a"}]


@pytest.mark.asyncio
async def test_rejected_when_content_pass_but_missing_mcp():
    """content=pass 但 mcp_missing 非空 → 走 rejected，reason 提示缺失依赖。"""
    update_calls: list[dict] = []
    result = SkillValidationResult(
        content_verdict="pass",
        content_reason="",
        content_issues=[],
        mcp_resolved=[],
        mcp_missing=["missing_mcp"],
    )
    with _patch_store(_agent_doc(), update_calls), _patch_oss("md"), _patch_release(), patch(
        "atticus.services.external_skill_verify_service.validate_skill_for_agent",
        new=AsyncMock(return_value=result),
    ):
        await _run_verify(_AGENT_ID, _ITEM_ID, _SHA, "lock-key")

    assert len(update_calls) == 1
    fields = update_calls[0]["fields"]
    assert fields["verification_status"] == "rejected"
    assert fields["mcp_missing"] == ["missing_mcp"]
    assert "missing_mcp" in fields["verification_reason"]


@pytest.mark.asyncio
async def test_rejected_when_content_reject():
    """content=reject → status=rejected，reason 来自 content_reason。"""
    update_calls: list[dict] = []
    result = SkillValidationResult(
        content_verdict="reject",
        content_reason="含 kubectl 命令",
        content_issues=[{"type": "unsafe_command", "evidence": "kubectl"}],
        mcp_resolved=[],
        mcp_missing=[],
    )
    with _patch_store(_agent_doc(), update_calls), _patch_oss("md"), _patch_release(), patch(
        "atticus.services.external_skill_verify_service.validate_skill_for_agent",
        new=AsyncMock(return_value=result),
    ):
        await _run_verify(_AGENT_ID, _ITEM_ID, _SHA, "lock-key")

    assert len(update_calls) == 1
    fields = update_calls[0]["fields"]
    assert fields["verification_status"] == "rejected"
    assert "kubectl" in fields["verification_reason"]


@pytest.mark.asyncio
async def test_llm_exception_keeps_verifying():
    """LLM 抛异常 + attempts 未达阈值 → 不写终态，仅累加 verify_attempts 让 startup scan 重投。"""
    update_calls: list[dict] = []
    with _patch_store(_agent_doc(), update_calls), _patch_oss("md"), _patch_release(), patch(
        "atticus.services.external_skill_verify_service.validate_skill_for_agent",
        new=AsyncMock(side_effect=RuntimeError("LLM unavailable")),
    ):
        await _run_verify(_AGENT_ID, _ITEM_ID, _SHA, "lock-key")

    # 仅一次 verify_attempts 自增，无 verification_status 写入
    assert len(update_calls) == 1
    fields = update_calls[0]["fields"]
    assert fields == {"verify_attempts": 1}


@pytest.mark.asyncio
async def test_llm_exception_at_max_attempts_writes_rejected():
    """LLM 连续抛异常达上限 → 写 rejected 避免 verifying 死循环。"""
    update_calls: list[dict] = []
    doc = _agent_doc()
    # 模拟此前已累计 2 次失败：本次失败将达到上限 3 → rejected
    doc["external_skills"][0]["verify_attempts"] = 2
    with _patch_store(doc, update_calls), _patch_oss("md"), _patch_release(), patch(
        "atticus.services.external_skill_verify_service.validate_skill_for_agent",
        new=AsyncMock(side_effect=RuntimeError("LLM still down")),
    ):
        await _run_verify(_AGENT_ID, _ITEM_ID, _SHA, "lock-key")

    assert len(update_calls) == 1
    fields = update_calls[0]["fields"]
    assert fields["verification_status"] == "rejected"
    assert "内部错误" in fields["verification_reason"]
    assert fields["verify_attempts"] == 0  # 写终态时清零


@pytest.mark.asyncio
async def test_oss_miss_writes_rejected_with_reason():
    """OSS miss → 写 rejected reason 含 'OSS' 字样。"""
    update_calls: list[dict] = []
    with _patch_store(_agent_doc(), update_calls), _patch_oss(None), _patch_release():
        await _run_verify(_AGENT_ID, _ITEM_ID, _SHA, "lock-key")

    assert len(update_calls) == 1
    fields = update_calls[0]["fields"]
    assert fields["verification_status"] == "rejected"
    assert "OSS" in fields["verification_reason"]


@pytest.mark.asyncio
async def test_agent_config_deleted_after_schedule_silent_exit():
    """agent_config 在调度返回后被删除 → 静默退出不写。"""
    update_calls: list[dict] = []
    with _patch_store(None, update_calls), _patch_release():
        await _run_verify(_AGENT_ID, _ITEM_ID, _SHA, "lock-key")
    assert update_calls == []


@pytest.mark.asyncio
async def test_skill_entry_removed_after_schedule_silent_exit():
    """skill 在调度返回后被用户从 external_skills 中移除 → 静默退出不写。"""
    update_calls: list[dict] = []
    doc = _agent_doc()
    doc["external_skills"] = []  # 模拟用户已删除
    with _patch_store(doc, update_calls), _patch_release():
        await _run_verify(_AGENT_ID, _ITEM_ID, _SHA, "lock-key")
    assert update_calls == []
