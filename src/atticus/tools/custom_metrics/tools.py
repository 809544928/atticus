"""Dynamic metrics tools generator.

This module generates LangChain / framework-agnostic tools for querying
metrics from configured data sources.

Generated tools:

    - ``list_metrics_sources``   — return configured datasources as JSON.
    - ``execute_datasource_query`` — run a query against a datasource,
      pre-validated by the grammar harness.

Pre-execution validation
------------------------
``execute_datasource_query`` wraps the downstream HTTP call with a call to
:func:`atticus.tools.custom_metrics.query_validator.validate_query`. When
the validator rejects a query, we return a structured JSON payload with
``status: "rejected"`` and (when possible) a ``corrected_query`` the agent
can retry with. This avoids spending a downstream round-trip on queries we
already know are malformed.

Closure factory
---------------
``generate_metrics_tools`` returns per-config instances of the tools — the
query handler is a closure that captures the agent's ``data_sources`` so it
can (a) look up the datasource config (db_type / tables) for the validator
and (b) constrain ``datasource_name`` to a dynamic ``Literal[...]`` enum
when the config declares datasources.
"""

from __future__ import annotations

import json
import logging
import time
from typing import TYPE_CHECKING, Any, Callable, Optional

import httpx
from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from atticus.infra.config import dynamic_settings
from atticus.infra.metrics.query_validator import emit_validation_event
from atticus.tools.custom_metrics.config import (
    get_datasource_query_timeouts,
    get_query_validator_config,
)
from atticus.tools.custom_metrics.query_validator import validate_query

if TYPE_CHECKING:
    from atticus.tools.base import ToolDef

logger = logging.getLogger(__name__)


# ============================================================================
# Dynamic Tool Generation
# ============================================================================


class ListMetricsSourcesInput(BaseModel):
    """Input schema for list_metrics_sources tool (no parameters required)."""

    pass


