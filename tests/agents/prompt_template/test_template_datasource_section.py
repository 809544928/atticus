"""Tests for the ``## Available Data Sources`` Jinja section.

We render ``template.jinja2`` directly (bypassing the coordinator machinery)
and assert on the rendered string to protect the prompt contract.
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
    # The template expects a ``token_truncate`` filter; register a passthrough
    # for tests since we don't care about truncation here.
    env.filters["token_truncate"] = lambda s, *a, **kw: s
    template = env.get_template("template.jinja2")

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


class TestSectionRendering:
    def test_absent_when_declarations_empty(self, render):
        out = render(datasource_declarations=[])
        assert "## Available Data Sources" not in out
        assert "## Query Execution Protocol" not in out

    def test_present_when_declarations_provided(self, render):
        decl = {
            "db_type": "clickhouse",
            "dialect": "ClickHouse SQL",
            "prompt_rules": (
                "- Use count() not COUNT(*).\n"
                "- Example: `SELECT count() FROM events LIMIT 10`.\n"
                "- Function names are case-sensitive."
            ),
            "instances": [{"name": "ops_ch", "tables_summary": "events, errors"}],
        }
        out = render(datasource_declarations=[decl])
        assert "## Available Data Sources" in out
        assert "## Query Execution Protocol" in out
        # Dialect + db_type.
        assert "CLICKHOUSE" in out
        assert "ClickHouse SQL" in out
        # Schema instance.
        assert "ops_ch" in out
        assert "events, errors" in out
        # Critical query rules.
        assert "#### Critical Query Rules" in out
        assert "count() not COUNT(*)" in out
        assert "SELECT count() FROM events LIMIT 10" in out
        assert "case-sensitive" in out
        assert "#### Grammar Essentials" not in out
        assert "#### Query Patterns" not in out
        assert "#### Gotchas" not in out

    def test_query_execution_protocol_mentions_retry_limit(self, render):
        decl = {
            "db_type": "mysql",
            "dialect": "MySQL",
            "prompt_rules": "standard SQL",
            "instances": [{"name": "x", "tables_summary": "y"}],
        }
        out = render(datasource_declarations=[decl])
        assert "corrected_query" in out
        assert "3 attempts" in out or "3 attempt" in out

    def test_section_ordering_is_schema_then_rules(self, render):
        """Section order within a declaration must be Schema → Critical Query Rules."""
        decl = {
            "db_type": "clickhouse",
            "dialect": "ClickHouse SQL",
            "prompt_rules": "RULE_MARKER",
            "instances": [{"name": "ops_ch", "tables_summary": "events"}],
        }
        out = render(datasource_declarations=[decl])
        schema_idx = out.index("#### Schema")
        rules_idx = out.index("#### Critical Query Rules")
        assert schema_idx < rules_idx
        assert "RULE_MARKER" in out

    def test_old_subsections_are_not_rendered(self, render):
        decl = {
            "db_type": "lindorm",
            "dialect": "Lindorm SQL",
            "prompt_rules": "basic SQL",
            "instances": [{"name": "ldr", "tables_summary": "x"}],
        }
        out = render(datasource_declarations=[decl])
        assert "#### Critical Query Rules" in out
        assert "#### Query Patterns" not in out
        assert "#### Gotchas" not in out
        assert "#### Grammar Essentials" not in out

    def test_multiple_engines_each_get_their_own_section(self, render):
        ch = {
            "db_type": "clickhouse",
            "dialect": "ClickHouse SQL",
            "prompt_rules": "CH rules",
            "instances": [{"name": "ch1", "tables_summary": "t"}],
        }
        mysql = {
            "db_type": "mysql",
            "dialect": "MySQL",
            "prompt_rules": "MySQL rules",
            "instances": [{"name": "my1", "tables_summary": "t"}],
        }
        out = render(datasource_declarations=[ch, mysql])
        assert "CLICKHOUSE" in out
        assert "MYSQL" in out
        assert "CH rules" in out
        assert "MySQL rules" in out
