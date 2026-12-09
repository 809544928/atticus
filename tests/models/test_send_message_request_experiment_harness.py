"""SendMessageRequest accepts experiment_harness fields."""

from __future__ import annotations

import pytest

from atticus.models.chat_schemas import SendMessageRequest


def test_experiment_harness_mode_generate_accepted():
    req = SendMessageRequest(
        question="hi",
        source="experiment_harness",
        experimentHarnessMode="generate",
    )
    assert req.experimentHarnessMode == "generate"


def test_experiment_harness_mode_edit_accepted():
    req = SendMessageRequest(
        question="hi",
        source="experiment_harness",
        experimentHarnessMode="edit",
    )
    assert req.experimentHarnessMode == "edit"


def test_experiment_snapshot_accepts_arbitrary_dict():
    req = SendMessageRequest(
        question="hi",
        source="experiment_harness",
        experimentSnapshot={"experiment_id": "exp1", "spec": {"datasource": "x"}},
    )
    assert req.experimentSnapshot == {"experiment_id": "exp1", "spec": {"datasource": "x"}}


def test_experiment_harness_mode_rejects_invalid():
    with pytest.raises(ValueError):
        SendMessageRequest(
            question="hi",
            source="experiment_harness",
            experimentHarnessMode="bogus",  # type: ignore[arg-type]
        )