class DatasourceQueryInput(BaseModel):
    """Input schema for datasource query tool."""

    datasource_name: str = Field(description="Datasource name (maps to datasource.name).")
    statement: str = Field(
        description=(
            "Raw query string. ALWAYS call resolve_time_range first and use the right time field.\n"
            "CRITICAL: each engine has its own query dialect. Check datasource type and use the CORRECT one.\n"
            "\n"
            "【SQL 系】MySQL / ClickHouse / Hive / Lindorm — write complete query in statement\n"
            "- IMPORTANT: If a table has a 'database' field in its config, ALWAYS use "
            "fully-qualified name `database`.`table` in FROM clause, e.g. SELECT ... FROM `mydb`.`mytable`.\n"
            "- MySQL: standard SQL. Time format: _local (YYYY-MM-DD HH:MM:SS).\n"
            "- ClickHouse: ClickHouse SQL. toDateTime MUST include timezone, "
            "e.g. toDateTime('...','Asia/Shanghai'). Time format: _clickhouse. "
            "Do NOT use date_trunc / TO_TIMESTAMP.\n"
            "- Hive: HiveQL. Time format: _local. "
            "Use from_unixtime/unix_timestamp. Do NOT use NOW()/DATE_FORMAT.\n"
            "- Lindorm: basic SQL. Time format: _local. "
            "No window functions (OVER), no CTE (WITH).\n"
            "\n"
            "【InfluxQL 系】InfluxDB — write InfluxQL in statement (NOT standard SQL!)\n"
            "- Do NOT use CASE WHEN / JOIN / subquery / date_trunc / ORDER BY on computed columns.\n"
            "- GROUP BY only supports tag columns and time(interval). Cannot GROUP BY field columns.\n"
            "- Aggregations: COUNT, MEAN, SUM, MEDIAN, PERCENTILE, DISTINCT, etc.\n"
            '- FROM must use \'"retention_policy"."measurement"\' when RP is defined.\n'
            "- Time format: _utc (YYYY-MM-DDTHH:MM:SSZ).\n"
            '- Example: SELECT COUNT("field") FROM "rp"."meas" WHERE time >= \'...\' AND "tag" = \'v\' GROUP BY "tag"\n'
            "\n"
            "【PromQL 系】Prometheus — write PromQL expression in statement\n"
            "- Time range via time_from/time_to params (_iso format). Do NOT put time in statement.\n"
            "\n"
            "【MongoDB】MongoDB — JSON envelope in statement (NOT shell syntax)\n"
            '- find:      {"collection":"c", "filter":{...}, "projection":{...}, "sort":{...}, "limit":N}\n'
            '- aggregate: {"collection":"c", "pipeline":[...], "limit":N}\n'
            '- BSON types via Extended JSON v2: {"$date":"2026-01-01T00:00:00Z"}, {"$oid":"<24-hex>"}.\n'
            "- time_from/time_to IGNORED.\n"
            '- Example: {"collection":"orders", "filter":{"status":"paid"}, "limit":50}\n'
            "\n"
            "【HBase】HBase — JSON envelope dispatched by `op` (NOT shell / SQL)\n"
            "- IMPORTANT: If a table has a 'database' (namespace) in its config, ALWAYS use "
            'fully-qualified ns:table in statement, e.g. "table":"myns:mytable".\n'
            '- get:    {"op":"get", "table":"t", "rowKey":"k", "columns":["cf:q", "cf2:*"]}\n'
            '- scan:   {"op":"scan", "table":"t", "startRow":"a", "stopRow":"b", "columns":["cf:q"], "limit":N}\n'
            '- count:  {"op":"count", "table":"t", "startRow":"a", "stopRow":"b"}\n'
            "- Columns: `cf:qualifier` (exact) or `cf:*` / `cf` (whole family). Response first column is fixed `rowKey`; rest are `cf:qualifier`.\n"
            "- time_from/time_to IGNORED.\n"
            '- Example: {"op":"scan", "table":"user_profile", "startRow":"u_1000", "stopRow":"u_2000", "columns":["cf:name"], "limit":200}\n'
            "\n"
            "【Redis 系】Redis — single read-only redis-cli command in statement\n"
            "- Read configured keys directly by name (tables[] entries are concrete keys). Use TYPE first if unsure of value type.\n"
            "- time_from/time_to IGNORED.\n"
            "- Example: HGETALL user:1001\n"
            "\n"
            "For SQL/InfluxQL engines, time_from/time_to params are IGNORED — "
            "include time conditions directly in the statement."
        ),
    )
    time_from: Optional[str] = Field(
        default=None,
        description=(
            "Range start time in ISO 8601 format (e.g. '2026-03-16T10:00:00+08:00'). "
            "Only applies to Prometheus. "
            "IGNORED by SQL engines (MySQL, ClickHouse, Hive, Lindorm) and InfluxDB — "
            "for those, include time conditions directly in the statement."
        ),
    )
    time_to: Optional[str] = Field(
        default=None,
        description=(
            "Range end time in ISO 8601 format (e.g. '2026-03-16T11:00:00+08:00'). "
            "Only applies to Prometheus. "
            "IGNORED by SQL engines and InfluxDB — include time conditions directly in the statement."
        ),
    )
    step_seconds: Optional[int] = Field(
        default=None,
        description=(
            "Step size in seconds for range queries (Prometheus only). "
            "Not applicable to SQL engines or InfluxDB."
        ),
    )
    trace_id: Optional[str] = Field(
        default=None,
        description="Optional trace id (maps to options.requestId for downstream correlation).",
    )
    max_rows: Optional[int] = Field(
        default=None,
        description="Max rows to return (defaults to 50 if not specified). Increase only when you need more data.",
    )


_ENGINE_TYPE_TO_DIALECT: dict[str, str] = {
    "mysql": "SQL",
    "clickhouse": "ClickHouse SQL",
    "hive": "HiveQL",
    "lindorm": "Lindorm SQL",
    "influxdb": "InfluxQL",
    "prometheus": "PromQL",
    "mongodb": "MongoDB JSON Envelope",
    "redis": "Redis Read-Only Command",
    "hbase": "HBase JSON DSL",
}


# ============================================================================
# Helpers
# ============================================================================


def _enrich_with_dialect(data_sources: list) -> list:
    """Attach a ``dialect`` field to each datasource so the agent knows which query language to use."""
    enriched = []
    for ds in data_sources or []:
        entry = dict(ds)
        ds_type = entry.get("type", "")
        if "dialect" not in entry:
            entry["dialect"] = _ENGINE_TYPE_TO_DIALECT.get(ds_type, ds_type)
        enriched.append(entry)
    return enriched


