"""Tests for trace lifecycle / recovery Influx metrics."""

from unittest.mock import MagicMock, patch

from atticus.infra.influx_writer import InfluxPoint
from atticus.infra.metrics import trace_lifecycle as metrics


def test_emit_agent_concurrency_snapshot_writes_one_point_per_agent():
    emitted: list[InfluxPoint] = []
    writer = MagicMock()
    writer.emit.side_effect = emitted.append

    snapshot = [
        {"agentName": "default", "running": 3, "limit": 5},
        {"agentName": "alert_xxx", "running": 0, "limit": 10},
    ]

    with patch.object(metrics, "get_influx_writer", return_value=writer):
        metrics.emit_agent_concurrency_snapshot(snapshot)

    assert [p.measurement for p in emitted] == [
        "atticus_agent_concurrency",
        "atticus_agent_concurrency",
    ]
    assert emitted[0].tags == {"agent_name": "default"}
    assert emitted[0].fields == {"running": 3, "limit": 5, "usage_ratio": 0.6}
    assert emitted[1].tags == {"agent_name": "alert_xxx"}
    assert emitted[1].fields == {"running": 0, "limit": 10, "usage_ratio": 0.0}


def test_emit_trace_recovery_results_aggregates_by_agent_source_reason_action():
    emitted: list[InfluxPoint] = []
    writer = MagicMock()
    writer.emit.side_effect = emitted.append

    events = [
        {
            "agent_name": "default",
            "source": "alert_analysis",
            "reason": "pod_dead",
            "action": "retry",
        },
        {
            "agent_name": "default",
            "source": "alert_analysis",
            "reason": "pod_dead",
            "action": "retry",
        },
        {
            "agent_name": "default",
            "source": "inspection",
            "reason": "score_timeout",
            "action": "fail_no_retry",
        },
    ]

    with patch.object(metrics, "get_influx_writer", return_value=writer):
        metrics.emit_trace_recovery_results(events)

    points = sorted(
        emitted,
        key=lambda p: (
            p.tags["agent_name"],
            p.tags["source"],
            p.tags["reason"],
            p.tags["action"],
        ),
    )
    assert len(points) == 2
    assert points[0].measurement == "atticus_trace_recovery"
    assert points[0].tags == {
        "agent_name": "default",
        "source": "alert_analysis",
        "reason": "pod_dead",
        "action": "retry",
    }
    assert points[0].fields == {"count": 2}
    assert points[1].tags == {
        "agent_name": "default",
        "source": "inspection",
        "reason": "score_timeout",
        "action": "fail_no_retry",
    }
    assert points[1].fields == {"count": 1}
