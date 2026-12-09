"""Unit tests for the grammar harness validator (Layers 0/1/2 + autocorrect)."""

from __future__ import annotations

import pytest

from atticus.tools.custom_metrics.query_validator import (
    ValidationResult,
    validate_query,
)
from atticus.tools.custom_metrics.validator_autocorrect import auto_correct
from atticus.tools.custom_metrics.validator_rules import (
    validate_heuristics,
    validate_safety,
)
from atticus.tools.custom_metrics.validator_structure import validate_structure

# ---------------------------------------------------------------------------
# Layer 0: safety
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "query",
    [
        "DROP TABLE users",
        "drop table users",
        "  DELETE FROM orders WHERE id = 1",
        "TRUNCATE TABLE logs",
        "ALTER TABLE x ADD COLUMN y INT",
        "CREATE TABLE tmp (id INT)",
        "INSERT INTO x VALUES (1)",
        "UPDATE users SET name = 'x'",
        "GRANT SELECT ON x TO y",
        "REVOKE ALL ON x FROM y",
    ],
)
def test_safety_rejects_destructive_operations(query):
    # SQL-shaped engines all share the same DDL/DML blacklist; pick one
    # representative engine for the parametrized table.
    result = validate_safety("clickhouse", query)
    assert not result.valid
    assert result.errors


@pytest.mark.parametrize(
    "query",
    [
        "SELECT count() FROM events LIMIT 10",
        "SELECT * FROM users WHERE id = 1 LIMIT 1",
        "up",  # PromQL
        'SELECT MEAN("v") FROM "m" WHERE time > now() - 1h GROUP BY time(1m)',
    ],
)
def test_safety_allows_read_only_queries(query):
    assert validate_safety("clickhouse", query).valid


def test_safety_catches_chained_writes():
    result = validate_safety("clickhouse", "SELECT 1; DROP TABLE x")
    assert not result.valid


def test_safety_unknown_engine_falls_back_to_sql_blacklist():
    """Engines not yet in the dispatch table should still reject writes."""
    result = validate_safety("future_engine", "DROP TABLE x")
    assert not result.valid


async def test_validate_query_rejects_empty():
    r = await validate_query("clickhouse", "")
    assert not r.valid
    assert r.layer == "safety"
    r2 = await validate_query("clickhouse", "   ")
    assert not r2.valid


# ---------------------------------------------------------------------------
# Layer 1: heuristics — ClickHouse
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "query,expected_error_substr",
    [
        ("SELECT date_trunc('hour', ts) FROM t LIMIT 1", "date_trunc"),
        ("SELECT COUNT(*) FROM t LIMIT 1", "count()"),
        ("SELECT NOW() FROM t LIMIT 1", "now()"),
        ("SELECT DATE_FORMAT(ts,'%Y') FROM t LIMIT 1", "formatDateTime"),
        ("SELECT TIMESTAMPDIFF(HOUR,a,b) FROM t LIMIT 1", "dateDiff"),
        ("SELECT GROUP_CONCAT(x) FROM t LIMIT 1", "groupArray"),
        ("SELECT x::Int32 FROM t LIMIT 1", "toType"),
        ("SELECT ts FROM t WHERE ts > now() - INTERVAL '1 hour' LIMIT 1", "INTERVAL"),
    ],
)
def test_clickhouse_rejects_cross_dialect(query, expected_error_substr):
    result = validate_heuristics("clickhouse", query)
    assert not result.valid
    assert any(expected_error_substr in e for e in result.errors), result.errors


def test_clickhouse_requires_limit_on_detail_query():
    r = validate_heuristics("clickhouse", "SELECT * FROM events")
    assert not r.valid
    assert any("LIMIT" in e for e in r.errors)


def test_clickhouse_exempts_pure_aggregate_from_limit():
    r = validate_heuristics(
        "clickhouse",
        "SELECT count() FROM events WHERE ts > now() - INTERVAL 1 HOUR",
    )
    assert r.valid, r.errors


