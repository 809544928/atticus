"""SKILL.md 同步硬校验：YAML frontmatter（name/description 必填）+ 体积（>32KB 拒；>16KB 软警告）。

语义级规则（脚本黑名单 / 本地引用等）已下沉到 LLM 异步校验。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Optional

import yaml

logger = logging.getLogger(__name__)


HARD_SIZE_LIMIT = 32 * 1024  # 32 KB
SOFT_SIZE_LIMIT = 16 * 1024  # 16 KB


@dataclass
class ValidationOutcome:
    """SKILL.md 内容校验结果。valid=False 即硬拒。"""

    valid: bool
    reason: Optional[str] = None
    code: Optional[str] = None
    name: str = ""
    description: str = ""
    mcp_tools: list[str] = field(default_factory=list)
    body_size: int = 0
    warnings: list[str] = field(default_factory=list)


ERROR_CODES = {
    "frontmatter_missing": "frontmatter_missing",
    "frontmatter_invalid_yaml": "frontmatter_invalid_yaml",
    "frontmatter_missing_field": "frontmatter_missing_field",
    "body_too_large": "body_too_large",
}


def _split_frontmatter(raw: str) -> tuple[Optional[str], str]:
    """分离 frontmatter 与正文；缺头/缺关闭符 → (None, raw)。"""
    if not raw.startswith("---"):
        return None, raw

    remainder = raw[3:]
    if not remainder.startswith("\n"):
        return None, raw

    end_idx = remainder.find("\n---")
    if end_idx == -1:
        return None, raw

    fm_text = remainder[:end_idx]
    after = remainder[end_idx + 4 :]
    if after.startswith("\n"):
        after = after[1:]
    elif after.startswith("\r\n"):
        after = after[2:]
    return fm_text, after


def _normalize_mcp_tools(value: object) -> list[str]:
    """frontmatter.mcp_tools → list[str]；非法返回空。"""
    if value is None:
        return []
    if isinstance(value, list):
        out: list[str] = []
        for x in value:
            if isinstance(x, str) and x.strip():
                out.append(x.strip())
        return out
    if isinstance(value, str) and value.strip():
        return [value.strip()]
    return []


def validate_skill_content(raw: str) -> ValidationOutcome:
    """同步硬规则校验 SKILL.md。"""
    if raw is None:
        return ValidationOutcome(
            valid=False,
            reason="SKILL.md 内容为空",
            code=ERROR_CODES["frontmatter_missing"],
        )

    body_size = len(raw.encode("utf-8"))

    if body_size > HARD_SIZE_LIMIT:
        return ValidationOutcome(
            valid=False,
            reason=(
                f"SKILL.md 实测 {body_size / 1024:.1f} KB"
                f"（限额 {HARD_SIZE_LIMIT // 1024} KB），作者应拆分多个 skill 或外链 wiki。"
            ),
            code=ERROR_CODES["body_too_large"],
            body_size=body_size,
        )

    fm_text, body = _split_frontmatter(raw)
    del body
    if fm_text is None:
        return ValidationOutcome(
            valid=False,
            reason="SKILL.md 缺少 YAML frontmatter 头部（必须以 `---` 开始并以 `---` 关闭）。",
            code=ERROR_CODES["frontmatter_missing"],
            body_size=body_size,
        )

    try:
        fm = yaml.safe_load(fm_text) or {}
    except yaml.YAMLError as e:
        return ValidationOutcome(
            valid=False,
            reason=f"YAML frontmatter 解析失败：{e}",
            code=ERROR_CODES["frontmatter_invalid_yaml"],
            body_size=body_size,
        )

    if not isinstance(fm, dict):
        return ValidationOutcome(
            valid=False,
            reason="YAML frontmatter 顶层必须是字典对象。",
            code=ERROR_CODES["frontmatter_invalid_yaml"],
            body_size=body_size,
        )

    name = (fm.get("name") or "").strip() if isinstance(fm.get("name"), str) else ""
    description = (
        (fm.get("description") or "").strip()
        if isinstance(fm.get("description"), str)
        else ""
    )

    missing: list[str] = []
    if not name:
        missing.append("name")
    if not description:
        missing.append("description")
    if missing:
        return ValidationOutcome(
            valid=False,
            reason=f"YAML frontmatter 缺少必填字段：{', '.join(missing)}。",
            code=ERROR_CODES["frontmatter_missing_field"],
            body_size=body_size,
        )

    mcp_tools = _normalize_mcp_tools(fm.get("mcp_tools"))

    warnings: list[str] = []
    if body_size > SOFT_SIZE_LIMIT:
        warnings.append(
            f"SKILL.md 实测 {body_size / 1024:.1f} KB，已接近 {HARD_SIZE_LIMIT // 1024} KB 硬上限"
            f"（软警告阈值 {SOFT_SIZE_LIMIT // 1024} KB），建议作者瘦身或拆分。"
        )

    return ValidationOutcome(
        valid=True,
        name=name,
        description=description,
        mcp_tools=mcp_tools,
        body_size=body_size,
        warnings=warnings,
    )


__all__ = [
    "ValidationOutcome",
    "ERROR_CODES",
    "HARD_SIZE_LIMIT",
    "SOFT_SIZE_LIMIT",
    "validate_skill_content",
]
