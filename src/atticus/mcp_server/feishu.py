"""Register Feishu wiki tools with an MCP server."""

from __future__ import annotations

from typing import Optional

from mcp.server.fastmcp import FastMCP

from atticus.tools.feishu_mcp.tools import (
    feishu_head as _feishu_head,
    feishu_head_batch as _feishu_head_batch,
    feishu_list_tree as _feishu_list_tree,
    feishu_read_content as _feishu_read_content,
)


def _escape_percent_for_cursor(s: str) -> str:
    """将 % 转为 %%，避免 Cursor 展示工具结果时用 % 格式化导致报错。主应用直接调 tools 不受影响。"""
    return s.replace("%", "%%")


def register(mcp: FastMCP) -> None:
    """Register Feishu wiki tools on the given FastMCP instance."""
    # We need to register on the passed mcp; FastMCP.tool() is a decorator that
    # registers on the instance it's called on. So we define the tool functions
    # and attach them via mcp.tool() by wrapping each.

    @mcp.tool()
    async def feishu_list_tree(
        parent_wiki_link: Optional[str] = None,
        space_id: Optional[str] = None,
    ) -> str:
        """Browse the wiki document tree (one level). parent_wiki_link: Feishu wiki link (e.g. https://xxx.feishu.cn/wiki/xxx)."""
        result = await _feishu_list_tree.ainvoke({
            "parent_wiki_link": parent_wiki_link,
            "space_id": space_id,
        })
        return _escape_percent_for_cursor(result)

    @mcp.tool()
    async def feishu_head(
        wiki_link: str,
        max_chars: int = 300,
    ) -> str:
        """Preview the first N characters of one document. wiki_link: Feishu wiki document link."""
        result = await _feishu_head.ainvoke({
            "wiki_link": wiki_link,
            "max_chars": max_chars,
        })
        return _escape_percent_for_cursor(result)

    @mcp.tool()
    async def feishu_head_batch(
        wiki_links: list[str],
        max_chars: int = 300,
    ) -> str:
        """Batch preview multiple documents (max 10). wiki_links: list of Feishu wiki document links."""
        result = await _feishu_head_batch.ainvoke({
            "wiki_links": wiki_links,
            "max_chars": max_chars,
        })
        return _escape_percent_for_cursor(result)

    @mcp.tool()
    async def feishu_read_content(
        wiki_link: str,
    ) -> str:
        """Read full document content (Markdown, tables, images). wiki_link: Feishu wiki document link.
        Note: When called via MCP, images are replaced with [图片] placeholders."""
        result = await _feishu_read_content.ainvoke({
            "wiki_link": wiki_link,
        })
        # MCP returns string only; extract text parts from multimodal blocks
        if isinstance(result, list):
            texts = []
            for block in result:
                if isinstance(block, dict) and block.get("type") == "text":
                    texts.append(block["text"])
                elif isinstance(block, dict) and block.get("type") == "image_url":
                    texts.append("[图片]")
            return _escape_percent_for_cursor("\n\n".join(texts))
        return _escape_percent_for_cursor(str(result))