def test_clickhouse_exempts_metadata_query_from_limit():
    assert validate_heuristics("clickhouse", "SHOW TABLES").valid
    assert validate_heuristics("clickhouse", "DESCRIBE events").valid


def test_clickhouse_valid_query_passes():
    assert validate_heuristics(
        "clickhouse",
        "SELECT count() FROM events WHERE ts > now() - INTERVAL 1 HOUR LIMIT 10",
    ).valid


# ---------------------------------------------------------------------------
# Layer 1: heuristics — MySQL
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "query,expected_substr",
    [
        ("SELECT * FROM users WHERE name ILIKE 'a%' LIMIT 1", "ILIKE"),
        ("SELECT count() FROM users LIMIT 1", "COUNT(*)"),
        ("SELECT toStartOfHour(ts) FROM users LIMIT 1", "toStartOf"),
        ("SELECT quantile(0.99)(latency) FROM users LIMIT 1", "quantile"),
        ("SELECT SUM(x) FILTER (WHERE y > 0) FROM t LIMIT 1", "FILTER"),
        ("SELECT arrayJoin(tags) FROM t LIMIT 1", "arrayJoin"),
        ("SELECT uniq(user_id) FROM t LIMIT 1", "uniq"),
        ("SELECT formatDateTime(ts,'%Y') FROM t LIMIT 1", "formatDateTime"),
        ("SELECT * FROM t WHERE ts > NOW() - INTERVAL 5 HOURS LIMIT 1", "HOURS"),
        ("SELECT * FROM t WHERE ts > NOW() - INTERVAL 2 DAYS LIMIT 1", "DAYS"),
        ("SELECT * FROM t WHERE ts > NOW() - INTERVAL 30 MINUTES LIMIT 1", "MINUTES"),
    ],
)
def test_mysql_rejects_cross_dialect(query, expected_substr):
    result = validate_heuristics("mysql", query)
    assert not result.valid
    assert any(expected_substr in e for e in result.errors), result.errors


def test_mysql_valid_query_passes():
    assert validate_heuristics(
        "mysql",
        "SELECT COUNT(*) FROM users WHERE created_at > NOW() - INTERVAL 1 HOUR",
    ).valid


def test_mysql_does_not_require_limit():
    # Unlike ClickHouse/Hive/Lindorm, MySQL isn't forced to carry LIMIT.
    assert validate_heuristics("mysql", "SELECT id FROM users").valid


# ---------------------------------------------------------------------------
# Layer 1: heuristics — Prometheus
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "query,expected_substr",
    [
        ("SELECT * FROM up", "SELECT"),
        ('rate(http_requests{label="x"}[5m]) LIMIT 10', "LIMIT"),
        ("sum(http_requests) GROUP BY service", "GROUP BY"),
        ("sum(http_requests) ORDER BY value", "ORDER BY"),
        ("COUNT(*)", "COUNT"),
    ],
)
def test_prometheus_rejects_sql_like(query, expected_substr):
    result = validate_heuristics("prometheus", query)
    assert not result.valid
    assert any(expected_substr in e for e in result.errors)


def test_prometheus_valid_query_passes():
    assert validate_heuristics(
        "prometheus",
        'sum by (service) (rate(http_requests_total{job="api"}[5m]))',
    ).valid


# ---------------------------------------------------------------------------
# Layer 1: heuristics — InfluxDB
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "query,expected_substr",
    [
        ('SELECT "v" FROM "m" JOIN "n" ON 1=1', "JOIN"),
        ('SELECT count() FROM "m" GROUP BY time(1m)', "count"),
        ('SELECT "v" FROM "m" WHERE "tag" LIKE \'a%\'', "LIKE"),
        ('SELECT CASE WHEN "v" > 1 THEN 1 ELSE 0 END FROM "m"', "CASE"),
        # Swapped quotes on tag comparison
        ("SELECT \"v\" FROM \"m\" WHERE 'tag' = 'value'", "double-quote KEYS"),
    ],
)
def test_influxdb_rejects_unsupported(query, expected_substr):
    result = validate_heuristics("influxdb", query)
    assert not result.valid
    assert any(expected_substr in e for e in result.errors), result.errors


