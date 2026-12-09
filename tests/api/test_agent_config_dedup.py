"""Tests for MCP dedup integration in agent_config routes (_apply_verification_metadata)."""

from __future__ import annotations

from datetime import datetime, timezone

from atticus.api.agent.agent_config_routes import (
    _apply_verification_metadata,
    _sanitize_mcp_for_response,
)
from atticus.business.parsers import (
    STATUS_DISABLED_BY_DEDUP,
    STATUS_PENDING,
    STATUS_VERIFIED_NO_DUPLICATE,
    STATUS_VERIFY_FAILED,
)


def test_new_mcp_marked_pending():
    new_list = [{"name": "a", "type": "sse", "url": "https://x/a"}]
    out, pending = _apply_verification_metadata(new_list, existing_list=None)

    assert len(out) == 1
    assert out[0]["verification_status"] == STATUS_PENDING
    assert "fingerprint" not in out[0]
    assert pending == ["a"]


def test_resave_unchanged_mcp_inherits_terminal_state():
    """关键字段无变化 + 历史是终态（verified_no_duplicate） → 继承，不重跑。"""
    ts = datetime(2026, 4, 21, tzinfo=timezone.utc)
    existing = [{
        "name": "a",
        "type": "sse",
        "url": "https://x/a",
        "verification_status": STATUS_VERIFIED_NO_DUPLICATE,
        "verified_at": ts,
        "llm_verdict": "unique",
        "disabled_reason": None,
        "tool_classifications": [{"name": "t", "capability": None, "reason": ""}],
    }]
    out, pending = _apply_verification_metadata(
        [{"name": "a", "type": "sse", "url": "https://x/a"}],
        existing_list=existing,
    )
    assert pending == []
    assert out[0]["verification_status"] == STATUS_VERIFIED_NO_DUPLICATE
    assert out[0]["llm_verdict"] == "unique"
    assert out[0]["verified_at"] == ts
    assert out[0]["tool_classifications"] == [{"name": "t", "capability": None, "reason": ""}]


def test_resave_unchanged_disabled_mcp_inherits():
    """已判定 disabled_by_dedup 的 MCP，关键字段不变再保存 → 继承，不重跑。"""
    existing = [{
        "name": "a",
        "type": "sse",
        "url": "https://x/a",
        "verification_status": STATUS_DISABLED_BY_DEDUP,
        "disabled_reason": "与内置 gitlab 能力重复",
        "llm_verdict": "duplicate",
    }]
    out, pending = _apply_verification_metadata(
        [{"name": "a", "type": "sse", "url": "https://x/a"}],
        existing_list=existing,
    )
    assert pending == []
    assert out[0]["verification_status"] == STATUS_DISABLED_BY_DEDUP
    assert out[0]["disabled_reason"] == "与内置 gitlab 能力重复"


def test_changed_mcp_reschedules():
    """关键字段变化 → 清空历史结果 + pending。"""
    existing = [{
        "name": "a",
        "type": "sse",
        "url": "https://x/a",
        "verification_status": STATUS_VERIFIED_NO_DUPLICATE,
        "llm_verdict": "unique",
    }]
    out, pending = _apply_verification_metadata(
        [{"name": "a", "type": "sse", "url": "https://x/CHANGED"}],
        existing_list=existing,
    )
    assert pending == ["a"]
    assert out[0]["verification_status"] == STATUS_PENDING
    assert out[0]["llm_verdict"] is None


def test_deleted_and_readded_mcp_reschedules():
    """删除后重新加回 → existing 里已无该 name → pending。"""
    existing = [{
        "name": "other",
        "type": "sse",
        "url": "https://x/other",
        "verification_status": STATUS_VERIFIED_NO_DUPLICATE,
    }]
    out, pending = _apply_verification_metadata(
        [{"name": "a", "type": "sse", "url": "https://x/a"}],
        existing_list=existing,
    )
    assert pending == ["a"]
    assert out[0]["verification_status"] == STATUS_PENDING


def test_verify_failed_does_not_inherit():
    """历史是失败态 → 不继承，重跑一次（给用户手动重试的机会）。"""
    existing = [{
        "name": "a",
        "type": "sse",
        "url": "https://x/a",
        "verification_status": STATUS_VERIFY_FAILED,
        "verify_error": "timeout",
    }]
    out, pending = _apply_verification_metadata(
        [{"name": "a", "type": "sse", "url": "https://x/a"}],
        existing_list=existing,
    )
    assert pending == ["a"]
    assert out[0]["verification_status"] == STATUS_PENDING
    assert out[0]["verify_error"] is None


def test_pending_state_does_not_inherit():
    """历史是中间态（pending/verifying） → 不继承，重跑。"""
    existing = [{
        "name": "a",
        "type": "sse",
        "url": "https://x/a",
        "verification_status": STATUS_PENDING,
    }]
    out, pending = _apply_verification_metadata(
        [{"name": "a", "type": "sse", "url": "https://x/a"}],
        existing_list=existing,
    )
    assert pending == ["a"]
    assert out[0]["verification_status"] == STATUS_PENDING


def test_nested_mcpservers_dict_is_passthrough():
    """嵌套 mcpServers dict 格式保持原样，不设置校验字段."""
    item = {"mcpServers": {"inner": {"type": "sse", "url": "https://x/y"}}}
    out, pending = _apply_verification_metadata([item], existing_list=None)
    assert pending == []
    assert out == [item]


def test_item_without_name_passthrough():
    item = {"type": "sse", "url": "https://x/a"}  # 没有 name
    out, pending = _apply_verification_metadata([item], existing_list=None)
    assert pending == []
    assert out == [item]


def test_sanitize_strips_verification_fields():
    """返回前端的 mcp_servers 应剥离所有内部校验字段，保留纯净的用户输入。"""
    ts = datetime(2026, 4, 21, tzinfo=timezone.utc)
    raw = [
        {
            "name": "dup",
            "type": "sse",
            "url": "https://x/dup",
            "verification_status": STATUS_DISABLED_BY_DEDUP,
            "verified_at": ts,
            "disabled_reason": "与内置 feishu 能力重复",
            "tool_classifications": [{"name": "t1", "capability": "feishu"}],
            "llm_verdict": "duplicate",
            "verify_error": None,
        },
        {
            "name": "ok",
            "type": "sse",
            "url": "https://x/ok",
            "verification_status": STATUS_VERIFIED_NO_DUPLICATE,
        },
    ]
    clean, disabled = _sanitize_mcp_for_response(raw)

    # 原始输入字段保留
    assert clean[0] == {"name": "dup", "type": "sse", "url": "https://x/dup"}
    assert clean[1] == {"name": "ok", "type": "sse", "url": "https://x/ok"}

    # disabled_mcps 仅含 disabled_by_dedup 条目
    assert len(disabled) == 1
    assert disabled[0].mcp_name == "dup"
    assert disabled[0].disabled_reason == "与内置 feishu 能力重复"
    assert disabled[0].verified_at == ts


def test_sanitize_passthrough_non_dict_items():
    """非 dict 或嵌套条目不加 disabled 信息，但也不会爆炸。"""
    item_str = "raw-string"
    item_nested = {"mcpServers": {"inner": {"type": "sse", "url": "https://x/y"}}}
    clean, disabled = _sanitize_mcp_for_response([item_str, item_nested])

    assert clean[0] == "raw-string"
    # 嵌套 dict 也会走剥离（但没有校验字段可剥），原样回传
    assert clean[1] == item_nested
    assert disabled == []
