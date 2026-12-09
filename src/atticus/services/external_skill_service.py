"""External skill add/refresh：解析 ai-hub repositoryUrl → GitLab 拉 SKILL.md → 同步硬校验 → OSS + 版本表。

LLM 内容审计 / MCP 契约匹配已下沉到 save 后的异步 verify 流程。
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Optional
from urllib.parse import unquote, urlparse

from atticus.api.biz.skill_proxy_routes import fetch_ai_hub_skill_detail
from atticus.infra.external_skill_store import get_external_skill_store
from atticus.infra.oss_storage import (
    build_external_skill_oss_uri,
    write_external_skill,
)
from atticus.services.external_skill_validator import (
    ValidationOutcome,
    validate_skill_content,
)
from atticus.tools.gitlab.client import GitLabClient, resolve_instance_and_project

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


@dataclass
class SkillAddRefreshError(Exception):
    """add / refresh 流程任一步硬拒时抛出。"""

    code: str
    message: str
    detail: dict[str, Any] = field(default_factory=dict)

    def __str__(self) -> str:
        return f"[{self.code}] {self.message}"

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.detail:
            out["detail"] = self.detail
        return out


# 业务错误码
ERR_PLAZA_DETAIL_FAILED = "plaza_detail_failed"
ERR_PLAZA_ITEM_NOT_AVAILABLE = "plaza_item_not_available"
ERR_REPO_URL_PARSE_FAILED = "repository_url_parse_failed"
ERR_GITLAB_NOT_CONFIGURED = "gitlab_instance_not_configured"
ERR_GITLAB_COMMIT_LOOKUP_FAILED = "gitlab_commit_lookup_failed"
ERR_SKILL_FILE_NOT_FOUND = "skill_file_not_found"
ERR_OSS_WRITE_FAILED = "oss_write_failed"
ERR_HAS_SIBLING_FILES = "external_skill_has_sibling_files"


# ---------------------------------------------------------------------------
# Repository URL parsing
# ---------------------------------------------------------------------------


@dataclass
class ParsedRepoLocation:
    """ai-hub item.repositoryUrl 解析后的 GitLab 仓库定位。"""

    base_url: str
    project_path: str
    branch: str
    skill_dir: str
    repository_url: str


# 支持 .../tree/<branch>/<path> / .../-/tree/... / .../-/blob/...
_TREE_RE = re.compile(
    r"^(?P<base>https?://[^/]+)/(?P<project>.+?)/(?:-/)?(?:tree|blob)/(?P<branch>[^/]+)/(?P<path>.*?)/?$",
    re.IGNORECASE,
)


def parse_repository_url(
    repository_url: str, default_branch: str = "master"
) -> ParsedRepoLocation:
    """repositoryUrl → (base_url, project_path, branch, skill_dir)；指向 SKILL.md 时剥离文件名。"""
    if not repository_url or not isinstance(repository_url, str):
        raise SkillAddRefreshError(
            code=ERR_REPO_URL_PARSE_FAILED,
            message="ai-hub 详情未返回有效的 repositoryUrl",
        )

    url = repository_url.strip().rstrip("/")
    m = _TREE_RE.match(url)
    if m:
        base = m.group("base").rstrip("/")
        project = unquote(m.group("project")).strip("/")
        branch = unquote(m.group("branch")).strip("/")
        path = unquote(m.group("path")).strip("/")
        # 指向 SKILL.md 时剥离文件名
        if path.lower().endswith("/skill.md"):
            path = path[: -len("/skill.md")]
        elif path.lower() == "skill.md":
            path = ""
        if not path:
            raise SkillAddRefreshError(
                code=ERR_REPO_URL_PARSE_FAILED,
                message=f"repositoryUrl 未指向子目录：{repository_url}",
            )
        return ParsedRepoLocation(
            base_url=base,
            project_path=project,
            branch=branch,
            skill_dir=path,
            repository_url=repository_url,
        )

    # 纯 project URL 兜底：无法定位 skill 目录
    parsed = urlparse(url)
    if parsed.scheme and parsed.netloc and parsed.path.strip("/"):
        raise SkillAddRefreshError(
            code=ERR_REPO_URL_PARSE_FAILED,
            message=(
                f"repositoryUrl 缺少分支/目录段：{repository_url}；"
                f"期望形如 https://<host>/<group>/<repo>/-/tree/<branch>/<skill_dir>"
            ),
        )
    raise SkillAddRefreshError(
        code=ERR_REPO_URL_PARSE_FAILED,
        message=f"无法解析 repositoryUrl：{repository_url}",
    )


# ---------------------------------------------------------------------------
# GitLab access helpers
# ---------------------------------------------------------------------------


def _parse_gitlab_json(raw: str, *, code: str, op: str) -> Any:
    """解析 GitLab API 返回的 raw JSON；JSON 非法 / 携带 error 字段时抛 SkillAddRefreshError。"""
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise SkillAddRefreshError(
            code=code,
            message=f"GitLab {op} 返回非法 JSON：{e}",
            detail={"raw_head": raw[:200]},
        )
    if isinstance(data, dict) and data.get("error"):
        raise SkillAddRefreshError(
            code=code,
            message=f"GitLab {op} 失败：{data.get('error')}",
            detail={"gitlab_detail": str(data.get("detail", ""))[:200]},
        )
    return data


async def _resolve_head_sha(
    loc: ParsedRepoLocation, client: GitLabClient
) -> str:
    """查 <skill_dir> 的 HEAD commit sha。"""
    raw = await client.list_commits(
        loc.project_path,
        ref_name=loc.branch,
        path=loc.skill_dir,
        per_page=1,
    )
    data = _parse_gitlab_json(raw, code=ERR_GITLAB_COMMIT_LOOKUP_FAILED, op="list_commits")
    if not isinstance(data, list) or not data:
        raise SkillAddRefreshError(
            code=ERR_GITLAB_COMMIT_LOOKUP_FAILED,
            message=(
                f"目录 `{loc.skill_dir}` 在分支 `{loc.branch}` 上没有任何 commit ─ "
                f"目录可能已被删除或重命名。"
            ),
        )
    sha = data[0].get("id") if isinstance(data[0], dict) else None
    if not sha or not isinstance(sha, str):
        raise SkillAddRefreshError(
            code=ERR_GITLAB_COMMIT_LOOKUP_FAILED,
            message="GitLab list_commits 返回结构异常，未拿到 commit id",
        )
    return sha


async def _ensure_single_file_dir(
    loc: ParsedRepoLocation, sha: str, client: GitLabClient
) -> None:
    """约束 <skill_dir> 只含 SKILL.md。附属文件 atticus 不会拉，会让运行时 LLM 视野缺失。"""
    raw = await client.list_dir(loc.project_path, path=loc.skill_dir, ref=sha)
    data = _parse_gitlab_json(raw, code=ERR_SKILL_FILE_NOT_FOUND, op="list_dir")
    if not isinstance(data, list):
        raise SkillAddRefreshError(
            code=ERR_SKILL_FILE_NOT_FOUND,
            message="GitLab list_dir 返回不是列表",
            detail={"raw_head": raw[:200]},
        )

    illegal: list[str] = []
    has_skill_md = False
    for entry in data:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "").strip()
        entry_type = str(entry.get("type") or "").strip()  # blob / tree
        if not name:
            continue
        if entry_type == "blob" and name == "SKILL.md":
            has_skill_md = True
            continue
        # 其他文件 / 子目录都非法
        suffix = "/" if entry_type == "tree" else ""
        illegal.append(f"{name}{suffix}")

    if not has_skill_md:
        raise SkillAddRefreshError(
            code=ERR_SKILL_FILE_NOT_FOUND,
            message=(
                f"目录 `{loc.skill_dir}` 中没有 SKILL.md ─ "
                "请确认 repositoryUrl 指向了正确的 skill 目录。"
            ),
        )
    if illegal:
        raise SkillAddRefreshError(
            code=ERR_HAS_SIBLING_FILES,
            message=(
                f"skill 目录 `{loc.skill_dir}` 含 SKILL.md 之外的内容："
                f"{illegal}。Atticus 仅支持「单文件 SKILL.md」形态，请把附属文件"
                "（references/ / scripts/ / templates/ 等）从仓库中移除，或将其"
                "内容内联进 SKILL.md。"
            ),
            detail={"illegal": illegal, "skill_dir": loc.skill_dir},
        )


async def _fetch_skill_md(
    loc: ParsedRepoLocation, sha: str, client: GitLabClient
) -> str:
    """拉 <skill_dir>/SKILL.md 在 sha 上的原文。"""
    file_path = f"{loc.skill_dir.rstrip('/')}/SKILL.md"
    raw = await client.get_file(loc.project_path, file_path, ref=sha)
    # 失败返回 _error_json，正常返回 raw text
    if raw.startswith('{"error"'):
        try:
            err = json.loads(raw)
        except json.JSONDecodeError:
            err = {}
        raise SkillAddRefreshError(
            code=ERR_SKILL_FILE_NOT_FOUND,
            message=(
                f"GitLab 中找不到 `{file_path}`：{err.get('error', 'unknown')}"
                f"（路径硬约定：<skill_dir>/SKILL.md）"
            ),
        )
    return raw


def _build_gitlab_client(loc: ParsedRepoLocation) -> GitLabClient:
    """从 dynamic_settings.gitlab_instances 按 origin 匹配实例并构造 client。"""
    try:
        inst, _project_path = resolve_instance_and_project(
            f"{loc.base_url}/{loc.project_path}"
        )
    except ValueError as e:
        raise SkillAddRefreshError(
            code=ERR_GITLAB_NOT_CONFIGURED,
            message=str(e),
            detail={"base_url": loc.base_url},
        )
    base = inst.get("url") or loc.base_url
    token = inst.get("private_token") or inst.get("token") or ""
    if not token:
        raise SkillAddRefreshError(
            code=ERR_GITLAB_NOT_CONFIGURED,
            message=f"GitLab 实例 {base} 未配置 private_token",
        )
    return GitLabClient(base, token)


# ---------------------------------------------------------------------------
# Public entry points
# ---------------------------------------------------------------------------


@dataclass
class AddSkillResult:
    """add / refresh 返回结果，router 转 HTTP body。"""

    item_id: str
    commit_sha: str
    name: str
    description: str
    mcp_tools: list[str]
    mcp_servers_snapshot: list[str]
    oss_uri: str
    body_size: int
    warnings: list[str] = field(default_factory=list)


def _mcp_name_snapshot(current_mcp_servers: list[dict]) -> list[str]:
    """mcp_servers → name 列表（trim、去重、保序），供 snapshot 回写。"""
    seen: set[str] = set()
    out: list[str] = []
    for s in current_mcp_servers or []:
        if not isinstance(s, dict):
            continue
        n = s.get("name")
        if not isinstance(n, str):
            continue
        n = n.strip()
        if n and n not in seen:
            seen.add(n)
            out.append(n)
    return out


async def add_or_refresh_skill(
    *,
    item_id: str,
    current_mcp_servers: list[dict],
    cookie: Optional[str],
    operator: Optional[str] = None,
    default_branch: str = "master",
) -> AddSkillResult:
    """add / refresh 统一入口：plaza 详情 → 解析 URL → HEAD sha → 单文件校验 → 拉 md → 同步校验 → OSS + upsert。

    refresh 同 sha 时 OSS 写入和 upsert 都是幂等。
    """
    if not item_id or not isinstance(item_id, str):
        raise SkillAddRefreshError(
            code=ERR_PLAZA_ITEM_NOT_AVAILABLE,
            message="item_id 不能为空",
        )

    detail = await fetch_ai_hub_skill_detail(item_id, cookie)
    if not detail:
        raise SkillAddRefreshError(
            code=ERR_PLAZA_DETAIL_FAILED,
            message=(
                f"ai-hub 详情接口未返回 item `{item_id}` ─ "
                "可能已被作者下架或 ta 的 token 失效。"
            ),
        )

    perm = detail.get("permissionStatus")
    if perm and str(perm).strip() != "AVAILABLE":
        raise SkillAddRefreshError(
            code=ERR_PLAZA_ITEM_NOT_AVAILABLE,
            message=f"item `{item_id}` 权限状态 `{perm}`，不可用",
        )

    repository_url = detail.get("repositoryUrl") or ""
    fallback_name = detail.get("name") or ""
    fallback_description = detail.get("description") or ""

    loc = parse_repository_url(repository_url, default_branch=default_branch)
    client = _build_gitlab_client(loc)

    try:
        sha = await _resolve_head_sha(loc, client)

        # 单文件目录校验（即便 sha 已入库也跑：开销小，每次确认）
        await _ensure_single_file_dir(loc, sha, client)

        raw_md = await _fetch_skill_md(loc, sha, client)
        outcome: ValidationOutcome = validate_skill_content(raw_md)
        if not outcome.valid:
            raise SkillAddRefreshError(
                code=outcome.code or "external_skill_validation_failed",
                message=outcome.reason or "SKILL.md 校验未通过",
                detail={"body_size": outcome.body_size},
            )

        uri = write_external_skill(item_id, sha, raw_md)
        if not uri:
            raise SkillAddRefreshError(
                code=ERR_OSS_WRITE_FAILED,
                message="写入 OSS 失败（请检查 OSS 配置或后端日志）",
            )

        store = get_external_skill_store()
        ok = await store.upsert_draft_version(
            item_id=item_id,
            commit_sha=sha,
            name=outcome.name or fallback_name,
            description=outcome.description or fallback_description,
            branch=loc.branch,
            repository_url=loc.repository_url,
            mcp_tools_cache=outcome.mcp_tools,
            oss_uri=uri,
            body_size=outcome.body_size,
            verified_by=operator,
        )
        if not ok:
            raise SkillAddRefreshError(
                code="external_skill_store_write_failed",
                message="external_skill_versions 写入失败（数据库不可达？）",
            )
    finally:
        await client.close()

    return AddSkillResult(
        item_id=item_id,
        commit_sha=sha,
        name=outcome.name or fallback_name,
        description=outcome.description or fallback_description,
        mcp_tools=outcome.mcp_tools,
        mcp_servers_snapshot=_mcp_name_snapshot(current_mcp_servers),
        oss_uri=uri,
        body_size=outcome.body_size,
        warnings=outcome.warnings,
    )


__all__ = [
    "SkillAddRefreshError",
    "AddSkillResult",
    "ParsedRepoLocation",
    "parse_repository_url",
    "add_or_refresh_skill",
    "ERR_PLAZA_DETAIL_FAILED",
    "ERR_PLAZA_ITEM_NOT_AVAILABLE",
    "ERR_REPO_URL_PARSE_FAILED",
    "ERR_GITLAB_NOT_CONFIGURED",
    "ERR_GITLAB_COMMIT_LOOKUP_FAILED",
    "ERR_SKILL_FILE_NOT_FOUND",
    "ERR_OSS_WRITE_FAILED",
    "ERR_HAS_SIBLING_FILES",
]