def test_influxdb_aggregate_without_group_by_time_passes():
    # InfluxQL legitimately supports aggregates over a single window without
    # `GROUP BY time(...)` (returns one value across the entire range).
    # Heuristic rules must NOT reject such queries.
    assert validate_heuristics(
        "influxdb", 'SELECT MEAN("v") FROM "m" WHERE time > now() - 1h'
    ).valid


def test_influxdb_aggregate_with_group_by_time_passes():
    assert validate_heuristics(
        "influxdb",
        'SELECT MEAN("v") FROM "m" WHERE time > now() - 1h GROUP BY time(1m)',
    ).valid


def test_influxdb_non_aggregate_without_group_by_time_passes():
    assert validate_heuristics(
        "influxdb", 'SELECT "v" FROM "m" WHERE time > now() - 1h LIMIT 10'
    ).valid


# ---------------------------------------------------------------------------
# Layer 1: heuristics — Hive
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "query,expected_substr",
    [
        ("SELECT toStartOfHour(ts) FROM t WHERE dt = '2026-01-01' LIMIT 1", "toStartOf"),
        ("SELECT formatDateTime(ts,'%Y') FROM t WHERE dt = '2026-01-01' LIMIT 1", "formatDateTime"),
        ("SELECT * FROM t WHERE name ILIKE 'a%' AND dt = '2026-01-01' LIMIT 1", "ILIKE"),
        ("SELECT quantile(0.99)(x) FROM t WHERE dt = '2026-01-01' LIMIT 1", "quantile"),
        ("SELECT x FROM t WHERE dt = '2026-01-01' LIMIT 3 BY service", "LIMIT N BY"),
        ("SELECT x FROM t WHERE ts > NOW() AND dt = '2026-01-01' LIMIT 1", "NOW()"),
    ],
)
def test_hive_rejects_cross_dialect(query, expected_substr):
    r = validate_heuristics("hive", query)
    assert not r.valid
    assert any(expected_substr in e for e in r.errors), r.errors


def test_hive_requires_limit():
    r = validate_heuristics(
        "hive",
        "SELECT x FROM t WHERE dt = '2026-01-01'",
    )
    assert not r.valid
    assert any("LIMIT" in e for e in r.errors)


# ---------------------------------------------------------------------------
# Layer 1: heuristics — Lindorm
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "query,expected_substr",
    [
        ("SELECT toStartOfHour(ts) FROM calc_fee LIMIT 1", "toStartOf"),
        ("SELECT a.x, b.y FROM a JOIN b ON a.id = b.id LIMIT 1", "JOIN"),
        ("WITH cte AS (SELECT x FROM t LIMIT 1) SELECT * FROM cte LIMIT 1", "CTE"),
        ("SELECT x, ROW_NUMBER() OVER (PARTITION BY y) FROM t LIMIT 1", "OVER"),
        ("SELECT DATE_FORMAT(ts,'%Y') FROM t LIMIT 1", "DATE_FORMAT"),
        ("SELECT * FROM t WHERE ts > NOW() - INTERVAL 5 HOUR LIMIT 1", "INTERVAL"),
    ],
)
def test_lindorm_rejects_unsupported(query, expected_substr):
    r = validate_heuristics("lindorm", query)
    assert not r.valid
    assert any(expected_substr in e for e in r.errors), r.errors


def test_lindorm_requires_limit():
    r = validate_heuristics("lindorm", "SELECT x FROM calc_fee WHERE rowkey > 'a'")
    assert not r.valid
    assert any("LIMIT" in e for e in r.errors)


