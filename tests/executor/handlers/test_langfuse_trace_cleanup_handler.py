"""Tests for langfuse_trace_cleanup_handler.sanitise_params.

The parameter sanitiser is the trust boundary between YJob Admin's free-form
JSON and the deletion service. We test:
- defaults applied when params absent / wrong type
- retention_days < 30 clamped up to 30 (safety floor)
- batch_size clamped to [1, 100]
- max_delete_per_run clamped up to batch_size
- interval_seconds clamped to [0, 60]
"""

from __future__ import annotations

import pytest

from atticus.executor.handlers.langfuse_trace_cleanup_handler import sanitise_params


def test_empty_dict_returns_defaults():
    retention, batch, max_per_run, interval = sanitise_params({})
    assert (retention, batch, max_per_run, interval) == (60, 50, 5000, 1.0)


@pytest.mark.parametrize(
    "raw,expected",
    [
        ({"retention_days": 30}, 30),
        ({"retention_days": 90}, 90),
        ({"retention_days": 7}, 30),  # below floor -> clamped up
        ({"retention_days": 0}, 30),
        ({"retention_days": -10}, 30),
        ({"retention_days": "bad"}, 60),  # garbage -> default 60
        ({"retention_days": None}, 60),
    ],
)
def test_retention_days_floor(raw, expected):
    retention, *_ = sanitise_params(raw)
    assert retention == expected


@pytest.mark.parametrize(
    "raw,expected",
    [
        ({"batch_size": 50}, 50),
        ({"batch_size": 1}, 1),
        ({"batch_size": 100}, 100),
        ({"batch_size": 0}, 1),  # below 1 -> clamped up
        ({"batch_size": 500}, 100),  # above 100 -> clamped down
        ({"batch_size": "x"}, 50),
    ],
)
def test_batch_size_clamp(raw, expected):
    _, batch, *_ = sanitise_params(raw)
    assert batch == expected


def test_max_delete_per_run_clamped_to_batch_size():
    # batch_size=50, max_delete_per_run=10 -> max bumped to 50
    _, batch, max_per_run, _ = sanitise_params(
        {"batch_size": 50, "max_delete_per_run": 10}
    )
    assert batch == 50
    assert max_per_run == 50


def test_max_delete_per_run_respects_larger_value():
    _, _, max_per_run, _ = sanitise_params(
        {"batch_size": 50, "max_delete_per_run": 1000}
    )
    assert max_per_run == 1000


def test_max_delete_per_run_garbage_falls_back_to_default():
    # default 5000 >= batch_size 50, no further bump
    _, _, max_per_run, _ = sanitise_params(
        {"batch_size": 50, "max_delete_per_run": "nope"}
    )
    assert max_per_run == 5000


@pytest.mark.parametrize(
    "raw,expected",
    [
        ({"interval_seconds": 1.0}, 1.0),
        ({"interval_seconds": 0}, 0.0),
        ({"interval_seconds": 60}, 60.0),
        ({"interval_seconds": -5}, 0.0),  # negative -> 0
        ({"interval_seconds": 999}, 60.0),  # above ceiling -> 60
        ({"interval_seconds": "junk"}, 1.0),
    ],
)
def test_interval_seconds_clamp(raw, expected):
    *_, interval = sanitise_params(raw)
    assert interval == expected
