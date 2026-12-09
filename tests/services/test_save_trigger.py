"""Tests for agent_config_routes._compute_skill_verify_targets。

确保 save 时根据 diff 正确决定哪些 (item_id, sha) 需要重投 LLM 校验。
"""

from __future__ import annotations

from atticus.api.agent.agent_config_routes import (
    _compute_skill_verify_targets,
    _extract_mcp_name_set,
)


def _skill(item_id: str, sha: str, status: str = "verified") -> dict:
    return {
        "item_id": item_id,
        "commit_sha": sha,
        "name": item_id,
        "verification_status": status,
    }


# ---------------------------------------------------------------------------
# _extract_mcp_name_set
# ---------------------------------------------------------------------------


def test_extract_mcp_name_set_trims_and_drops_empty():
    raw = [
        {"name": "  server_a  "},
        {"name": ""},
        {"no_name_field": True},
        "not-a-dict",
    ]
    assert _extract_mcp_name_set(raw) == {"server_a"}


# ---------------------------------------------------------------------------
# _compute_skill_verify_targets ─ create 场景（old=None）
# ---------------------------------------------------------------------------


def test_create_schedules_all_skills():
    """create 路径：old_skills=None ⇒ 全部视作新增，全部重校。"""
    new_skills = [_skill("a", "sha1"), _skill("b", "sha2")]
    targets = _compute_skill_verify_targets(
        new_skills=new_skills,
        old_skills=None,
        old_mcp_names=set(),
        new_mcp_names={"server_a"},
    )
    assert sorted(targets) == [("a", "sha1"), ("b", "sha2")]
    assert all(s["verification_status"] == "verifying" for s in new_skills)


# ---------------------------------------------------------------------------
# update 场景：只看 skill diff
# ---------------------------------------------------------------------------


def test_update_new_skill_added_schedule_only_new():
    old = [_skill("a", "sha1")]
    new = [_skill("a", "sha1"), _skill("b", "sha2")]
    targets = _compute_skill_verify_targets(
        new_skills=new,
        old_skills=old,
        old_mcp_names={"server_a"},
        new_mcp_names={"server_a"},
    )
    assert targets == [("b", "sha2")]
    assert new[0]["verification_status"] == "verified"
    assert new[1]["verification_status"] == "verifying"


def test_update_same_skills_no_mcp_change_no_schedule():
    old = [_skill("a", "sha1")]
    new = [_skill("a", "sha1")]
    targets = _compute_skill_verify_targets(
        new_skills=new,
        old_skills=old,
        old_mcp_names={"server_a"},
        new_mcp_names={"server_a"},
    )
    assert targets == []
    assert new[0]["verification_status"] == "verified"


def test_update_sha_changed_schedule_only_changed():
    old = [_skill("a", "old_sha"), _skill("b", "sha_b")]
    new = [_skill("a", "new_sha"), _skill("b", "sha_b")]
    targets = _compute_skill_verify_targets(
        new_skills=new,
        old_skills=old,
        old_mcp_names={"server_a"},
        new_mcp_names={"server_a"},
    )
    assert targets == [("a", "new_sha")]


# ---------------------------------------------------------------------------
# update 场景：mcp_servers 集合变化
# ---------------------------------------------------------------------------


def test_update_mcp_set_changed_schedules_all_skills():
    """mcp_servers name 集合改变 → 即便 skill 都没动，也要全部重校。"""
    old = [_skill("a", "sha1"), _skill("b", "sha2")]
    new = [_skill("a", "sha1"), _skill("b", "sha2")]
    targets = _compute_skill_verify_targets(
        new_skills=new,
        old_skills=old,
        old_mcp_names={"server_a"},
        new_mcp_names={"server_a", "server_b"},
    )
    assert sorted(targets) == [("a", "sha1"), ("b", "sha2")]
    assert all(s["verification_status"] == "verifying" for s in new)


def test_update_only_agent_name_changed_no_schedule():
    """什么都没动（mcp_set 不变 + skill 不变） → 一次都不调度。"""
    old = [_skill("a", "sha1")]
    new = [_skill("a", "sha1")]
    targets = _compute_skill_verify_targets(
        new_skills=new,
        old_skills=old,
        old_mcp_names=set(),
        new_mcp_names=set(),
    )
    assert targets == []


# ---------------------------------------------------------------------------
# 兜底：verifying 中间态借机重投
# ---------------------------------------------------------------------------


def test_stale_verifying_status_gets_rescheduled():
    """既有条目本身就是 verifying（上轮没跑完）→ 即使 sha 未变也重投。"""
    old = [_skill("a", "sha1", status="verifying")]
    new = [_skill("a", "sha1", status="verifying")]
    targets = _compute_skill_verify_targets(
        new_skills=new,
        old_skills=old,
        old_mcp_names=set(),
        new_mcp_names=set(),
    )
    assert targets == [("a", "sha1")]
