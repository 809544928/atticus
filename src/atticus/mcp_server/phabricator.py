"""Register Phabricator tools with an MCP server."""

from __future__ import annotations

from mcp.server.fastmcp import FastMCP

from atticus.tools.phabricator.client import _parse_instance
from atticus.tools.phabricator.tools import (
    _phabricator_get_comments,
    _phabricator_get_diff,
    _phabricator_get_raw_diff,
    _phabricator_get_revision,
)


def _escape_percent_for_cursor(s: str) -> str:
    """将 % 转为 %%，避免 Cursor 展示时 % 格式化报错。"""
    return s.replace("%", "%%")


def register(mcp: FastMCP) -> None:
    """Register Phabricator tools on the given FastMCP instance. No-ops if phabricator_instance not configured."""
    if not _parse_instance():
        return

    @mcp.tool()
    async def phabricator_get_revision(revision_id: str) -> str:
        """获取 Phabricator Revision（代码评审）的元信息，包括标题、作者、状态、描述。输入 revision_id 如 'D590487' 或 '590487'。"""
        return _escape_percent_for_cursor(await _phabricator_get_revision(revision_id=revision_id))

    @mcp.tool()
    async def phabricator_get_diff(revision_id: str) -> str:
        """获取 Revision 的 Diff 详情，包括 diffID、修改的文件列表、关联的 commits。返回的 diffID 用于调用 phabricator_get_raw_diff 获取代码变更。"""
        return _escape_percent_for_cursor(await _phabricator_get_diff(revision_id=revision_id))

    @mcp.tool()
    async def phabricator_get_raw_diff(diff_id: int) -> str:
        """获取原始 diff 内容（unified diff 格式）。需要先调用 phabricator_get_diff 获取 diffID。"""
        return _escape_percent_for_cursor(await _phabricator_get_raw_diff(diff_id=diff_id))

    @mcp.tool()
    async def phabricator_get_comments(revision_id: str) -> str:
        """获取 Revision 的评论，包括行内评论（inline comments）和讨论评论。行内评论带有文件路径和行号。"""
        return _escape_percent_for_cursor(await _phabricator_get_comments(revision_id=revision_id))