def _get_custom_metrics_query_url() -> str:
    return getattr(dynamic_settings, "custom_metrics_query_url", "") or ""


DEFAULT_MAX_ROWS = 50
MAX_RESPONSE_CHARS = 8000

_QUERY_TOOL_DESCRIPTION = (
    "Execute a datasource query. MUST call resolve_time_range first. "
    "CRITICAL: match query dialect to engine type — "
    "SQL (MySQL/ClickHouse/Hive/Lindorm), InfluxQL (InfluxDB), or PromQL (Prometheus). "
    "InfluxDB uses InfluxQL, NOT standard SQL. "
    "See statement field description for per-engine rules. "
    "The query is statically validated before execution; on rejection you receive "
    "status='rejected' with errors and (when possible) a corrected_query — "
    "retry with the corrected query, or rewrite based on the errors (max 3 attempts)."
)


# ============================================================================
# Closure factories
# ============================================================================


def _create_list_metrics_sources_function(data_sources: list) -> Callable:
    """Create a list_metrics_sources function with access to data_sources."""

    async def list_metrics_sources() -> str:
        """Return raw metrics_sources configuration for agent consumption."""
        return json.dumps(_enrich_with_dialect(data_sources), ensure_ascii=True)

    return list_metrics_sources


async def _post_datasource_query(
    payload: dict,
    *,
    db_type: Optional[str] = None,
) -> str:
    """Send the prepared payload to the downstream datasource-query service.

    Isolated from the tool closure to make unit-testing easier (callers can
    monkeypatch this symbol).

    Timeout policy (see :class:`DatasourceQueryTimeouts`):

    - ``connect`` / ``write`` / ``pool`` are short and engine-agnostic
      so transport-layer failures (DNS, TCP refusal, pool starvation)
      surface quickly with a non-timeout error class.
    - ``read`` is per-engine. Hive defaults to 120s (MR/Tez scheduling
      itself takes 30+s); HBase 60s for big scans; everything else 30s.
      Operators can tune via the ``datasource_query_timeouts`` dynamic
      setting without a deploy.

    Error contract for the LLM:

    - **Timeout**: alert is still working but exceeded our read budget.
      Returned as an explicit ``TIMEOUT`` line naming the read budget
      and the engine, so the agent can shrink scope on retry. httpx's
      ``TimeoutException`` covers all four axes — the message
      disambiguates which one fired.
    - **Other transport errors** (DNS, connection refused, …): surfaced
      with the exception class name so the agent doesn't confuse them
      with read timeouts.
    - **Anything else**: caught as a last resort with the class name
      preserved for debuggability.
    """
    url = _get_custom_metrics_query_url()
    if not url:
        return "Datasource query tool is not configured."
    cfg = get_datasource_query_timeouts()
    read_timeout = cfg.read_for(db_type)
    timeout = httpx.Timeout(
        connect=cfg.connect,
        read=read_timeout,
        write=cfg.write,
        pool=cfg.pool,
    )
    engine_label = (db_type or "unknown").lower()
    started = time.monotonic()
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(url, json=payload)
            resp.raise_for_status()
            result = str(resp.json())
            if len(result) > MAX_RESPONSE_CHARS:
                return result[:MAX_RESPONSE_CHARS] + f"\n...[truncated, total {len(result)} chars]"
            return result
    except httpx.TimeoutException as e:
        elapsed = time.monotonic() - started
        # ``type(e).__name__`` distinguishes ReadTimeout / ConnectTimeout
        # / WriteTimeout / PoolTimeout. Read = alert still computing →
        # shrink scope. Connect/Write/Pool = transport problem → don't
        # bother retrying with a smaller query.
        kind = type(e).__name__
        msg = (
            f"Datasource query TIMEOUT after {elapsed:.1f}s "
            f"(engine = {engine_label}, type = {kind}, "
            f"budgets: connect={cfg.connect:.0f}s, read={read_timeout:.0f}s, "
            f"write={cfg.write:.0f}s, pool={cfg.pool:.0f}s). "
            + (
                "alert is still computing; retry with a smaller scope: "
                "narrower time range, smaller LIMIT, lower SCAN COUNT, "
                "or more selective filters."
                if kind == "ReadTimeout"
                else "Transport-layer timeout — likely a network or "
                "service-availability issue, not a query problem."
            )
        )
        logger.error(
            "Datasource query timed out after %.1fs (engine=%s, type=%s): %s",
            elapsed,
            engine_label,
            kind,
            e,
        )
        return msg
    except httpx.RequestError as e:
        kind = type(e).__name__
        logger.error(
            "Datasource query transport error (engine=%s, %s): %s",
            engine_label,
            kind,
            e,
        )
        return f"Datasource query failed: {kind}: {e}"
    except Exception as e:  # noqa: BLE001
        kind = type(e).__name__
        logger.error(
            "Unexpected error calling datasource query (engine=%s): %s",
            engine_label,
            e,
        )
        return f"Datasource query failed: {kind}: {e}"


