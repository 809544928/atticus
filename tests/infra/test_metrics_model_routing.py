"""Tests for the model-routing metric emitter and llm error classification."""

from __future__ import annotations

import pytest

from atticus.infra import llm
from atticus.infra.metrics import model_routing


class _Captured:
    def __init__(self) -> None:
        self.points: list = []


@pytest.fixture
def captured(monkeypatch):
    cap = _Captured()

    class _Writer:
        def emit(self, point):
            cap.points.append(point)

    monkeypatch.setattr(model_routing, "get_influx_writer", lambda: _Writer())
    return cap


def test_emit_success_point(captured):
    model_routing.emit(
        model="gpt-5.4",
        capacity_group="g",
        outcome="success",
        latency_ms=12.5,
        health=0.97,
    )
    assert len(captured.points) == 1
    p = captured.points[0]
    assert p.tags["model"] == "gpt-5.4"
    assert p.tags["outcome"] == "success"
    assert p.fields["health"] == 0.97
    assert p.fields["latency_ms"] == 12.5


def test_emit_invalid_outcome_dropped(captured):
    model_routing.emit(model="m", capacity_group="g", outcome="bogus")
    assert captured.points == []


def test_emit_never_raises(monkeypatch):
    def _boom():
        raise RuntimeError("influx down")

    monkeypatch.setattr(model_routing, "get_influx_writer", _boom)
    # must not propagate
    model_routing.emit(model="m", capacity_group="g", outcome="success")


# --------------------------------------------------------------------------- #
# error classification                                                         #
# --------------------------------------------------------------------------- #


class _StatusError(Exception):
    def __init__(self, status_code):
        super().__init__(f"status {status_code}")
        self.status_code = status_code


@pytest.mark.parametrize(
    "exc,expected",
    [
        (_StatusError(429), "reject"),
        (Exception("Rate limit exceeded"), "reject"),
        (_StatusError(503), "retryable"),
        (TimeoutError("timed out"), "retryable"),
        (Exception("connection error"), "retryable"),
        (ValueError("bad schema"), "fatal"),
        (_StatusError(400), "fatal"),
    ],
)
def test_classify_call_outcome(exc, expected):
    assert llm._classify_call_outcome(exc) == expected