# ---------------------------------------------------------------------------
# Layer 2: structural validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "query",
    [
        "SELECT count( FROM events",
        "SELECT * FROM t WHERE a IN (1, 2, 3",
        "SELECT * FROM t WHERE (a = 1 AND b = 2",
    ],
)
def test_structure_unbalanced_parens(query):
    r = validate_structure("clickhouse", query)
    assert not r.valid
    assert any("parentheses" in e.lower() for e in r.errors)


def test_structure_unbalanced_brackets_promql():
    r = validate_structure("prometheus", "rate(metric[5m)")
    assert not r.valid


def test_structure_quotes_do_not_break_balance_check():
    # Parens inside a string literal should not count.
    q = "SELECT * FROM t WHERE name = 'hello (world)' LIMIT 1"
    assert validate_structure("mysql", q).valid


def test_structure_mysql_select_without_from_rejected():
    r = validate_structure("mysql", "SELECT 1 + 1")
    assert not r.valid
    assert any("FROM" in e for e in r.errors)


def test_structure_clickhouse_select_without_from_allowed():
    # ClickHouse allows expression-only SELECT.
    assert validate_structure("clickhouse", "SELECT 1 + 1").valid


def test_structure_promql_rate_requires_range_vector():
    r = validate_structure("prometheus", "rate(http_requests_total)")
    assert not r.valid
    assert any("rate()" in e and "range vector" in e for e in r.errors)


def test_structure_promql_rate_with_range_vector_passes():
    assert validate_structure("prometheus", "rate(http_requests_total[5m])").valid


def test_structure_histogram_quantile_requires_bucket():
    r = validate_structure("prometheus", "histogram_quantile(0.99, rate(http_duration[5m]))")
    assert not r.valid
    assert any("_bucket" in e for e in r.errors)


def test_structure_histogram_quantile_with_bucket_passes():
    assert validate_structure(
        "prometheus",
        "histogram_quantile(0.99, rate(http_duration_bucket[5m]))",
    ).valid


def test_structure_influx_quote_hint():
    r = validate_structure("influxdb", "SELECT \"v\" FROM \"m\" WHERE 'tag' = 'value' LIMIT 1")
    # Structural layer flags this as a hint, not an error.
    assert r.valid
    assert any("double-quoted" in h for h in r.hints)


# ---------------------------------------------------------------------------
# Auto-correct
# ---------------------------------------------------------------------------


def test_autocorrect_clickhouse_count_star_and_now():
    q = "SELECT COUNT(*) FROM events WHERE ts > NOW()"
    corrected = auto_correct("clickhouse", q, [])
    assert corrected is not None
    assert "count()" in corrected
    assert "now()" in corrected
    assert "LIMIT 100" in corrected


def test_autocorrect_clickhouse_strips_interval_quotes():
    q = "SELECT count() FROM t WHERE ts > now() - INTERVAL '1 hour' LIMIT 10"
    corrected = auto_correct("clickhouse", q, [])
    assert corrected is not None
    assert "INTERVAL 1 HOUR" in corrected


def test_autocorrect_clickhouse_preserves_existing_limit():
    q = "SELECT count() FROM events LIMIT 50"
    corrected = auto_correct("clickhouse", q, [])
    # No changes needed.
    assert corrected is None


def test_autocorrect_mysql_ilike_and_count():
    q = "SELECT count() FROM users WHERE name ILIKE 'a%'"
    corrected = auto_correct("mysql", q, [])
    assert corrected is not None
    assert "LIKE" in corrected and "ILIKE" not in corrected
    assert "COUNT(*)" in corrected


def test_autocorrect_mysql_interval_plural_to_singular():
    q = "SELECT * FROM t WHERE ts > NOW() - INTERVAL 5 HOURS"
    corrected = auto_correct("mysql", q, [])
    assert corrected is not None
    assert "INTERVAL 5 HOUR" in corrected
    assert "HOURS" not in corrected