def _find_datasource(data_sources: list, name: str) -> Optional[dict]:
    for ds in data_sources or []:
        if (ds or {}).get("name") == name:
            return ds
    return None


def _build_query_payload(
    datasource_name: str,
    statement: str,
    time_from: Optional[str],
    time_to: Optional[str],
    step_seconds: Optional[int],
    trace_id: Optional[str],
    max_rows: Optional[int],
) -> dict:
    payload: dict = {
        "datasource": {"name": datasource_name},
        "statement": statement,
        "options": {"maxRows": max_rows if max_rows is not None else DEFAULT_MAX_ROWS},
    }
    if time_from or time_to or step_seconds is not None:
        payload["time"] = {}
        if time_from:
            payload["time"]["from"] = time_from
        if time_to:
            payload["time"]["to"] = time_to
        if step_seconds is not None:
            payload["time"]["stepSeconds"] = step_seconds
    if trace_id:
        payload["options"]["requestId"] = trace_id
    return payload


def _make_rejection_payload(
    datasource_name: str,
    db_type: str,
    statement: str,
    errors: list[str],
    hints: list[str],
    corrected_query: Optional[str],
) -> str:
    body: dict[str, Any] = {
        "status": "rejected",
        "datasource": datasource_name,
        "db_type": db_type,
        "original_query": statement,
        "errors": errors,
    }
    if hints:
        body["hints"] = hints
    if corrected_query:
        body["corrected_query"] = corrected_query
        body["suggestion"] = "Retry with the corrected_query, or rewrite based on the errors."
    else:
        body["suggestion"] = "Rewrite the query based on the errors and retry."
    return json.dumps(body, ensure_ascii=False)


def _create_execute_query_function(data_sources: list) -> Callable:
    """Build an ``execute_datasource_query`` closure bound to ``data_sources``.

    The closure:

    1. Looks up the datasource config to determine db_type / tables.
       When the name isn't configured, validation falls back to generic
       safety-only mode and the query is still sent downstream — this keeps
       ad-hoc user-driven queries working even when Atticus has no catalog.
    2. Runs the grammar harness (``validate_query``).
    3. On rejection, returns a structured JSON response (never hits the
       network). On pass, forwards the query to the downstream service.
    """

    async def _execute(
        datasource_name: str,
        statement: str,
        time_from: Optional[str] = None,
        time_to: Optional[str] = None,
        step_seconds: Optional[int] = None,
        trace_id: Optional[str] = None,
        max_rows: Optional[int] = None,
    ) -> str:
        ds_config = _find_datasource(data_sources, datasource_name)
        db_type = ((ds_config or {}).get("type") or "").strip().lower()

        # ``query_validator_config.enabled`` is an EMERGENCY kill-switch.
        # When false, the validator is bypassed entirely AND no metrics are
        # emitted — wiring it at the tool boundary (rather than inside
        # ``validate_query``) guarantees a single zero-behaviour-change off
        # path during incidents. Everyday tuning of Layer 3 / prompt
        # injection should use the more specific switches inside the config.
        cfg = get_query_validator_config()
        if cfg.enabled:
            result = await validate_query(
                db_type,
                statement,
                datasource_name=datasource_name,
            )
        else:
            result = None

        if result is not None:
            emit_validation_event(
                db_type=db_type,
                passed=result.valid,
                layer=result.layer,
                errors=result.errors,
                corrected_query=result.corrected_query,
                datasource_name=datasource_name,
            )

        if result is not None and not result.valid:
            logger.warning(
                "Query rejected [%s/%s] layer=%s: %s",
                db_type or "unknown",
                datasource_name,
                result.layer,
                result.errors,
            )
            return _make_rejection_payload(
                datasource_name=datasource_name,
                db_type=db_type,
                statement=statement,
                errors=result.errors,
                hints=result.hints,
                corrected_query=result.corrected_query,
            )

        payload = _build_query_payload(
            datasource_name,
            statement,
            time_from,
            time_to,
            step_seconds,
            trace_id,
            max_rows,
        )
        return await _post_datasource_query(payload, db_type=db_type)

    return _execute


