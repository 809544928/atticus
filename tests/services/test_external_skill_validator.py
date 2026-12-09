"""Tests for external_skill_validator (synchronous schema/size gate).

设计变更：脚本拦截 / 命令样态 / 本地引用三套规则已经迁移到异步 LLM 校验
（``external_skill_llm_validator``），这里仅保留 schema + body size 两类断言。
"""

from __future__ import annotations

import pytest

from atticus.services.external_skill_validator import (
    ERROR_CODES,
    HARD_SIZE_LIMIT,
    SOFT_SIZE_LIMIT,
    validate_skill_content,
)


_VALID_FRONTMATTER = (
    "---\n"
    "name: demo-skill\n"
    "description: A demo skill.\n"
    "mcp_tools:\n"
    "  - atticus_chat\n"
    "  - list_atticus_agents\n"
    "---\n"
)


def _wrap(body: str = "Body text without scripts.\n", frontmatter: str | None = None) -> str:
    fm = frontmatter if frontmatter is not None else _VALID_FRONTMATTER
    return fm + "\n" + body


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------


def test_valid_skill_passes():
    outcome = validate_skill_content(_wrap("纯文本说明 ─ 没有代码块。\n"))
    assert outcome.valid is True
    assert outcome.code is None
    assert outcome.name == "demo-skill"
    assert outcome.description == "A demo skill."
    assert outcome.mcp_tools == ["atticus_chat", "list_atticus_agents"]
    assert outcome.warnings == []


def test_mcp_tools_missing_is_not_error():
    fm = "---\nname: x\ndescription: y\n---\n"
    outcome = validate_skill_content(_wrap("纯文本.", frontmatter=fm))
    assert outcome.valid is True
    assert outcome.mcp_tools == []


def test_mcp_tools_scalar_string_accepted():
    fm = "---\nname: x\ndescription: y\nmcp_tools: single_tool\n---\n"
    outcome = validate_skill_content(_wrap("纯文本.", frontmatter=fm))
    assert outcome.valid is True
    assert outcome.mcp_tools == ["single_tool"]


def test_body_with_scripts_no_longer_blocked_by_sync_path():
    """脚本拦截已下沉到 LLM 校验；同步路径**不再**因 ```bash 等围栏拒绝。"""
    body = "## 用法\n\n```bash\npython scan.py\nkubectl get pods\n```\n"
    outcome = validate_skill_content(_wrap(body))
    assert outcome.valid is True


def test_body_with_local_ref_no_longer_blocked_by_sync_path():
    """本地路径引用同样下沉到 LLM 校验，同步路径放行。"""
    body = "详见 [使用指南](./README.md)\n"
    outcome = validate_skill_content(_wrap(body))
    assert outcome.valid is True


# ---------------------------------------------------------------------------
# Frontmatter checks
# ---------------------------------------------------------------------------


def test_missing_frontmatter():
    outcome = validate_skill_content("没有任何 frontmatter 的纯文档。")
    assert outcome.valid is False
    assert outcome.code == ERROR_CODES["frontmatter_missing"]


def test_unclosed_frontmatter():
    outcome = validate_skill_content("---\nname: x\ndescription: y\n\nbody without close")
    assert outcome.valid is False
    assert outcome.code == ERROR_CODES["frontmatter_missing"]


def test_frontmatter_invalid_yaml():
    raw = "---\nname: x\ndescription: : : :\n---\nbody"
    outcome = validate_skill_content(raw)
    assert outcome.valid is False
    assert outcome.code == ERROR_CODES["frontmatter_invalid_yaml"]


@pytest.mark.parametrize(
    "fm,expected_missing",
    [
        ("---\ndescription: y\n---\n", "name"),
        ("---\nname: x\n---\n", "description"),
        ("---\nname: ' '\ndescription: y\n---\n", "name"),
        ("---\nname: x\ndescription: ''\n---\n", "description"),
    ],
)
def test_frontmatter_missing_required_field(fm: str, expected_missing: str):
    outcome = validate_skill_content(_wrap("body", frontmatter=fm))
    assert outcome.valid is False
    assert outcome.code == ERROR_CODES["frontmatter_missing_field"]
    assert expected_missing in (outcome.reason or "")


# ---------------------------------------------------------------------------
# Body size
# ---------------------------------------------------------------------------


def test_body_at_hard_limit_passes():
    base = _wrap("")
    padding_bytes = HARD_SIZE_LIMIT - len(base.encode("utf-8"))
    raw = base + "a" * padding_bytes
    outcome = validate_skill_content(raw)
    assert outcome.valid is True
    assert outcome.body_size == HARD_SIZE_LIMIT


def test_body_over_hard_limit_rejected():
    base = _wrap("")
    padding_bytes = HARD_SIZE_LIMIT - len(base.encode("utf-8")) + 1
    raw = base + "a" * padding_bytes
    outcome = validate_skill_content(raw)
    assert outcome.valid is False
    assert outcome.code == ERROR_CODES["body_too_large"]


def test_body_over_soft_limit_warns_but_passes():
    base = _wrap("")
    padding_bytes = SOFT_SIZE_LIMIT - len(base.encode("utf-8")) + 100
    raw = base + "a" * padding_bytes
    outcome = validate_skill_content(raw)
    assert outcome.valid is True
    assert outcome.warnings, "soft limit should emit a warning"


# ---------------------------------------------------------------------------
# Removed error codes are no longer exposed
# ---------------------------------------------------------------------------


def test_removed_error_codes_no_longer_in_module():
    """script_lang_forbidden / script_command_pattern / has_local_refs 已彻底移除。"""
    for removed in ("script_lang_forbidden", "script_command_pattern", "has_local_refs"):
        assert removed not in ERROR_CODES
