"""Tests for the multi-vendor routing dashboard read service.

Parses Influx-style ``GROUP BY`` responses for summary / timeseries and verifies
fail-safe behaviour (queries raising → empty payloads, never raises).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest

from atticus.services import model_routing_read_service as svc

_START = datetime(2026, 6, 26, 0, 0, 0, tzinfo=timezone.utc)
_END = _START + timedelta(hours=2)


def _series(tags: dict, columns: list[str], values: list[list]) -> dict:
    return {"tags": tags, "columns": columns, "values": values}


def _influx(series: list[dict]) -> dict:
    return {"results": [{"series": series}]}


# ─────────────────────────── summary ────────────────────────────


@pytest.mark.asyncio
async def test_get_routing_summary_aggregates_models_and_groups():
    count_resp = _influx(
        [
            _series(
                {"model": "m1", "capacity_group": "g1", "outcome": "success"},
                ["time", "c"],
                [["t", 8]],
            ),
            _series(
                {"model": "m1", "capacity_group": "g1", "outcome": "reject"},
                ["time", "c"],
                [["t", 2]],
            ),
            _series(
                {"model": "m2", "capacity_group": "g1", "outcome": "failure"},
                ["time", "c"],
                [["t", 5]],
            ),
        ]
    )

    with patch.object(svc, "_query", new=AsyncMock(return_value=count_resp)):
        out = await svc.get_routing_summary(_START, _END)

    models = {m["model"]: m for m in out["models"]}
    assert models["m1"]["total"] == 10
    assert models["m1"]["success"] == 8
    assert models["m1"]["reject"] == 2
    assert models["m1"]["success_rate"] == 80.0
    assert models["m1"]["reject_rate"] == 20.0
    assert "avg_latency_ms" not in models["m1"]
    assert models["m2"]["failure"] == 5

    groups = {g["capacity_group"]: g for g in out["groups"]}
    assert groups["g1"]["total"] == 15
    assert groups["g1"]["success"] == 8
    assert groups["g1"]["failure"] == 5
    assert groups["g1"]["reject"] == 2

    assert out["models"][0]["model"] == "m1"


@pytest.mark.asyncio
async def test_get_routing_summary_failsafe_on_error():
    with patch.object(svc, "_query", new=AsyncMock(side_effect=RuntimeError("influx down"))):
        out = await svc.get_routing_summary(_START, _END)
    assert out == {"models": [], "groups": []}


# ─────────────────────────── timeseries ────────────────────────────


@pytest.mark.asyncio
async def test_get_routing_timeseries_builds_per_model_points_with_rpm():
    count_resp = _influx(
        [
            _series(
                {"model": "m1", "outcome": "success"},
                ["time", "c"],
                [["2026-06-26T00:00:00Z", 9], ["2026-06-26T01:00:00Z", 4]],
            ),
            _series(
                {"model": "m1", "outcome": "reject"},
                ["time", "c"],
                [["2026-06-26T00:00:00Z", 1], ["2026-06-26T01:00:00Z", 0]],
            ),
        ]
    )

    with patch.object(svc, "_query", new=AsyncMock(return_value=count_resp)):
        out = await svc.get_routing_timeseries(_START, _END)

    assert out["interval_s"] > 0
    assert len(out["series"]) == 1
    s = out["series"][0]
    assert s["model"] == "m1"
    p0, p1 = s["points"]
    assert p0["calls"] == 10
    assert p0["success_rate"] == 90.0
    assert p0["reject_rate"] == 10.0
    assert "avg_latency_ms" not in p0

    # RPM = calls * 60 / interval_s
    interval = out["interval_s"]
    assert p0["rpm"] == pytest.approx(10 * 60 / interval, rel=0.01)

    assert p1["calls"] == 4
    assert p1["success_rate"] == 100.0


@pytest.mark.asyncio
async def test_get_routing_timeseries_failsafe_on_error():
    with patch.object(svc, "_query", new=AsyncMock(side_effect=RuntimeError("influx down"))):
        out = await svc.get_routing_timeseries(_START, _END)
    assert out["series"] == []
    assert out["interval_s"] > 0


@pytest.mark.parametrize(
    "span_hours,expected_max_points",
    [(1, 300), (24, 300), (24 * 30, 300)],
)
def test_auto_interval_keeps_point_count_bounded(span_hours, expected_max_points):
    start = _START
    end = _START + timedelta(hours=span_hours)
    interval = svc._auto_interval_s(start, end)
    points = (end - start).total_seconds() / interval
    assert points <= expected_max_points
