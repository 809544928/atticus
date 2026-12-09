"""Verify experiment_harness.md is registered on the skill path table."""

from __future__ import annotations

from pathlib import Path

from atticus.agents.prompt_template.skills.registry import EXPERIMENT_HARNESS_SKILL_PATH


def test_experiment_harness_skill_file_exists():
    p = Path(EXPERIMENT_HARNESS_SKILL_PATH)
    assert p.is_file(), f"expected experiment_harness.md at {p}"
    text = p.read_text(encoding="utf-8")
    assert "EXPERIMENT_PATCH" in text
    assert "Phase 1" in text or "Phase 1 ·" in text or "Phase 1·" in text