def test_autocorrect_hive_adds_limit():
    q = "SELECT x FROM t WHERE dt = '2026-01-01'"
    corrected = auto_correct("hive", q, [])
    assert corrected is not None
    assert "LIMIT 100" in corrected


def test_autocorrect_lindorm_adds_limit():
    q = "SELECT rowkey FROM calc_fee WHERE rowkey >= 'a'"
    corrected = auto_correct("lindorm", q, [])
    assert corrected is not None
    assert "LIMIT 100" in corrected


def test_autocorrect_prometheus_noop():
    # PromQL has no safe mechanical rewrites.
    assert auto_correct("prometheus", 'up{job="api"}', []) is None


def test_autocorrect_preserves_trailing_semicolon():
    q = "SELECT count() FROM events;"
    corrected = auto_correct("clickhouse", q, [])
    assert corrected is not None
    assert corrected.rstrip().endswith(";")
    assert "LIMIT 100" in corrected


# ---------------------------------------------------------------------------
# validate_query — end-to-end layered behaviour
# ---------------------------------------------------------------------------


async def test_validate_query_short_circuits_on_safety():
    r = await validate_query("mysql", "DROP TABLE users")
    assert not r.valid
    assert r.layer == "safety"
    # Heuristic/structural errors shouldn't leak when safety already failed.
    assert len(r.errors) == 1


async def test_validate_query_aggregates_layers_1_and_2():
    # Multiple problems: COUNT(*) (heuristic) + unbalanced parens (structure).
    r = await validate_query("clickhouse", "SELECT COUNT(*) FROM (t LIMIT 1")
    assert not r.valid
    assert r.layer == "heuristic"
    msgs = " | ".join(r.errors)
    assert "count()" in msgs
    assert "parentheses" in msgs.lower()


async def test_validate_query_valid_clickhouse():
    r = await validate_query(
        "clickhouse",
        "SELECT count() FROM events WHERE ts > now() - INTERVAL 1 HOUR LIMIT 10",
    )
    assert r.valid, r.errors
    assert r.layer is None


async def test_validate_query_to_dict_is_json_friendly():
    r = await validate_query("clickhouse", "SELECT COUNT(*) FROM t")
    d = r.to_dict()
    assert d["valid"] is False
    assert "errors" in d and isinstance(d["errors"], list)
    assert "corrected_query" in d
    assert d["layer"] == "heuristic"


async def test_validate_query_unknown_db_type_is_lenient():
    # Unknown db_type → no heuristic/structural rules apply; we only check
    # safety. Valid read-only query should pass.
    r = await validate_query("postgres", "SELECT 1")
    assert r.valid


async def test_validate_query_case_insensitive_db_type():
    r = await validate_query("ClickHouse", "SELECT count() FROM t LIMIT 1")
    assert r.valid, r.errors


async def test_validate_query_result_type():
    r = await validate_query("mysql", "SELECT id FROM users")
    assert isinstance(r, ValidationResult)


# ---------------------------------------------------------------------------
# Layer 3: remote EXPLAIN (SQL engines). Feature switches live in config.
# ---------------------------------------------------------------------------

from unittest.mock import patch  # noqa: E402

from atticus.tools.custom_metrics import validator_dryrun as _dryrun_mod  # noqa: E402
from atticus.tools.custom_metrics.validator_dryrun import (  # noqa: E402
    _should_dry_run,
    dry_run_query,
)


def _cfg(enabled=True, layer3=True, slow=False):
    """Patch ``dynamic_settings.query_validator_config`` used by the module."""
    return patch.object(
        _dryrun_mod.dynamic_settings,
        "query_validator_config",
        {
            "enabled": enabled,
            "enable_layer3_dryrun": layer3,
            "enable_dryrun_slow_engines": slow,
        },
        create=True,
    )


