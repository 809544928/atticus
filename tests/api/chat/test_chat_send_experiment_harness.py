"""Verify chat.send routes experiment_harness source into ctx['experiment_harness_*']."""

from __future__ import annotations

from unittest.mock import MagicMock

from atticus.api.chat.chat import build_extra_context_for_log_source


def test_experiment_harness_extra_context_includes_mode_snapshot_and_cookie():
    fake_request = MagicMock()
    fake_request.headers = {"cookie": "sid=abc"}
    fake_req = MagicMock(
        experimentHarnessMode="generate",
        experimentSnapshot={"experiment_id": "exp1", "spec": {"datasource": "ds"}},
    )

    ctx = build_extra_context_for_log_source(
        log_source="experiment_harness",
        req=fake_req,
        request=fake_request,
    )

    assert ctx["experiment_harness_mode"] == "generate"
    assert ctx["experiment_snapshot"]["experiment_id"] == "exp1"
    assert ctx["upstream_cookie"] == "sid=abc"


def test_experiment_harness_extra_context_omits_unset_fields():
    fake_request = MagicMock()
    fake_request.headers = {}
    fake_req = MagicMock(
        experimentHarnessMode=None,
        experimentSnapshot=None,
    )
    ctx = build_extra_context_for_log_source(
        log_source="experiment_harness",
        req=fake_req,
        request=fake_request,
    )
    assert ctx == {}
