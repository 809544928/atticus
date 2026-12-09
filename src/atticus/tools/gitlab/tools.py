"""GitLab tools: get_file, list_dir, search_code, MR and commit APIs."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Optional

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from atticus.tools.adapters import to_langchain_list
from atticus.tools.gitlab.client import clone_and_grep, get_client_for_project_url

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
    return truncated + "\n... [output truncated — file too large, use specific path or query to narrow scope]"


# ---------- Input schemas ----------


class GitlabGetFileInput(BaseModel):
    project_url: str = Field(..., description="Full GitLab project URL, e.g. https://gitlab.com/group/repo")
    path: str = Field(..., description="File path in repo, e.g. src/main.py")
    ref: str = Field(default="main", description="Branch, tag or commit SHA (default: main)")


class GitlabListDirInput(BaseModel):
    project_url: str = Field(..., description="Full GitLab project URL")
    path: str = Field(default="", description="Directory path (empty = repo root)")
    ref: str = Field(default="main", description="Branch, tag or commit SHA (default: main)")


class GitlabSearchCodeInput(BaseModel):
    project_url: str = Field(..., description="Full GitLab project URL")
    query: str = Field(..., description="Search query (keyword or phrase)")
    ref: Optional[str] = Field(default=None, description="Optional branch/tag to search in")


class GitlabListMergeRequestsInput(BaseModel):
    project_url: str = Field(..., description="Full GitLab project URL")
    state: str = Field(default="opened", description="opened | closed | merged | all")
    per_page: int = Field(default=20, ge=1, le=100, description="Max MRs to return (default 20)")


class GitlabGetMergeRequestInput(BaseModel):
    project_url: str = Field(..., description="Full GitLab project URL")
    mr_iid: int = Field(..., description="Merge request IID (number shown in MR list)")


class GitlabListMrCommitsInput(BaseModel):
    project_url: str = Field(..., description="Full GitLab project URL")
    mr_iid: int = Field(..., description="Merge request IID")


class GitlabListCommitsInput(BaseModel):
    project_url: str = Field(..., description="Full GitLab project URL")
    ref_name: Optional[str] = Field(default=None, description="Branch/tag (default: default branch)")
    path: Optional[str] = Field(default=None, description="Limit to commits touching this path")
    per_page: int = Field(default=30, ge=1, le=100, description="Max commits (default 30)")


class GitlabGetCommitInput(BaseModel):
    project_url: str = Field(..., description="Full GitLab project URL")
    sha: str = Field(..., description="Commit SHA (full or short)")


class GitlabCloneAndGrepInput(BaseModel):
    project_url: str = Field(..., description="Full GitLab project URL")
    ref: str = Field(default="main", description="Branch or tag to clone (default: main)")
    pattern: str = Field(...,
                         description="Search pattern (regex supported; use when gitlab_search_code is unavailable)")
    path_prefix: Optional[str] = Field(default=None, description="Limit search to this dir inside repo (e.g. src)")
    max_results: int = Field(default=200, ge=1, le=1000, description="Max matching lines (default 200)")


class GitlabCompareInput(BaseModel):
    project_url: str = Field(..., description="Full GitLab project URL, e.g. https://gitlab.com/group/repo")
    from_ref: str = Field(..., description="Source branch, tag or commit SHA")
    to_ref: str = Field(..., description="Target branch, tag or commit SHA")
    straight: bool = Field(default=False, description="If true, compare from→to directly; if false (default), compare from merge-base")
    max_commits: int = Field(default=50, ge=1, le=500, description="Max commits to return (default 50)")


# ---------- Async handlers ----------


def _err_not_accessible() -> str:
    """统一返回：未配置时对调用方不暴露配置细节，只说明读不到。"""
    return json.dumps({"error": "无法访问该仓库", "detail": "该 GitLab 地址未配置"}, ensure_ascii=False)


async def _gitlab_get_file(project_url: str, path: str, ref: str = "main") -> str:
    try:
        client, project_path = await get_client_for_project_url(project_url)
    except ValueError:
        return _err_not_accessible()
    result = await client.get_file(project_path, path, ref)
    return _truncate_output(result)


async def _gitlab_list_dir(project_url: str, path: str = "", ref: str = "main") -> str:
    try:
        client, project_path = await get_client_for_project_url(project_url)
    except ValueError:
        return _err_not_accessible()
    return await client.list_dir(project_path, path, ref)


async def _gitlab_search_code(project_url: str, query: str, ref: Optional[str] = None) -> str:
    try:
        client, project_path = await get_client_for_project_url(project_url)
    except ValueError:
        return _err_not_accessible()
    return await client.search_code(project_path, query, ref)


async def _gitlab_list_merge_requests(
        project_url: str, state: str = "opened", per_page: int = 20
) -> str:
    try:
        client, project_path = await get_client_for_project_url(project_url)
    except ValueError:
        return _err_not_accessible()
    return await client.list_merge_requests(project_path, state, per_page)


async def _gitlab_get_merge_request(project_url: str, mr_iid: int) -> str:
    try:
        client, project_path = await get_client_for_project_url(project_url)
    except ValueError:
        return _err_not_accessible()
    return await client.get_merge_request(project_path, mr_iid)


async def _gitlab_list_mr_commits(project_url: str, mr_iid: int) -> str:
    try:
        client, project_path = await get_client_for_project_url(project_url)
    except ValueError:
        return _err_not_accessible()
    return await client.list_mr_commits(project_path, mr_iid)


async def _gitlab_list_commits(
        project_url: str,
        ref_name: Optional[str] = None,
        path: Optional[str] = None,
        per_page: int = 30,
) -> str:
    try:
        client, project_path = await get_client_for_project_url(project_url)
    except ValueError:
        return _err_not_accessible()
    return await client.list_commits(project_path, ref_name, path, per_page)


async def _gitlab_get_commit(project_url: str, sha: str) -> str:
    try:
        client, project_path = await get_client_for_project_url(project_url)
    except ValueError:
        return _err_not_accessible()
    return await client.get_commit(project_path, sha)


async def _gitlab_clone_and_grep(
        project_url: str,
        ref: str = "main",
        pattern: str = "",
        path_prefix: Optional[str] = None,
        max_results: int = 200,
) -> str:
    result = await clone_and_grep(
        project_url=project_url,
        ref=ref,
        pattern=pattern,
        path_prefix=path_prefix,
        max_results=max_results,
    )
    return _truncate_output(result)


async def _gitlab_compare(
        project_url: str,
        from_ref: str,
        to_ref: str,
        straight: bool = False,
        max_commits: int = 50,
) -> str:
    try:
        client, project_path = await get_client_for_project_url(project_url)
    except ValueError:
        return _err_not_accessible()
    return await client.compare(project_path, from_ref, to_ref, straight, max_commits)


def get_tool_defs() -> list["ToolDef"]:
    """Return ToolDef list for GitLab (files, dir, search, MR, commits). Empty if gitlab_instances not configured."""
    from atticus.tools.base import ToolDef

    from atticus.tools.gitlab.client import _parse_instances

    if not _parse_instances():
        return []

    return [
        ToolDef(
            name="gitlab_get_file",
            description="Get raw content of a single file in a GitLab repo. project_url = full project URL (e.g. https://gitlab.com/group/repo).",
            parameters=GitlabGetFileInput,
            handler=_gitlab_get_file,
        ),
        ToolDef(
            name="gitlab_list_dir",
            description="List directory (files and subdirs) in a GitLab repo. path empty = repo root.",
            parameters=GitlabListDirInput,
            handler=_gitlab_list_dir,
        ),
        ToolDef(
            name="gitlab_search_code",
            description="Search code in a GitLab project (keyword/phrase in file contents). Returns matching blobs.",
            parameters=GitlabSearchCodeInput,
            handler=_gitlab_search_code,
        ),
        ToolDef(
            name="gitlab_list_merge_requests",
            description="List merge requests in a project. state: opened | closed | merged | all.",
            parameters=GitlabListMergeRequestsInput,
            handler=_gitlab_list_merge_requests,
        ),
        ToolDef(
            name="gitlab_get_merge_request",
            description="Get one merge request by IID (the number in MR list).",
            parameters=GitlabGetMergeRequestInput,
            handler=_gitlab_get_merge_request,
        ),
        ToolDef(
            name="gitlab_list_mr_commits",
            description="List commits in a merge request.",
            parameters=GitlabListMrCommitsInput,
            handler=_gitlab_list_mr_commits,
        ),
        ToolDef(
            name="gitlab_list_commits",
            description="List repository commits. ref_name = branch/tag; path = optional path filter.",
            parameters=GitlabListCommitsInput,
            handler=_gitlab_list_commits,
        ),
        ToolDef(
            name="gitlab_get_commit",
            description="Get one commit by SHA (full or short).",
            parameters=GitlabGetCommitInput,
            handler=_gitlab_get_commit,
        ),
        ToolDef(
            name="gitlab_clone_and_grep",
            description=(
                "Fallback: clone the repo (shallow) and run grep/ripgrep locally. "
                "Use when gitlab_search_code is unavailable or you need regex. Slower for large repos; supports pattern as regex."
            ),
            parameters=GitlabCloneAndGrepInput,
            handler=_gitlab_clone_and_grep,
        ),
        ToolDef(
            name="gitlab_compare",
            description=(
                "Compare two branches, tags or commits in a GitLab repo. "
                "Returns commit list, changed file paths and web_url. "
                "Use to see what code changed between two releases."
            ),
            parameters=GitlabCompareInput,
            handler=_gitlab_compare,
        ),
    ]


def get_gitlab_tools() -> list[StructuredTool]:
    from atticus.tools.adapters.langchain import to_langchain_list
    tools: list[StructuredTool] = []
    tools.extend(to_langchain_list(get_tool_defs()))
    return tools
