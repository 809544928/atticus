"""Tests for agent_config_validator._check_external_skills.

保留的同步检查：
- **C1** 重名 → severe
- **C5** 数量上限：>10 severe；>6 warning

契约校验（C2）已下沉到异步 LLM 流程（external_skill_verify_service），不在
本测试覆盖范围。
"""

from __future__ import annotations

import pytest

from atticus.services.agent_config_validator import validate_agent_config


def _payload(external_skills: list[dict], mcp_servers: list[dict] | None = None) -> dict:
    return {
        "mcp_servers": mcp_servers or [],
        "external_skills": external_skills,
    }


def _has(result, code: str) -> bool:
    return any(i.code == code for i in result.issues)


# ---------------------------------------------------------------------------
# C1 重名
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c1_duplicate_name_blocks_severe():
    result = await validate_agent_config(
        _payload(
            [
                {"item_id": "a", "commit_sha": "1", "name": "demo"},
                {"item_id": "b", "commit_sha": "2", "name": "demo"},
            ]
        )
    )
    assert _has(result, "external_skill_name_duplicated")


@pytest.mark.asyncio
async def test_c1_unique_names_no_warn():
    result = await validate_agent_config(
        _payload(
            [
                {"item_id": "a", "commit_sha": "1", "name": "demo-a"},
                {"item_id": "b", "commit_sha": "2", "name": "demo-b"},
            ]
        )
    )
    assert not _has(result, "external_skill_name_duplicated")


# ---------------------------------------------------------------------------
# C5 数量上限
# ---------------------------------------------------------------------------


def _many_skills(n: int) -> list[dict]:
    return [
        {"item_id": f"item{i}", "commit_sha": "x", "name": f"name{i}"}
        for i in range(n)
    ]


@pytest.mark.asyncio
async def test_c5_under_soft_limit_no_issue():
    result = await validate_agent_config(_payload(_many_skills(3)))
    assert not _has(result, "external_skill_too_many_soft")
    assert not _has(result, "external_skill_too_many_hard")


@pytest.mark.asyncio
async def test_c5_soft_limit_warns():
    result = await validate_agent_config(_payload(_many_skills(8)))
    assert _has(result, "external_skill_too_many_soft")
    assert not _has(result, "external_skill_too_many_hard")


@pytest.mark.asyncio
async def test_c5_hard_limit_blocks():
    result = await validate_agent_config(_payload(_many_skills(11)))
    assert _has(result, "external_skill_too_many_hard")


# ---------------------------------------------------------------------------
# C2 已下沉到 LLM 异步校验：同步路径不再产出该 code
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_c2_contract_check_no_longer_runs_in_sync_path():
    payload = _payload(
        [
            {
                "item_id": "a",
                "commit_sha": "1",
                "name": "demo",
                "mcp_servers_snapshot": ["needed_mcp"],
                "mcp_tools": ["needed_mcp.do_something"],
            }
        ],
        mcp_servers=[{"name": "different_mcp"}],
    )
    result = await validate_agent_config(payload)
    assert not _has(result, "external_skill_mcp_tools_missing")
