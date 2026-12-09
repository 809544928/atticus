"""Phabricator tools: get_revision, get_diff, get_raw_diff, get_comments."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from atticus.tools.phabricator.client import _parse_instance, get_client

if TYPE_CHECKING:
    from atticus.tools.base import ToolDef

# -----------------------------------------------------------------------------
# Output truncation (prevents context/checkpoint bloat)
# -----------------------------------------------------------------------------
_MAX_OUTPUT_BYTES = 48_000


def _truncate_output(text: str, max_bytes: int = _MAX_OUTPUT_BYTES) -> str:
    """Truncate tool output to stay within max_bytes."""
    encoded = text.encode("utf-8", errors="ignore")
    if len(encoded) <= max_bytes:
        return text
    truncated = encoded[:max_bytes].decode("utf-8", errors="ignore")
    return truncated + "\n... [output truncated — diff too large, use specific file path to narrow scope]"


# ---------- Input schemas ----------


class PhabricatorGetRevisionInput(BaseModel):
    revision_id: str = Field(
        ...,
        description="Revision ID, e.g. 'D590487' or '590487'",
    )


class PhabricatorGetDiffInput(BaseModel):
    revision_id: str = Field(
        ...,
        description="Revision ID, e.g. 'D590487' or '590487'",
    )


class PhabricatorGetRawDiffInput(BaseModel):
    diff_id: int = Field(
        ...,
        description="Numeric diff ID (from get_diff result, not the D number)",
    )


class PhabricatorGetCommentsInput(BaseModel):
    revision_id: str = Field(
        ...,
        description="Revision ID, e.g. 'D590487' or '590487'",
    )


# ---------- Async handlers ----------


def _err_not_configured() -> str:
    return json.dumps(
        {"error": "未配置 Phabricator", "detail": "phabricator_instance 配置缺失"},
        ensure_ascii=False,
    )


async def _phabricator_get_revision(revision_id: str) -> str:
    """Get Revision metadata (title, author, status, summary)."""
    client = await get_client()
    if not client:
        return _err_not_configured()
    return await client.get_revision(revision_id)


async def _phabricator_get_diff(revision_id: str) -> str:
    """Get Diff details for a Revision (file list, diff ID)."""
    client = await get_client()
    if not client:
        return _err_not_configured()
    return await client.get_diff(revision_id)


async def _phabricator_get_raw_diff(diff_id: int) -> str:
    """Get raw diff content (unified diff format)."""
    client = await get_client()
    if not client:
        return _err_not_configured()
    result = await client.get_raw_diff(diff_id)
    return _truncate_output(result)


async def _phabricator_get_comments(revision_id: str) -> str:
    """Get comments (inline and discussion) for a Revision."""
    client = await get_client()
    if not client:
        return _err_not_configured()
    return await client.get_comments(revision_id)


# ---------- Tool definitions ----------


def get_tool_defs() -> list["ToolDef"]:
    """Return ToolDef list for Phabricator. Empty if phabricator_instance not configured."""
    from atticus.tools.base import ToolDef

    if not _parse_instance():
        return []

    return [
        ToolDef(
            name="phabricator_get_revision",
            description=(
                "获取 Phabricator Revision（代码评审）的元信息，包括标题、作者、状态、描述。"
                "输入 revision_id 如 'D590487' 或 '590487'。"
            ),
            parameters=PhabricatorGetRevisionInput,
            handler=_phabricator_get_revision,
        ),
        ToolDef(
            name="phabricator_get_diff",
            description=(
                "获取 Revision 的 Diff 详情，包括 diffID、修改的文件列表、关联的 commits。"
                "返回的 diffID 用于调用 phabricator_get_raw_diff 获取代码变更。"
            ),
            parameters=PhabricatorGetDiffInput,
            handler=_phabricator_get_diff,
        ),
        ToolDef(
            name="phabricator_get_raw_diff",
            description=(
                "获取原始 diff 内容（unified diff 格式）。"
                "需要先调用 phabricator_get_diff 获取 diffID。"
            ),
            parameters=PhabricatorGetRawDiffInput,
            handler=_phabricator_get_raw_diff,
        ),
        ToolDef(
            name="phabricator_get_comments",
            description=(
                "获取 Revision 的评论，包括行内评论（inline comments）和讨论评论。"
                "行内评论带有文件路径和行号。"
            ),
            parameters=PhabricatorGetCommentsInput,
            handler=_phabricator_get_comments,
        ),
    ]


def get_phabricator_tools() -> list[StructuredTool]:
    """Return LangChain StructuredTool list for Phabricator."""
    from atticus.tools.adapters.langchain import to_langchain_list

    return to_langchain_list(get_tool_defs())
