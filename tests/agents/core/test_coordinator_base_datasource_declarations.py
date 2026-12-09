"""Tests for ``CoordinatorBaseAgent._build_datasource_declarations``.

Covers the prompt-injection payload shape, config gating, and grouping
behaviour required by the grammar-harness Datasource Declaration flow.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from atticus.agents.core.coordinator_base import CoordinatorBaseAgent


def _biz_config_with_sources(sources: list[dict]) -> SimpleNamespace:
    return SimpleNamespace(metrics_sources=sources)


def _cfg(enable_prompt_injection: bool = True) -> SimpleNamespace:
    return SimpleNamespace(enable_prompt_injection=enable_prompt_injection)


@pytest.mark.asyncio
async def test_returns_empty_when_agent_name_missing():
    result = await CoordinatorBaseAgent._build_datasource_declarations(None)
    assert result == []


@pytest.mark.asyncio
async def test_returns_empty_when_no_metrics_sources():
    with (
        patch(
            "atticus.agents.core.coordinator_base.get_business_config",
            AsyncMock(return_value=_biz_config_with_sources([])),
        ),
        patch(
            "atticus.tools.custom_metrics.get_query_validator_config",
            return_value=_cfg(True),
        ),
    ):
        result = await CoordinatorBaseAgent._build_datasource_declarations("agent")
    assert result == []


@pytest.mark.asyncio
async def test_returns_empty_when_prompt_injection_disabled():
    sources = [{"name": "ops_ch", "type": "clickhouse", "tables": [{"name": "events"}]}]
    with (
        patch(
            "atticus.agents.core.coordinator_base.get_business_config",
            AsyncMock(return_value=_biz_config_with_sources(sources)),
        ),
        patch(
            "atticus.tools.custom_metrics.get_query_validator_config",
            return_value=_cfg(False),
        ),
    ):
        result = await CoordinatorBaseAgent._build_datasource_declarations("agent")
    assert result == []


@pytest.mark.asyncio
async def test_groups_instances_by_db_type():
    sources = [
        {"name": "ops_ch", "type": "clickhouse", "tables": [{"name": "events"}]},
        {"name": "recall_slave", "type": "mysql", "tables": [{"name": "users"}]},
        {"name": "sentry_ch", "type": "clickhouse", "tables": [{"name": "errors"}]},
    ]
    with (
        patch(
            "atticus.agents.core.coordinator_base.get_business_config",
            AsyncMock(return_value=_biz_config_with_sources(sources)),
        ),
        patch(
            "atticus.tools.custom_metrics.get_query_validator_config",
            return_value=_cfg(True),
        ),
    ):
        result = await CoordinatorBaseAgent._build_datasource_declarations("agent")

    by_type = {d["db_type"]: d for d in result}
    assert set(by_type) == {"clickhouse", "mysql"}
    ch_instances = [i["name"] for i in by_type["clickhouse"]["instances"]]
    assert ch_instances == ["ops_ch", "sentry_ch"]
    mysql_instances = [i["name"] for i in by_type["mysql"]["instances"]]
    assert mysql_instances == ["recall_slave"]


@pytest.mark.asyncio
async def test_instance_tables_summary_is_comma_separated():
    sources = [
        {
            "name": "ops_ch",
            "type": "clickhouse",
            "tables": [{"name": "events"}, {"name": "errors"}, {"name": ""}],
        }
    ]
    with (
        patch(
            "atticus.agents.core.coordinator_base.get_business_config",
            AsyncMock(return_value=_biz_config_with_sources(sources)),
        ),
        patch(
            "atticus.tools.custom_metrics.get_query_validator_config",
            return_value=_cfg(True),
        ),
    ):
        result = await CoordinatorBaseAgent._build_datasource_declarations("agent")

    assert len(result) == 1
    inst = result[0]["instances"][0]
    # Empty table name filtered out; order preserved.
    assert inst["tables_summary"] == "events, errors"


@pytest.mark.asyncio
async def test_instance_without_tables_gets_placeholder():
    sources = [{"name": "bare_mysql", "type": "mysql"}]
    with (
        patch(
            "atticus.agents.core.coordinator_base.get_business_config",
            AsyncMock(return_value=_biz_config_with_sources(sources)),
        ),
        patch(
            "atticus.tools.custom_metrics.get_query_validator_config",
            return_value=_cfg(True),
        ),
    ):
        result = await CoordinatorBaseAgent._build_datasource_declarations("agent")

    assert result[0]["instances"][0]["tables_summary"] == "(no tables configured)"


@pytest.mark.asyncio
async def test_unknown_db_type_is_skipped():
    sources = [
        {"name": "odd", "type": "unsupported_engine"},
        {"name": "ok", "type": "mysql"},
    ]
    with (
        patch(
            "atticus.agents.core.coordinator_base.get_business_config",
            AsyncMock(return_value=_biz_config_with_sources(sources)),
        ),
        patch(
            "atticus.tools.custom_metrics.get_query_validator_config",
            return_value=_cfg(True),
        ),
    ):
        result = await CoordinatorBaseAgent._build_datasource_declarations("agent")

    assert [d["db_type"] for d in result] == ["mysql"]


@pytest.mark.asyncio
async def test_declaration_carries_prompt_rules():
    sources = [{"name": "ops_ch", "type": "clickhouse", "tables": [{"name": "events"}]}]
    with (
        patch(
            "atticus.agents.core.coordinator_base.get_business_config",
            AsyncMock(return_value=_biz_config_with_sources(sources)),
        ),
        patch(
            "atticus.tools.custom_metrics.get_query_validator_config",
            return_value=_cfg(True),
        ),
    ):
        result = await CoordinatorBaseAgent._build_datasource_declarations("agent")

    assert len(result) == 1
    decl = result[0]
    assert decl["db_type"] == "clickhouse"
    assert decl["dialect"]  # non-empty
    assert isinstance(decl["prompt_rules"], str) and decl["prompt_rules"]
    assert "count()" in decl["prompt_rules"]
    assert "Example:" in decl["prompt_rules"]
    # Prompt payload should use the short critical subset, not the full manual.
    assert "### JOINs" not in decl["prompt_rules"]


@pytest.mark.asyncio
async def test_redis_declaration_with_empty_prompt_rules_is_still_emitted():
    """Redis registers a declaration with empty ``prompt_rules`` on
    purpose; the coordinator should still emit it so the Schema block
    (key patterns + descriptions) reaches the agent. The Jinja template
    is responsible for skipping the ``Critical Query Rules`` section
    when prompt_rules is empty."""
    # Redis tables[].name carries a concrete key (mirroring Prometheus'
    # metric-name semantics). No glob patterns — the agent should be
    # able to read each entry directly with HGETALL/LRANGE/SMEMBERS.
    sources = [
        {
            "name": "ops_redis",
            "type": "redis",
            "tables": [
                {"name": "queue:tasks", "description": "main work queue (LIST)"},
                {"name": "user:1001", "description": "user 1001 profile (HASH)"},
            ],
        }
    ]
    with (
        patch(
            "atticus.agents.core.coordinator_base.get_business_config",
            AsyncMock(return_value=_biz_config_with_sources(sources)),
        ),
        patch(
            "atticus.tools.custom_metrics.get_query_validator_config",
            return_value=_cfg(True),
        ),
    ):
        result = await CoordinatorBaseAgent._build_datasource_declarations("agent")

    assert len(result) == 1
    decl = result[0]
    assert decl["db_type"] == "redis"
    assert decl["prompt_rules"] == ""
    # Schema-block payload must still be there.
    inst = decl["instances"][0]
    assert inst["name"] == "ops_redis"
    assert "queue:tasks" in inst["tables_summary"]
    assert "user:1001" in inst["tables_summary"]


@pytest.mark.asyncio
async def test_mongodb_declaration_with_empty_prompt_rules_is_still_emitted():
    """MongoDB registers a declaration with empty ``prompt_rules`` on
    purpose — its envelope syntax / blacklist / listCollections escape
    hatch live in the ``execute_datasource_query`` tool description
    instead. The coordinator must still emit the declaration so the
    Schema block (collection names + dialect label) reaches the agent.
    The Jinja template is responsible for skipping the ``Critical
    Query Rules`` section when prompt_rules is empty."""
    sources = [
        {
            "name": "ops_mongo",
            "type": "mongodb",
            "tables": [
                {"name": "orders", "description": "user orders"},
                {"name": "events", "description": "audit events"},
            ],
        }
    ]
    with (
        patch(
            "atticus.agents.core.coordinator_base.get_business_config",
            AsyncMock(return_value=_biz_config_with_sources(sources)),
        ),
        patch(
            "atticus.tools.custom_metrics.get_query_validator_config",
            return_value=_cfg(True),
        ),
    ):
        result = await CoordinatorBaseAgent._build_datasource_declarations("agent")

    assert len(result) == 1
    decl = result[0]
    assert decl["db_type"] == "mongodb"
    assert decl["prompt_rules"] == ""
    # Schema-block payload (dialect label + collection list) must
    # still be there even when prompt_rules is empty.
    assert decl["dialect"] == "MongoDB JSON Envelope"
    inst = decl["instances"][0]
    assert inst["name"] == "ops_mongo"
    assert "orders" in inst["tables_summary"]
    assert "events" in inst["tables_summary"]


@pytest.mark.asyncio
async def test_hbase_declaration_with_empty_prompt_rules_is_still_emitted():
    """HBase mirrors the MongoDB strategy: empty ``prompt_rules`` (the
    JSON DSL is taught via the ``execute_datasource_query`` tool
    description), but the dialect label + table list must still flow
    into the Schema block of the system prompt."""
    sources = [
        {
            "name": "ops_hbase",
            "type": "hbase",
            "tables": [
                {"name": "user_profile", "description": "users"},
                {"name": "audit_log", "description": "audit events"},
            ],
        }
    ]
    with (
        patch(
            "atticus.agents.core.coordinator_base.get_business_config",
            AsyncMock(return_value=_biz_config_with_sources(sources)),
        ),
        patch(
            "atticus.tools.custom_metrics.get_query_validator_config",
            return_value=_cfg(True),
        ),
    ):
        result = await CoordinatorBaseAgent._build_datasource_declarations("agent")

    assert len(result) == 1
    decl = result[0]
    assert decl["db_type"] == "hbase"
    assert decl["prompt_rules"] == ""
    assert decl["dialect"] == "HBase JSON DSL"
    inst = decl["instances"][0]
    assert inst["name"] == "ops_hbase"
    assert "user_profile" in inst["tables_summary"]
    assert "audit_log" in inst["tables_summary"]


@pytest.mark.asyncio
async def test_db_type_key_normalized_to_lowercase():
    sources = [{"name": "ops", "type": "ClickHouse"}]
    with (
        patch(
            "atticus.agents.core.coordinator_base.get_business_config",
            AsyncMock(return_value=_biz_config_with_sources(sources)),
        ),
        patch(
            "atticus.tools.custom_metrics.get_query_validator_config",
            return_value=_cfg(True),
        ),
    ):
        result = await CoordinatorBaseAgent._build_datasource_declarations("agent")

    assert result and result[0]["db_type"] == "clickhouse"
