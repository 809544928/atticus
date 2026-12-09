"""Tests for loader.get_external_skill_specs_for_agent fail-closed filter.

LLM 异步校验上线后，loader 仅把 ``verification_status == "verified"`` 的条目放进
registry；verifying / rejected 状态对 LLM 完全不可见。缺省值视为 verified
（兼容历史数据）。
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from atticus.agents.external_skills.loader import get_external_skill_specs_for_agent


def _biz_config(skills: list[dict]):
    cfg = MagicMock()
    cfg.external_skills = skills
    cfg.agent_name = "demo-agent"
    return cfg


def _patch_store_returning(versions: list[dict]):
    store = MagicMock()
    store.get_versions_by_refs = AsyncMock(return_value=versions)
    return patch(
        "atticus.infra.external_skill_store.get_external_skill_store",
        return_value=store,
    )


@pytest.mark.asyncio
async def test_verified_skill_passes_filter():
    with _patch_store_returning([]):
        specs = await get_external_skill_specs_for_agent(
            _biz_config(
                [
                    {
                        "item_id": "ps-1",
                        "commit_sha": "sha1",
                        "name": "demo",
                        "description": "",
                        "verification_status": "verified",
                    }
                ]
            )
        )
    assert [s.name for s in specs] == ["demo"]


@pytest.mark.asyncio
async def test_missing_verification_status_treated_as_verified():
    """缺省值视同 verified（Q1a 兼容历史数据，无需写迁移脚本）。"""
    with _patch_store_returning([]):
        specs = await get_external_skill_specs_for_agent(
            _biz_config(
                [
                    {
                        "item_id": "ps-1",
                        "commit_sha": "sha1",
                        "name": "legacy",
                        "description": "",
                    }
                ]
            )
        )
    assert [s.name for s in specs] == ["legacy"]


@pytest.mark.asyncio
async def test_verifying_skill_is_filtered_out():
    with _patch_store_returning([]):
        specs = await get_external_skill_specs_for_agent(
            _biz_config(
                [
                    {
                        "item_id": "ps-1",
                        "commit_sha": "sha1",
                        "name": "demo",
                        "description": "",
                        "verification_status": "verifying",
                    }
                ]
            )
        )
    assert specs == []


@pytest.mark.asyncio
async def test_rejected_skill_is_filtered_out():
    with _patch_store_returning([]):
        specs = await get_external_skill_specs_for_agent(
            _biz_config(
                [
                    {
                        "item_id": "ps-1",
                        "commit_sha": "sha1",
                        "name": "demo",
                        "description": "",
                        "verification_status": "rejected",
                    }
                ]
            )
        )
    assert specs == []


@pytest.mark.asyncio
async def test_mixed_status_only_verified_passes():
    with _patch_store_returning([]):
        specs = await get_external_skill_specs_for_agent(
            _biz_config(
                [
                    {
                        "item_id": "ps-1",
                        "commit_sha": "sha1",
                        "name": "ok",
                        "description": "",
                        "verification_status": "verified",
                    },
                    {
                        "item_id": "ps-2",
                        "commit_sha": "sha2",
                        "name": "pending",
                        "description": "",
                        "verification_status": "verifying",
                    },
                    {
                        "item_id": "ps-3",
                        "commit_sha": "sha3",
                        "name": "bad",
                        "description": "",
                        "verification_status": "rejected",
                    },
                ]
            )
        )
    assert [s.name for s in specs] == ["ok"]
