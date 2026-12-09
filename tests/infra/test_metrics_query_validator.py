"""Tests for ``atticus.infra.metrics.query_validator.emit_validation_event``.

The invariants:

- Emits exactly one point per call.
- Tags are fixed, low-cardinality.
- Bad inputs must not propagate — the function never raises.
- A writer failure (``emit`` throws) must not propagate either.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from atticus.infra.influx_writer import InfluxPoint
from atticus.infra.metrics.base import MEASUREMENT_QUERY_VALIDATOR
from atticus.infra.metrics.query_validator import emit_validation_event


def _capture_points():
    """Patch the writer to collect emitted points."""
    collected: list[InfluxPoint] = []
    fake_writer = MagicMock()
    fake_writer.emit = MagicMock(side_effect=lambda p: collected.append(p))
    ctx = patch(
        "atticus.infra.metrics.query_validator.get_influx_writer",
        return_value=fake_writer,
    )
    return ctx, collected, fake_writer


class TestPassedEvent:
    def test_emits_passed_tags(self):
        ctx, points, _ = _capture_points()
        with ctx:
            emit_validation_event(
                db_type="ClickHouse",
                passed=True,
                datasource_name="ops_ch",
            )
        assert len(points) == 1
        p = points[0]
        assert p.measurement == MEASUREMENT_QUERY_VALIDATOR
        assert p.tags["event"] == "passed"
        assert p.tags["db_type"] == "ClickHouse"
        assert p.tags["layer"] == "none"
        assert p.tags["agent_name"] == "unknown"

    def test_passed_fields(self):
        ctx, points, _ = _capture_points()
        with ctx:
            emit_validation_event(
                db_type="mysql",
                passed=True,
                datasource_name="ops_mysql",
            )
        fields = points[0].fields
        assert fields["count"] == 1
        assert fields["error_count"] == 0
        assert fields["first_error"] == ""
        assert fields["has_corrected_query"] == 0
        assert fields["datasource_name"] == "ops_mysql"


class TestRejectedEvent:
    def test_emits_rejected_tags_and_layer(self):
        ctx, points, _ = _capture_points()
        with ctx:
            emit_validation_event(
                db_type="mysql",
                passed=False,
                layer="heuristic",
                errors=["ILIKE not supported", "missing LIMIT"],
                corrected_query="SELECT * FROM u WHERE name LIKE 'a%' LIMIT 50",
                datasource_name="ops_mysql",
            )
        assert len(points) == 1
        p = points[0]
        assert p.tags["event"] == "rejected"
        assert p.tags["layer"] == "heuristic"

    def test_rejected_fields_capture_first_error_and_autocorrect_flag(self):
        ctx, points, _ = _capture_points()
        with ctx:
            emit_validation_event(
                db_type="mysql",
                passed=False,
                layer="heuristic",
                errors=["ILIKE not supported", "missing LIMIT"],
                corrected_query="SELECT 1 LIMIT 50",
            )
        fields = points[0].fields
        assert fields["error_count"] == 2
        assert "ILIKE" in fields["first_error"]
        assert fields["has_corrected_query"] == 1

    def test_rejected_without_layer_tags_as_unknown(self):
        ctx, points, _ = _capture_points()
        with ctx:
            emit_validation_event(
                db_type="mysql",
                passed=False,
                layer=None,
                errors=["boom"],
            )
        assert points[0].tags["layer"] == "unknown"


class TestSanitization:
    def test_truncates_long_first_error(self):
        ctx, points, _ = _capture_points()
        long_err = "x" * 500
        with ctx:
            emit_validation_event(
                db_type="mysql",
                passed=False,
                layer="heuristic",
                errors=[long_err],
            )
        first = points[0].fields["first_error"]
        assert len(first) <= 200
        assert first.endswith("...")

    def test_replaces_newlines_in_first_error(self):
        ctx, points, _ = _capture_points()
        with ctx:
            emit_validation_event(
                db_type="mysql",
                passed=False,
                layer="heuristic",
                errors=["line1\nline2\rline3"],
            )
        first = points[0].fields["first_error"]
        assert "\n" not in first
        assert "\r" not in first
        assert "line1 line2 line3" == first

    def test_empty_db_type_defaults_to_unknown(self):
        ctx, points, _ = _capture_points()
        with ctx:
            emit_validation_event(db_type="", passed=True)
        assert points[0].tags["db_type"] == "unknown"

    def test_none_errors_and_no_datasource_name(self):
        ctx, points, _ = _capture_points()
        with ctx:
            emit_validation_event(db_type="mysql", passed=True, errors=None)
        fields = points[0].fields
        assert fields["error_count"] == 0
        assert fields["first_error"] == ""
        assert fields["datasource_name"] == ""


class TestAgentNameResolution:
    def test_explicit_agent_name_wins(self):
        ctx, points, _ = _capture_points()
        with ctx:
            emit_validation_event(db_type="mysql", passed=True, agent_name="inspection_agent")
        assert points[0].tags["agent_name"] == "inspection_agent"

    def test_falls_back_to_request_context(self):
        ctx, points, _ = _capture_points()
        fake_ctx = MagicMock()
        fake_ctx.agent_name = "main_coordinator"
        with (
            ctx,
            patch(
                "atticus.infra.metrics.query_validator.get_request_context",
                return_value=fake_ctx,
            ),
        ):
            emit_validation_event(db_type="mysql", passed=True)
        assert points[0].tags["agent_name"] == "main_coordinator"

    def test_unknown_when_no_context(self):
        ctx, points, _ = _capture_points()
        with (
            ctx,
            patch(
                "atticus.infra.metrics.query_validator.get_request_context",
                return_value=None,
            ),
        ):
            emit_validation_event(db_type="mysql", passed=True)
        assert points[0].tags["agent_name"] == "unknown"

    def test_context_lookup_error_falls_back_to_unknown(self):
        ctx, points, _ = _capture_points()
        with (
            ctx,
            patch(
                "atticus.infra.metrics.query_validator.get_request_context",
                side_effect=RuntimeError("boom"),
            ),
        ):
            emit_validation_event(db_type="mysql", passed=True)
        assert points[0].tags["agent_name"] == "unknown"


class TestNeverRaises:
    def test_writer_emit_exception_is_swallowed(self):
        fake_writer = MagicMock()
        fake_writer.emit = MagicMock(side_effect=RuntimeError("downstream dead"))
        with patch(
            "atticus.infra.metrics.query_validator.get_influx_writer",
            return_value=fake_writer,
        ):
            emit_validation_event(db_type="mysql", passed=True)

    def test_get_writer_exception_is_swallowed(self):
        with patch(
            "atticus.infra.metrics.query_validator.get_influx_writer",
            side_effect=RuntimeError("init failed"),
        ):
            emit_validation_event(db_type="mysql", passed=True)
