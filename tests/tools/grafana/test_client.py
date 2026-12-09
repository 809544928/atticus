"""Tests for Grafana client variable substitution and URL parsing."""

from __future__ import annotations

import pytest

from atticus.tools.grafana.client import (
    GrafanaClient,
    _builtin_grafana_vars,
    _estimate_interval,
    _parse_relative_seconds,
    _substitute_target_vars,
    _substitute_vars,
    parse_dashboard_url,
)


# ---------------------------------------------------------------------------
# parse_dashboard_url
# ---------------------------------------------------------------------------

class TestParseDashboardUrl:
    def test_basic_url(self):
        result = parse_dashboard_url(
            "https://grafana.example.com/d/abc123/my-dashboard?orgId=2&from=now-6h&to=now"
        )
        assert result["uid"] == "abc123"
        assert result["org_id"] == "2"
        assert result["time_from"] == "now-6h"
        assert result["time_to"] == "now"
        assert result["variables"] == {}

    def test_extracts_var_params(self):
        url = (
            "https://grafana.example.com/d/abc123/dash"
            "?orgId=1&var-region=ap-southeast-5&var-instanceID=rm-123&from=now-2d&to=now"
        )
        result = parse_dashboard_url(url)
        assert result["variables"] == {
            "region": "ap-southeast-5",
            "instanceID": "rm-123",
        }

    @pytest.mark.parametrize("url,expected_vars", [
        (
            "https://g.com/d/uid1/x?var-a=1&var-b=hello",
            {"a": "1", "b": "hello"},
        ),
        (
            "https://g.com/d/uid1/x?orgId=1",
            {},
        ),
        (
            "https://g.com/d/uid1/x?var-cluster=prod&var-ns=default&var-cluster=staging",
            {"cluster": "prod", "ns": "default"},
        ),
    ])
    def test_variable_extraction(self, url, expected_vars):
        result = parse_dashboard_url(url)
        assert result["variables"] == expected_vars

    def test_defaults(self):
        result = parse_dashboard_url("https://g.com/d/uid1/dash")
        assert result["org_id"] == "1"
        assert result["time_from"] == "now-3h"
        assert result["time_to"] == "now"
        assert result["variables"] == {}

    def test_invalid_url_raises(self):
        with pytest.raises(ValueError, match="Cannot extract dashboard UID"):
            parse_dashboard_url("https://grafana.example.com/explore")


# ---------------------------------------------------------------------------
# _substitute_vars
# ---------------------------------------------------------------------------

class TestSubstituteVars:
    @pytest.mark.parametrize("text,var_map,expected", [
        (
            'metric{instanceId="$instanceID"}',
            {"instanceID": "rm-123"},
            'metric{instanceId="rm-123"}',
        ),
        (
            'metric{instanceId="${instanceID}", region="${region}"}',
            {"instanceID": "rm-123", "region": "ap-southeast-5"},
            'metric{instanceId="rm-123", region="ap-southeast-5"}',
        ),
        (
            "rate(metric[$__interval])",
            {"__interval": "1m"},
            "rate(metric[1m])",
        ),
        (
            'metric{a="$missing"}',
            {"other": "val"},
            'metric{a="$missing"}',
        ),
        (
            "no variables here",
            {"foo": "bar"},
            "no variables here",
        ),
    ])
    def test_substitution(self, text, var_map, expected):
        assert _substitute_vars(text, var_map) == expected

    def test_empty_var_map(self):
        text = 'metric{a="$foo"}'
        assert _substitute_vars(text, {}) == text


# ---------------------------------------------------------------------------
# _substitute_target_vars
# ---------------------------------------------------------------------------

class TestSubstituteTargetVars:
    def test_substitutes_expr(self):
        target = {
            "refId": "A",
            "expr": 'aliyun_rds_CpuUsage{instanceId="$instanceID"}',
            "legendFormat": "CPU - $instanceID",
        }
        var_map = {"instanceID": "rm-abc"}
        result = _substitute_target_vars(target, var_map)
        assert result["expr"] == 'aliyun_rds_CpuUsage{instanceId="rm-abc"}'
        assert result["legendFormat"] == "CPU - rm-abc"
        assert result["refId"] == "A"

    def test_does_not_modify_non_string_fields(self):
        target = {"refId": "A", "expr": "$foo", "hide": False, "step": 60}
        result = _substitute_target_vars(target, {"foo": "bar"})
        assert result["expr"] == "bar"
        assert result["hide"] is False
        assert result["step"] == 60


# ---------------------------------------------------------------------------
# _parse_relative_seconds / _estimate_interval
# ---------------------------------------------------------------------------

class TestTimeHelpers:
    @pytest.mark.parametrize("time_from,time_to,expected", [
        ("now-1h", "now", 3600),
        ("now-2d", "now", 172800),
        ("now-30m", "now", 1800),
        ("now-7d", "now", 604800),
        ("now", "now", 0),
    ])
    def test_parse_relative_seconds(self, time_from, time_to, expected):
        assert _parse_relative_seconds(time_from, time_to) == expected

    @pytest.mark.parametrize("time_from,time_to,expected", [
        ("now-30m", "now", "15s"),
        ("now-1h", "now", "15s"),
        ("now-6h", "now", "1m"),
        ("now-1d", "now", "2m"),
        ("now-2d", "now", "5m"),
        ("now-30d", "now", "15m"),
    ])
    def test_estimate_interval(self, time_from, time_to, expected):
        assert _estimate_interval(time_from, time_to) == expected


# ---------------------------------------------------------------------------
# _builtin_grafana_vars
# ---------------------------------------------------------------------------

class TestBuiltinGrafanaVars:
    def test_contains_expected_keys(self):
        result = _builtin_grafana_vars("now-2d", "now", "5m")
        assert result["__interval"] == "5m"
        assert result["__rate_interval"] == "5m"
        assert result["__range_s"] == "172800"
        assert "__range" in result
        assert "__range_ms" in result
        assert "__interval_ms" in result


# ---------------------------------------------------------------------------
# GrafanaClient._build_variable_map
# ---------------------------------------------------------------------------

class TestBuildVariableMap:
    def test_dashboard_templating_only(self):
        dashboard_json = {
            "dashboard": {
                "templating": {
                    "list": [
                        {"name": "region", "current": {"value": "us-east-1"}},
                        {"name": "cluster", "current": {"value": "prod"}},
                    ]
                }
            }
        }
        result = GrafanaClient._build_variable_map(dashboard_json)
        assert result == {"region": "us-east-1", "cluster": "prod"}

    def test_url_variables_override_dashboard(self):
        dashboard_json = {
            "dashboard": {
                "templating": {
                    "list": [
                        {"name": "region", "current": {"value": "us-east-1"}},
                        {"name": "cluster", "current": {"value": "prod"}},
                    ]
                }
            }
        }
        url_vars = {"region": "ap-southeast-5"}
        result = GrafanaClient._build_variable_map(dashboard_json, url_vars)
        assert result["region"] == "ap-southeast-5"
        assert result["cluster"] == "prod"

    def test_url_variables_only(self):
        result = GrafanaClient._build_variable_map(None, {"foo": "bar"})
        assert result == {"foo": "bar"}

    def test_empty(self):
        result = GrafanaClient._build_variable_map(None)
        assert result == {}

    def test_list_value_takes_first(self):
        dashboard_json = {
            "dashboard": {
                "templating": {
                    "list": [
                        {"name": "ns", "current": {"value": ["kube-system", "default"]}},
                    ]
                }
            }
        }
        result = GrafanaClient._build_variable_map(dashboard_json)
        assert result["ns"] == "kube-system"
