"""Register GitLab tools with an MCP server."""

from __future__ import annotations

from typing import Optional

from mcp.server.fastmcp import FastMCP

from atticus.tools.gitlab.client import _parse_instances
from atticus.tools.gitlab.tools import (
    _gitlab_clone_and_grep,
    _gitlab_get_commit,
    _gitlab_get_file,
    _gitlab_get_merge_request,
    _gitlab_list_commits,
    _gitlab_list_dir,
    _gitlab_list_merge_requests,
    _gitlab_list_mr_commits,
    _gitlab_search_code,
)


def _escape_percent_for_cursor(s: str) -> str:
    """将 % 转为 %%，避免 Cursor 展示时 % 格式化报错。"""
    return s.replace("%", "%%")


def register(mcp: FastMCP) -> None:
    """Register GitLab tools on the given FastMCP instance. No-ops if gitlab_instances not configured."""
    if not _parse_instances():
        return

    @mcp.tool()
    async def gitlab_get_file(
        project_url: str,
        path: str,
        ref: str = "main",
    ) -> str:
        """Get raw content of a single file in a GitLab repo. project_url = full project URL (e.g. https://gitlab.com/group/repo)."""
        return _escape_percent_for_cursor(await _gitlab_get_file(project_url=project_url, path=path, ref=ref))

    @mcp.tool()
    async def gitlab_list_dir(
        project_url: str,
        path: str = "",
        ref: str = "main",
    ) -> str:
        """List directory (files and subdirs) in a GitLab repo. path empty = repo root."""
        return _escape_percent_for_cursor(await _gitlab_list_dir(project_url=project_url, path=path, ref=ref))

    @mcp.tool()
    async def gitlab_search_code(
        project_url: str,
        query: str,
        ref: Optional[str] = None,
    ) -> str:
        """Search code in a GitLab project (keyword/phrase in file contents). Returns matching blobs."""
        return _escape_percent_for_cursor(await _gitlab_search_code(project_url=project_url, query=query, ref=ref))

    @mcp.tool()
    async def gitlab_list_merge_requests(
        project_url: str,
        state: str = "opened",
        per_page: int = 20,
    ) -> str:
        """List merge requests in a project. state: opened | closed | merged | all."""
        return _escape_percent_for_cursor(
            await _gitlab_list_merge_requests(project_url=project_url, state=state, per_page=per_page)
        )

    @mcp.tool()
    async def gitlab_get_merge_request(
        project_url: str,
        mr_iid: int,
    ) -> str:
        """Get one merge request by IID (the number in MR list)."""
        return _escape_percent_for_cursor(await _gitlab_get_merge_request(project_url=project_url, mr_iid=mr_iid))

    @mcp.tool()
    async def gitlab_list_mr_commits(
        project_url: str,
        mr_iid: int,
    ) -> str:
        """List commits in a merge request."""
        return _escape_percent_for_cursor(await _gitlab_list_mr_commits(project_url=project_url, mr_iid=mr_iid))

    @mcp.tool()
    async def gitlab_list_commits(
        project_url: str,
        ref_name: Optional[str] = None,
        path: Optional[str] = None,
        per_page: int = 30,
    ) -> str:
        """List repository commits. ref_name = branch/tag; path = optional path filter."""
        return _escape_percent_for_cursor(
            await _gitlab_list_commits(
                project_url=project_url,
                ref_name=ref_name,
                path=path,
                per_page=per_page,
            )
        )

    @mcp.tool()
    async def gitlab_get_commit(
        project_url: str,
        sha: str,
    ) -> str:
        """Get one commit by SHA (full or short)."""
        return _escape_percent_for_cursor(await _gitlab_get_commit(project_url=project_url, sha=sha))

    @mcp.tool()
    async def gitlab_clone_and_grep(
        project_url: str,
        ref: str = "main",
        pattern: str = "",
        path_prefix: Optional[str] = None,
        max_results: int = 200,
    ) -> str:
        """Fallback: clone the repo (shallow) and run grep/ripgrep locally. Use when gitlab_search_code is unavailable or you need regex. Slower for large repos."""
        return _escape_percent_for_cursor(
            await _gitlab_clone_and_grep(
                project_url=project_url,
                ref=ref,
                pattern=pattern,
                path_prefix=path_prefix,
                max_results=max_results,
            )
        )