def _explain_returns(result: dict):
    """Patch the default httpx-based EXPLAIN executor with a fake result."""

    async def _fake(explain_query, datasource_name, timeout_seconds=5.0):
        _fake.last_call = (explain_query, datasource_name)  # type: ignore[attr-defined]
        return result

    _fake.last_call = None  # type: ignore[attr-defined]
    return patch.object(_dryrun_mod, "_default_explain_executor", _fake), _fake


def _explain_raises(exc: Exception):
    async def _fake(explain_query, datasource_name, timeout_seconds=5.0):
        raise exc

    return patch.object(_dryrun_mod, "_default_explain_executor", _fake)


# ---- _should_dry_run: config-driven gating ---------------------------------


def test_should_dry_run_disabled_when_master_switch_off():
    with _cfg(enabled=False, layer3=True):
        assert not _should_dry_run("mysql")
        assert not _should_dry_run("clickhouse")


def test_should_dry_run_disabled_when_layer3_off():
    with _cfg(enabled=True, layer3=False):
        assert not _should_dry_run("mysql")
        assert not _should_dry_run("clickhouse")
        assert not _should_dry_run("hive")


def test_should_dry_run_default_enabled_engines():
    with _cfg(layer3=True):
        assert _should_dry_run("mysql")
        assert _should_dry_run("clickhouse")
        assert _should_dry_run("MySQL")  # case-insensitive
        assert not _should_dry_run("hive")  # gated by slow flag
        assert not _should_dry_run("lindorm")


def test_should_dry_run_slow_engines_flag():
    with _cfg(layer3=True, slow=True):
        assert _should_dry_run("hive")
        assert _should_dry_run("lindorm")


def test_should_dry_run_never_for_unsupported():
    with _cfg(layer3=True, slow=True):
        assert not _should_dry_run("prometheus")
        assert not _should_dry_run("influxdb")  # removed: InfluxDB no longer dry-runs
        assert not _should_dry_run("mongodb")
        assert not _should_dry_run("")
        assert not _should_dry_run("unknown")


# ---- dry_run_query behaviour ----------------------------------------------


async def test_dry_run_passes_on_ok_response():
    stub, fake = _explain_returns({"status": {"code": 0, "detail": ""}})
    with _cfg(layer3=True), stub:
        r = await dry_run_query("mysql", "SELECT 1", datasource_name="ds1")
    assert r.valid
    assert fake.last_call[0].startswith("EXPLAIN ")
    assert fake.last_call[1] == "ds1"


@pytest.mark.parametrize(
    "code,detail,expected_substr",
    [
        (30005, "Table 'foo.bar' doesn't exist", "Table 'foo.bar' doesn't exist"),
        (4001, "syntax error near ','", "syntax error"),
        (50001, "Unknown column 'x'", "Unknown column"),
    ],
)
async def test_dry_run_rejects_on_non_zero_code_with_detail(code, detail, expected_substr):
    stub, _ = _explain_returns({"status": {"code": code, "detail": detail}})
    with _cfg(layer3=True), stub:
        r = await dry_run_query("mysql", "SELECT 1", datasource_name="ds1")
    assert not r.valid
    assert any(expected_substr in e for e in r.errors)


async def test_dry_run_passes_on_non_zero_code_without_detail():
    stub, _ = _explain_returns({"status": {"code": 30005, "detail": ""}})
    with _cfg(layer3=True), stub:
        r = await dry_run_query("mysql", "SELECT 1", datasource_name="ds1")
    assert r.valid


async def test_dry_run_passes_on_network_error():
    with _cfg(layer3=True), _explain_raises(RuntimeError("connection refused")):
        r = await dry_run_query("mysql", "SELECT 1", datasource_name="ds1")
    assert r.valid


async def test_dry_run_passes_on_timeout():
    import asyncio as _asyncio

    async def _slow(explain_query, datasource_name, timeout_seconds=5.0):
        await _asyncio.sleep(10)
        return {}

    with _cfg(layer3=True), patch.object(_dryrun_mod, "_default_explain_executor", _slow):
        r = await dry_run_query("mysql", "SELECT 1", datasource_name="ds1", timeout_seconds=0.05)
    assert r.valid


