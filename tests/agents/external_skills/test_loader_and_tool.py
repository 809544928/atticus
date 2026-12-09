"""Tests for external_skills.loader + external_skills.tool。"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from atticus.agents.external_skills.loader import (
    build_external_skills_registry,
    get_external_skill_specs_for_agent,
)
from atticus.agents.external_skills.tool import (
    GET_EXTERNAL_SKILL_PROCEDURE_NAME,
    make_get_external_skill_procedure_tool,
)
from atticus.agents.prompt_template.config import ExternalSkillSpec


# ---------------------------------------------------------------------------
# loader
# ---------------------------------------------------------------------------


def _biz_config(skills: list[dict]):
    cfg = MagicMock()
    cfg.external_skills = skills
    return cfg


@pytest.mark.asyncio
async def test_empty_config_returns_empty():
    assert await get_external_skill_specs_for_agent(None) == []
    assert await get_external_skill_specs_for_agent(_biz_config([])) == []


@pytest.mark.asyncio
async def test_uses_snapshot_when_store_empty():
    """版本表查不到时回退到 agent_config 自带的冷冻 name/description（不丢可见性）。"""
    store = MagicMock()
    store.get_versions_by_refs = AsyncMock(return_value=[])
    with patch(
        "atticus.infra.external_skill_store.get_external_skill_store",
        return_value=store,
    ):
        specs = await get_external_skill_specs_for_agent(
            _biz_config(
                [
                    {
                        "item_id": "ps-1",
                        "commit_sha": "abc",
                        "name": "atticus-chat",
                        "description": "demo",
                    }
                ]
            )
        )
    assert len(specs) == 1
    assert specs[0].name == "atticus-chat"
    assert specs[0].description == "demo"
    assert specs[0].item_id == "ps-1"
    assert specs[0].commit_sha == "abc"


@pytest.mark.asyncio
async def test_store_meta_overrides_snapshot_name():
    """版本表查到的 name/description 比 snapshot 优先（作者最新校验通过的元数据）。"""
    store = MagicMock()
    store.get_versions_by_refs = AsyncMock(
        return_value=[
            {
                "item_id": "ps-1",
                "commit_sha": "abc",
                "name": "newest-name",
                "description": "newest-desc",
            }
        ]
    )
    with patch(
        "atticus.infra.external_skill_store.get_external_skill_store",
        return_value=store,
    ):
        specs = await get_external_skill_specs_for_agent(
            _biz_config(
                [
                    {
                        "item_id": "ps-1",
                        "commit_sha": "abc",
                        "name": "stale-snapshot",
                        "description": "stale",
                    }
                ]
            )
        )
    assert specs[0].name == "newest-name"
    assert specs[0].description == "newest-desc"


@pytest.mark.asyncio
async def test_skips_unresolvable_refs():
    """没有 name 的脏 ref 跳过（LLM 无法寻址）。"""
    store = MagicMock()
    store.get_versions_by_refs = AsyncMock(return_value=[])
    with patch(
        "atticus.infra.external_skill_store.get_external_skill_store",
        return_value=store,
    ):
        specs = await get_external_skill_specs_for_agent(
            _biz_config([{"item_id": "ps-1", "commit_sha": "abc"}])  # 无 name
        )
    assert specs == []


def test_build_registry_maps_name_to_ref():
    specs = [
        ExternalSkillSpec(name="a", description="x", item_id="ps-1", commit_sha="11"),
        ExternalSkillSpec(name="b", description="y", item_id="ps-2", commit_sha="22"),
    ]
    reg = build_external_skills_registry(specs)
    assert reg == {"a": ("ps-1", "11"), "b": ("ps-2", "22")}


def test_build_registry_skips_empty_name():
    specs = [ExternalSkillSpec(name="", description="x", item_id="ps-1", commit_sha="11")]
    assert build_external_skills_registry(specs) == {}


# ---------------------------------------------------------------------------
# tool
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_tool_unknown_name_returns_helpful_error():
    t = make_get_external_skill_procedure_tool({"a": ("ps-1", "11")})
    msg = await t.ainvoke({"skill_name": "nope"})
    assert "Unknown external skill" in msg
    assert "['a']" in msg
    assert "get_skill_procedure" in msg  # 引导到内置工具


@pytest.mark.asyncio
async def test_tool_empty_registry_returns_clear_message():
    t = make_get_external_skill_procedure_tool({})
    msg = await t.ainvoke({"skill_name": "x"})
    assert "No external skills" in msg


@pytest.mark.asyncio
async def test_tool_loads_from_oss_when_found():
    with patch(
        "atticus.infra.oss_storage.read_external_skill",
        return_value="# SKILL.md content\n",
    ):
        t = make_get_external_skill_procedure_tool({"a": ("ps-1", "11")})
        msg = await t.ainvoke({"skill_name": "a"})
    assert msg == "# SKILL.md content\n"


@pytest.mark.asyncio
async def test_tool_oss_miss_returns_error_message():
    with patch(
        "atticus.infra.oss_storage.read_external_skill",
        return_value=None,
    ):
        t = make_get_external_skill_procedure_tool({"a": ("ps-1", "11")})
        msg = await t.ainvoke({"skill_name": "a"})
    assert "temporarily unavailable" in msg
    assert "ps-1" in msg


@pytest.mark.asyncio
async def test_tool_does_not_render_template_vars():
    """v1 不支持 {{var}} 渲染（设计 §6.3）。"""
    with patch(
        "atticus.infra.oss_storage.read_external_skill",
        return_value="Use {{ secret }} as literal.",
    ):
        t = make_get_external_skill_procedure_tool({"a": ("ps-1", "11")})
        msg = await t.ainvoke({"skill_name": "a"})
    assert "{{ secret }}" in msg


def test_tool_has_canonical_name():
    t = make_get_external_skill_procedure_tool({})
    assert t.name == GET_EXTERNAL_SKILL_PROCEDURE_NAME == "get_external_skill_procedure"
