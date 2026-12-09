"""Tests for external_skill_llm_validator ─ LLM 输出解析与归一。"""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch

import pytest

from atticus.services.external_skill_llm_validator import (
    SkillValidationResult,
    _normalize_mcp_server_views,
    validate_skill_for_agent,
)


def _llm_returning(payload: dict | str):
    """Patch FastTaskAgent.run to return the given payload (dict → json string)."""
    raw = payload if isinstance(payload, str) else json.dumps(payload)
    mock = AsyncMock(return_value=raw)
    return patch(
        "atticus.agents.internal.FastTaskAgent.run",
        new=mock,
    )


# ---------------------------------------------------------------------------
# Happy-path parsing
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_valid_llm_output_parsed_into_result():
    payload = {
        "content_verdict": "pass",
        "content_reason": "",
        "content_issues": [],
        "mcp_resolved": [{"tool": "get_x", "server": "server_a"}],
        "mcp_missing": [],
    }
    with _llm_returning(payload):
        result = await validate_skill_for_agent(
            skill_md="---\nname: x\ndescription: y\n---\nbody",
            skill_mcp_tools=["get_x"],
            agent_mcp_servers=[{"name": "server_a"}],
        )
    assert isinstance(result, SkillValidationResult)
    assert result.content_verdict == "pass"
    assert result.mcp_resolved == [{"tool": "get_x", "server": "server_a"}]
    assert result.mcp_missing == []
    assert result.passed is True


@pytest.mark.asyncio
async def test_json_with_code_fence_is_stripped():
    payload_json = json.dumps(
        {
            "content_verdict": "pass",
            "content_reason": "",
            "content_issues": [],
            "mcp_resolved": [],
            "mcp_missing": [],
        }
    )
    fenced = f"```json\n{payload_json}\n```"
    with _llm_returning(fenced):
        result = await validate_skill_for_agent(
            skill_md="---\nname: x\ndescription: y\n---\nbody",
            skill_mcp_tools=[],
            agent_mcp_servers=[],
        )
    assert result.passed is True


# ---------------------------------------------------------------------------
# Reject paths
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_reject_verdict_sets_passed_false():
    payload = {
        "content_verdict": "reject",
        "content_reason": "含可执行 kubectl 命令",
        "content_issues": [{"type": "unsafe_command", "evidence": "kubectl get pods"}],
        "mcp_resolved": [],
        "mcp_missing": [],
    }
    with _llm_returning(payload):
        result = await validate_skill_for_agent(
            skill_md="---\nname: x\ndescription: y\n---\nbody",
            skill_mcp_tools=[],
            agent_mcp_servers=[],
        )
    assert result.passed is False
    assert result.content_verdict == "reject"
    assert result.content_reason == "含可执行 kubectl 命令"


@pytest.mark.asyncio
async def test_pass_with_missing_mcp_is_not_passed():
    payload = {
        "content_verdict": "pass",
        "content_reason": "",
        "content_issues": [],
        "mcp_resolved": [],
        "mcp_missing": ["missing_mcp"],
    }
    with _llm_returning(payload):
        result = await validate_skill_for_agent(
            skill_md="---\nname: x\ndescription: y\n---\nbody",
            skill_mcp_tools=["missing_mcp.do"],
            agent_mcp_servers=[{"name": "other"}],
        )
    assert result.passed is False
    assert result.mcp_missing == ["missing_mcp"]


# ---------------------------------------------------------------------------
# Failure modes (parser errors / empty output)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_non_json_output_raises_runtime_error():
    with _llm_returning("这不是 JSON 而是一段中文"):
        with pytest.raises(RuntimeError):
            await validate_skill_for_agent(
                skill_md="---\nname: x\ndescription: y\n---\nbody",
                skill_mcp_tools=[],
                agent_mcp_servers=[],
            )


@pytest.mark.asyncio
async def test_missing_required_field_raises_runtime_error():
    bad = {"content_reason": "x"}  # 缺 content_verdict
    with _llm_returning(bad):
        with pytest.raises(RuntimeError):
            await validate_skill_for_agent(
                skill_md="---\nname: x\ndescription: y\n---\nbody",
                skill_mcp_tools=[],
                agent_mcp_servers=[],
            )


@pytest.mark.asyncio
async def test_empty_output_raises_runtime_error():
    with _llm_returning(""):
        with pytest.raises(RuntimeError):
            await validate_skill_for_agent(
                skill_md="---\nname: x\ndescription: y\n---\nbody",
                skill_mcp_tools=[],
                agent_mcp_servers=[],
            )


# ---------------------------------------------------------------------------
# _normalize_mcp_server_views
# ---------------------------------------------------------------------------


def test_normalize_extracts_name_and_tool_classifications():
    raw = [
        {
            "name": "server_a",
            "description": "desc a",
            "tool_classifications": [
                {"name": "get_x"},
                {"name": "post_y"},
                {"name": ""},
            ],
        },
        {"name": "server_b", "tool_classifications": ["bare_tool"]},
        {"name": "", "tool_classifications": []},  # 应该被丢弃
        "not-a-dict",
    ]
    views = _normalize_mcp_server_views(raw)
    assert [v.name for v in views] == ["server_a", "server_b"]
    assert views[0].tools == ["get_x", "post_y"]
    assert views[0].description == "desc a"
    assert views[1].tools == ["bare_tool"]


def test_normalize_handles_missing_classifications():
    """MCP verify 还没跑完时 tool_classifications 缺失 ─ tools=[] 仍然要保留 name。"""
    views = _normalize_mcp_server_views([{"name": "server_a"}])
    assert len(views) == 1
    assert views[0].name == "server_a"
    assert views[0].tools == []
