"""Scenario-layer routing: inspection candidate resolution + alert pool detection."""

from __future__ import annotations

import json

import pytest

from atticus.infra import model_router as mr
from atticus.services import inspection_model_options as imo


def _set_pools(monkeypatch, mapping: dict):
    monkeypatch.setattr(mr.dynamic_settings, "llm_model_pools", json.dumps(mapping), raising=False)


def _set_inspection_options(monkeypatch, cfg: dict):
    monkeypatch.setattr(
        imo,
        "get_config_value",
        lambda key: json.dumps(cfg) if key == "inspection_model_options" else None,
    )


def test_no_default_pool_returns_none(monkeypatch):
    _set_inspection_options(monkeypatch, {"default": ["a"]})
    assert imo.get_inspection_default_pool() is None


def test_default_pool_name_resolved(monkeypatch):
    # The chosen model stays the primary; defaultPool is only the fallback source.
    _set_inspection_options(monkeypatch, {"defaultPool": "pool1"})
    assert imo.get_inspection_default_pool() == "pool1"


def test_default_pool_whitespace_stripped(monkeypatch):
    _set_inspection_options(monkeypatch, {"defaultPool": "  pool1  "})
    assert imo.get_inspection_default_pool() == "pool1"


@pytest.mark.parametrize(
    "value,is_pool",
    [("alert_main", True), ("gpt-5.4", False), ("", False)],
)
def test_alert_value_pool_detection(monkeypatch, value, is_pool):
    """Alert routing reuses model_router.get_pool to decide pool vs single model."""
    _set_pools(monkeypatch, {"alert_main": {"models": ["gpt-5.4", "ops-4.6"]}})
    assert (mr.get_pool(value) is not None) is is_pool
