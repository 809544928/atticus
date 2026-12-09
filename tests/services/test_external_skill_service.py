"""Tests for external_skill_service ─ repository URL 解析 + 单文件目录校验。

契约校验已迁移到异步 LLM 流程（``external_skill_verify_service``），不在此处覆盖。
"""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock

import pytest

from atticus.services.external_skill_service import (
    ERR_HAS_SIBLING_FILES,
    ERR_REPO_URL_PARSE_FAILED,
    ERR_SKILL_FILE_NOT_FOUND,
    ParsedRepoLocation,
    SkillAddRefreshError,
    _ensure_single_file_dir,
    parse_repository_url,
)


# ---------------------------------------------------------------------------
# parse_repository_url
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url,expected_branch,expected_dir",
    [
        # 标准 /-/tree/ 形态
        (
            "https://gitlab.example.com/group/repo/-/tree/master/skills/atticus-chat",
            "master",
            "skills/atticus-chat",
        ),
        # 老式 /tree/ 形态（无 -/）
        (
            "https://gitlab.example.com/group/repo/tree/main/path/to/skill",
            "main",
            "path/to/skill",
        ),
        # /-/blob/.../SKILL.md ─ 应剥离文件名
        (
            "https://gitlab.example.com/group/repo/-/blob/develop/skills/foo/SKILL.md",
            "develop",
            "skills/foo",
        ),
        # 末尾带 /
        (
            "https://gitlab.example.com/group/sub/repo/-/tree/master/a/b/c/",
            "master",
            "a/b/c",
        ),
        # 跨多层 group
        (
            "https://gitlab.example.com/g1/g2/g3/repo/-/tree/release/x/y",
            "release",
            "x/y",
        ),
    ],
)
def test_parse_repository_url_happy(url: str, expected_branch: str, expected_dir: str):
    loc = parse_repository_url(url)
    assert loc.branch == expected_branch
    assert loc.skill_dir == expected_dir
    assert loc.base_url == "https://gitlab.example.com"
    assert loc.project_path.endswith("repo")


@pytest.mark.parametrize(
    "url",
    [
        "",
        "not-a-url",
        # 缺分支/目录段：纯 project URL
        "https://gitlab.example.com/group/repo",
        "https://gitlab.example.com/group/repo/-/tree/master",  # 没有目录段
    ],
)
def test_parse_repository_url_rejects_invalid(url: str):
    with pytest.raises(SkillAddRefreshError) as exc_info:
        parse_repository_url(url)
    assert exc_info.value.code == ERR_REPO_URL_PARSE_FAILED


def test_parse_repository_url_preserves_original():
    loc = parse_repository_url(
        "https://x.y/g/r/-/tree/master/dir"
    )
    assert loc.repository_url == "https://x.y/g/r/-/tree/master/dir"


# ---------------------------------------------------------------------------
# _ensure_single_file_dir
# ---------------------------------------------------------------------------


def _loc() -> ParsedRepoLocation:
    return ParsedRepoLocation(
        base_url="https://gitlab.example.com",
        project_path="g/r",
        branch="master",
        skill_dir="skills/foo",
        repository_url="https://gitlab.example.com/g/r/-/tree/master/skills/foo",
    )


def _mock_client_listing(entries: list[dict]) -> MagicMock:
    """构造一个 GitLabClient mock，``list_dir`` 返回给定 entries 的 JSON 串。"""
    client = MagicMock()
    client.list_dir = AsyncMock(return_value=json.dumps(entries))
    return client


@pytest.mark.asyncio
async def test_ensure_single_file_dir_passes_when_only_skill_md():
    client = _mock_client_listing([{"name": "SKILL.md", "type": "blob"}])
    # 不抛即视为通过
    await _ensure_single_file_dir(_loc(), "sha1", client)


@pytest.mark.asyncio
async def test_ensure_single_file_dir_rejects_sibling_blob():
    client = _mock_client_listing(
        [
            {"name": "SKILL.md", "type": "blob"},
            {"name": "README.md", "type": "blob"},
        ]
    )
    with pytest.raises(SkillAddRefreshError) as exc:
        await _ensure_single_file_dir(_loc(), "sha1", client)
    assert exc.value.code == ERR_HAS_SIBLING_FILES
    assert "README.md" in str(exc.value.detail.get("illegal"))


@pytest.mark.asyncio
async def test_ensure_single_file_dir_rejects_subdirectory():
    """references/ 子目录这种"非单文件 skill" 必须拒绝（带 ``/`` 后缀提示）。"""
    client = _mock_client_listing(
        [
            {"name": "SKILL.md", "type": "blob"},
            {"name": "references", "type": "tree"},
        ]
    )
    with pytest.raises(SkillAddRefreshError) as exc:
        await _ensure_single_file_dir(_loc(), "sha1", client)
    assert exc.value.code == ERR_HAS_SIBLING_FILES
    illegal = exc.value.detail.get("illegal") or []
    assert "references/" in illegal


@pytest.mark.asyncio
async def test_ensure_single_file_dir_rejects_when_no_skill_md():
    client = _mock_client_listing([{"name": "README.md", "type": "blob"}])
    with pytest.raises(SkillAddRefreshError) as exc:
        await _ensure_single_file_dir(_loc(), "sha1", client)
    assert exc.value.code == ERR_SKILL_FILE_NOT_FOUND


@pytest.mark.asyncio
async def test_ensure_single_file_dir_gitlab_error_falls_through():
    client = MagicMock()
    client.list_dir = AsyncMock(
        return_value=json.dumps({"error": "HTTP 404", "detail": "not found"})
    )
    with pytest.raises(SkillAddRefreshError) as exc:
        await _ensure_single_file_dir(_loc(), "sha1", client)
    assert exc.value.code == ERR_SKILL_FILE_NOT_FOUND