async def test_dry_run_skipped_for_prometheus():
    stub, fake = _explain_returns({"status": {"code": 30005, "detail": "bad"}})
    with _cfg(layer3=True), stub:
        r = await dry_run_query("prometheus", "up", datasource_name="ds1")
    assert r.valid
    assert fake.last_call is None  # executor never called


async def test_dry_run_skipped_for_influxdb():
    stub, fake = _explain_returns({"status": {"code": 30005, "detail": "bad"}})
    with _cfg(layer3=True), stub:
        r = await dry_run_query("influxdb", 'SELECT "v" FROM "cpu"', datasource_name="ds1")
    assert r.valid
    assert fake.last_call is None


async def test_dry_run_skipped_when_datasource_name_missing():
    stub, fake = _explain_returns({"status": {"code": 30005, "detail": "bad"}})
    with _cfg(layer3=True), stub:
        r = await dry_run_query("mysql", "SELECT 1", datasource_name=None)
    assert r.valid
    assert fake.last_call is None


async def test_dry_run_skipped_for_metadata_queries():
    stub, fake = _explain_returns({"status": {"code": 30005, "detail": "bad"}})
    with _cfg(layer3=True), stub:
        r = await dry_run_query("mysql", "SHOW TABLES", datasource_name="ds1")
    assert r.valid
    assert fake.last_call is None


async def test_dry_run_passes_on_malformed_response():
    stub, _ = _explain_returns("not a dict")  # type: ignore[arg-type]
    with _cfg(layer3=True), stub:
        r = await dry_run_query("mysql", "SELECT 1", datasource_name="ds1")
    assert r.valid


# ---- validate_query integration -------------------------------------------


async def test_validate_query_runs_dry_run_when_config_enabled():
    stub, fake = _explain_returns({"status": {"code": 30005, "detail": "Unknown column 'x'"}})
    with _cfg(layer3=True), stub:
        r = await validate_query("mysql", "SELECT x FROM users LIMIT 1", datasource_name="ds1")
    assert not r.valid
    assert r.layer == "dryrun"
    assert fake.last_call[0].startswith("EXPLAIN ")


async def test_validate_query_skips_dry_run_when_config_disabled():
    stub, fake = _explain_returns({"status": {"code": 30005, "detail": "never reached"}})
    with _cfg(layer3=False), stub:
        r = await validate_query("mysql", "SELECT id FROM users LIMIT 1", datasource_name="ds1")
    assert r.valid
    assert fake.last_call is None


async def test_validate_query_skips_dry_run_when_earlier_layer_fails():
    stub, fake = _explain_returns({"status": {"code": 0}})
    with _cfg(layer3=True), stub:
        # ILIKE is rejected by Layer 1 — we must not spend a dry-run round-trip.
        r = await validate_query(
            "mysql",
            "SELECT * FROM users WHERE name ILIKE 'a%' LIMIT 1",
            datasource_name="ds1",
        )
    assert not r.valid
    assert r.layer == "heuristic"
    assert fake.last_call is None


async def test_validate_query_skips_dry_run_without_datasource_name():
    stub, fake = _explain_returns({"status": {"code": 30005, "detail": "bad"}})
    with _cfg(layer3=True), stub:
        r = await validate_query("mysql", "SELECT id FROM users LIMIT 1")
    assert r.valid
    assert fake.last_call is None


async def test_validate_query_influxdb_no_longer_dry_runs():
    # InfluxDB previously had a local existence check. That's been removed —
    # the validator now only runs Layer 0/1/2 for InfluxDB.
    r = await validate_query(
        "influxdb",
        'SELECT "v" FROM "anything" WHERE time > now() - 1h LIMIT 1',
        datasource_name="ds1",
    )
    assert r.valid, r.errors