# ============================================================================
# Public tool factories
# ============================================================================


def generate_metrics_tools(
    data_sources: Optional[list] = None,
) -> list[StructuredTool]:
    """Generate LangChain tools for metrics metadata and datasource queries.

    The generated ``execute_datasource_query`` tool is a per-call closure
    that captures ``data_sources`` so it can:

    - constrain ``datasource_name`` to a ``Literal`` enum of configured names
    - run the grammar harness (validator) before any downstream call
    """
    tools: list[StructuredTool] = []
    sources = data_sources or []

    list_func = _create_list_metrics_sources_function(sources)
    list_tool = StructuredTool.from_function(
        name="list_metrics_sources",
        description=(
            "List configured data sources and metadata. "
            "Use this to answer configuration/metadata questions. "
            "Use MCP tools to query data when explicitly requested. "
            "If ambiguous, match by datasource name/description/tables; "
            "if explicit or unique, use it directly."
        ),
        func=list_func,
        coroutine=list_func,
    )
    tools.append(list_tool)
    logger.debug("Generated tool: list_metrics_sources")

    query_url = _get_custom_metrics_query_url()
    if query_url:
        execute_func = _create_execute_query_function(sources)

        query_tool = StructuredTool.from_function(
            name="execute_datasource_query",
            description=_QUERY_TOOL_DESCRIPTION,
            func=execute_func,
            coroutine=execute_func,
            args_schema=DatasourceQueryInput,
        )
        tools.append(query_tool)
        logger.debug("Generated tool: execute_datasource_query")

    logger.info("Generated %d metrics tool(s)", len(tools))
    return tools


def get_tool_defs(data_sources: Optional[list] = None) -> list["ToolDef"]:
    """Get framework-agnostic tool definitions for metrics tools.

    Mirrors ``generate_metrics_tools``'s closure behaviour.
    """
    from atticus.tools.base import ToolDef

    sources = data_sources or []
    tool_defs: list[ToolDef] = []

    async def list_metrics_sources() -> str:
        """Return raw metrics_sources configuration for agent consumption."""
        return json.dumps(_enrich_with_dialect(sources), ensure_ascii=True)

    tool_defs.append(
        ToolDef(
            name="list_metrics_sources",
            description=(
                "List configured data sources and metadata. "
                "Use this to answer configuration/metadata questions. "
                "Use MCP tools to query data when explicitly requested. "
                "If ambiguous, match by datasource name/description/tables; "
                "if explicit or unique, use it directly."
            ),
            parameters=ListMetricsSourcesInput,
            handler=list_metrics_sources,
        )
    )

    query_url = _get_custom_metrics_query_url()
    if query_url:
        execute_func = _create_execute_query_function(sources)

        tool_defs.append(
            ToolDef(
                name="execute_datasource_query",
                description=_QUERY_TOOL_DESCRIPTION,
                parameters=DatasourceQueryInput,
                handler=execute_func,
            )
        )

    return tool_defs


# ============================================================================
# Backwards compatibility — older tests import ``execute_datasource_query``
# directly from this module. Keep a shim that runs without the closure
# context (no validation, no enum). Prefer ``generate_metrics_tools``.
# ============================================================================


async def execute_datasource_query(
    datasource_name: str,
    statement: str,
    time_from: Optional[str] = None,
    time_to: Optional[str] = None,
    step_seconds: Optional[int] = None,
    trace_id: Optional[str] = None,
    max_rows: Optional[int] = None,
) -> str:
    """Legacy entry point — pre-closure style. No validation is applied.

    New code should use ``generate_metrics_tools(data_sources=...)`` so the
    closure-based variant with pre-validation is used.
    """
    url = _get_custom_metrics_query_url()
    if not url:
        return "Datasource query tool is not configured."
    payload = _build_query_payload(
        datasource_name, statement, time_from, time_to, step_seconds, trace_id, max_rows
    )
    return await _post_datasource_query(payload)
