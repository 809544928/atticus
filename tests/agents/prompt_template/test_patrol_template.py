"""Tests for ``patrol_template.jinja2``.

Renders the patrol template directly and asserts that:
- patrol-specific sections are present (Patrol Execution Protocol, Iron Rules, etc.)
- debug-specific language is absent ("incident diagnosis")
- shared sections (tools, datasources, skills) still render correctly
"""

from __future__ import annotations

from pathlib import Path

import pytest
from jinja2 import Environment, FileSystemLoader

TEMPLATE_DIR = Path("src/atticus/agents/prompt_template/templates")


@pytest.fixture
def render():
    env = Environment(
        loader=FileSystemLoader(str(TEMPLATE_DIR)),
        trim_blocks=True,
        lstrip_blocks=True,
    )
    env.filters["token_truncate"] = lambda s, *a, **kw: s
    template = env.get_template("patrol_template.jinja2")

    def _render(**extra):
        base = {
            "agent_name": "test_agent",
            "endpoint_name": "test",
            "endpoint_description": "unit test",
            "role_description": "testing",
            "version": "1.0",
            "region": "cn",
            "infra_stack": "python",
            "observability_stack": "langfuse",
            "deployment_platform": "k8s",
            "tools": [],
            "subagents": [],
            "skills": [],
            "mode": "coordinator",
            "domain_knowledge": "",
            "analysis_guidelines": "",
            "investigation_context": None,
            "include_events": False,
            "events": [],
            "event_time_window": "",
            "datasource_declarations": [],
        }
        base.update(extra)
        return template.render(**base)

    return _render


class TestPatrolIdentity:
    def test_identity_is_patrol(self, render):
        result = render()
        assert "SOP Patrol" in result

    def test_no_incident_diagnosis(self, render):
        result = render()
        assert "incident diagnosis" not in result


class TestPatrolExecutionProtocol:
    def test_iron_rules_present(self, render):
        result = render()
        assert "Iron Rules" in result
        assert "Checklist Tracking" in result
        assert "NO PREMATURE EXIT" in result
        assert "No Shortcut on Normal" in result
        assert "Evidence Before Verdict" in result

    def test_anti_escape_triggers_present(self, render):
        result = render()
        assert "Anti-Escape Triggers" in result

    def test_completion_gate_present(self, render):
        result = render()
        assert "Completion Gate" in result

    def test_non_negotiable_label(self, render):
        result = render()
        assert "NON-NEGOTIABLE" in result


class TestPatrolOutputFormat:
    def test_report_format_rule(self, render):
        result = render()
        assert "Report Format Rule" in result
        assert "SOP 指定的格式" in result

    def test_default_checklist_format(self, render):
        result = render()
        assert "Checklist" in result

    def test_write_report_required_with_investigation_context(self, render):
        result = render(investigation_context={"source": "inspection"})
        assert "write_report" in result

    def test_no_root_cause_format(self, render):
        """Patrol should NOT have debug-style root cause analysis format."""
        result = render()
        assert "根因分析" not in result
        assert "影响范围" not in result
        assert "时间线" not in result


class TestPatrolSafetyBoundaries:
    def test_no_investigation_context_section(self, render):
        """Patrol template should not have Investigation Context section."""
        result = render()
        assert "## Investigation Context" not in result

    def test_safety_boundaries_present(self, render):
        result = render()
        assert "Safety Boundaries" in result


class TestSharedSections:
    def test_tools_section(self, render):
        tools = [{"name": "apm_overview", "description": "APM overview"}]
        result = render(tools=tools)
        assert "apm_overview" in result

    def test_datasource_section(self, render):
        decls = [{
            "db_type": "influxdb",
            "dialect": "InfluxQL",
            "prompt_rules": "Use GROUP BY time()",
            "instances": [{"name": "metrics_db", "tables_summary": "cpu, memory"}],
        }]
        result = render(datasource_declarations=decls)
        assert "INFLUXDB" in result
        assert "metrics_db" in result

    def test_skills_section(self, render):
        skills = [{"name": "APM 分析", "description": "APM metrics analysis"}]
        result = render(skills=skills)
        assert "APM 分析" in result
        assert "Skill Loading Gate" in result

    def test_domain_knowledge_section(self, render):
        result = render(domain_knowledge="This is domain knowledge content")
        assert "domain knowledge content" in result

    def test_subagents_section(self, render):
        subagents = [{
            "name": "explore",
            "description": "Explorer agent",
            "tool_summary": "log_search, apm_overview",
            "use_cases": "Initial exploration",
        }]
        result = render(subagents=subagents)
        assert "explore" in result
