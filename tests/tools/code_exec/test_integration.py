"""Integration tests - verify code_exec triggers in real agent scenarios."""

import pytest
from unittest.mock import patch

from langchain_core.tools import StructuredTool

from atticus.tools.code_exec.server import code_exec


@pytest.fixture
def code_exec_tool():
    """Create code_exec as a LangChain tool."""
    return StructuredTool.from_function(
        name="code_exec",
        description="Execute Python code snippet and return stdout.",
        func=code_exec,
    )


class TestCodeExecIntegration:
    """Test that code_exec is available and triggered in agent scenarios."""

    def test_tool_available(self, code_exec_tool):
        """Verify code_exec tool is created correctly."""
        assert code_exec_tool.name == "code_exec"

    def test_timeseries_aggregation_scenario(self, code_exec_tool):
        """Simulate AIops scenario: aggregate Grafana timeseries data."""
        # Simulate what agent would generate for timeseries aggregation
        grafana_data = """
import json
import statistics

# Raw panel data from grafana_query_panel
data = {
    "series": [
        {"name": "requests_total", "points": [[1773072000000, 1000], [1773158400000, 1500], [1773244800000, 1200]]}
    ]
}

points = data["series"][0]["points"]
values = [v for ts, v in points]

print(json.dumps({
    "total": sum(values),
    "avg": statistics.mean(values),
    "min": min(values),
    "max": max(values),
}))
"""
        result = code_exec_tool.invoke({"code": grafana_data})
        assert "3700" in result  # total
        assert "1233" in result  # avg (approx)

    def test_wow_calculation_scenario(self, code_exec_tool):
        """Simulate AIops scenario: week-over-week comparison."""
        wow_code = """
last_week_total = 10000
this_week_total = 12500

change = (this_week_total - last_week_total) / last_week_total * 100
print(f"WoW change: {change:+.1f}%")
"""
        result = code_exec_tool.invoke({"code": wow_code})
        assert "+25.0%" in result

    def test_epoch_conversion_scenario(self, code_exec_tool):
        """Simulate AIops scenario: convert epoch timestamps."""
        epoch_code = """
import datetime

timestamps = [1773072000000, 1773158400000, 1773244800000]

for ts in timestamps:
    dt = datetime.datetime.fromtimestamp(ts / 1000, tz=datetime.timezone.utc)
    print(dt.strftime("%Y-%m-%d %H:%M UTC"))
"""
        result = code_exec_tool.invoke({"code": epoch_code})
        assert "2026" in result
        assert "UTC" in result

    def test_anomaly_detection_scenario(self, code_exec_tool):
        """Simulate AIops scenario: find values exceeding threshold."""
        anomaly_code = """
# Find values exceeding a fixed threshold
values = [100, 102, 98, 101, 99, 103, 500, 450]
threshold = 200

anomalies = [(i, v) for i, v in enumerate(values) if v > threshold]
print(f"Values above {threshold}: {anomalies}")
print(f"Count: {len(anomalies)}")
"""
        result = code_exec_tool.invoke({"code": anomaly_code})
        # Should detect 500 and 450 as above threshold
        assert "500" in result
        assert "450" in result
        assert "Count: 2" in result
