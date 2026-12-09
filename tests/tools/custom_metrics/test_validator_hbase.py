"""Unit tests for HBase-specific validation + autocorrection.

Surfaces exercised:

1. :func:`validator_hbase.validate_hbase` — direct call covering
   the five classes of error: parse failure, write-keys, unsupported
   ops, missing rowKey for ``op="get"``, missing ``table``, and
   light type-shape mistakes (columns / limit / namespace / startRow).
2. :func:`validator_rules.validate_safety` with ``db_type="hbase"``
   — confirms the dispatcher wires through.
3. :func:`validator_autocorrect.auto_correct` — scan-mode default
   ``limit`` injection + idempotency + non-scan / get / list non-touch.
4. :func:`query_validator.validate_query` end-to-end — Layer 0
   short-circuit and ``corrected_query`` propagation.

Mirrors test_validator_mongodb.py structure intentionally: same
parametrize-first style, same import surface, same end-to-end test.
"""

from __future__ import annotations

import json

import pytest

from atticus.tools.custom_metrics.query_validator import validate_query
from atticus.tools.custom_metrics.validator_autocorrect import auto_correct
from atticus.tools.custom_metrics.validator_hbase import (
    READ_OPS,
    WRITE_KEYS,
    validate_hbase,
)
from atticus.tools.custom_metrics.validator_rules import validate_safety

# ---------------------------------------------------------------------------
# Happy paths
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "statement",
    [
        # Explicit op = get with rowKey.
        '{"op":"get", "table":"users", "rowKey":"u_1001"}',
        '{"op":"get", "table":"ns:users", "rowKey":"u_1", "columns":["cf:name", "cf:age"]}',
        # Explicit op = scan, with and without filters.
        '{"op":"scan", "table":"users", "limit":10}',
        '{"op":"scan", "table":"users", "startRow":"a", "stopRow":"b", "limit":50}',
        # Explicit op = count.
        '{"op":"count", "table":"users", "startRow":"a", "stopRow":"b"}',
        # No-table ops.
        '{"op":"list"}',
        '{"op":"list", "namespace":"default"}',
        '{"op":"list_namespaces"}',
        # describe is allowed (alert allows it; we just don't teach it).
        '{"op":"describe", "table":"users"}',
        # Inferred op: rowKey present → get.
        '{"table":"users", "rowKey":"u_1"}',
        # Inferred op: rowKey absent → scan.
        '{"table":"users", "limit":5}',
        # ``type`` is the alternate spelling alert resolveOp accepts.
        '{"type":"scan", "table":"users", "limit":10}',
        # cf:* wildcard form.
        '{"op":"scan", "table":"users", "columns":["cf:*"], "limit":1}',
    ],
)
def test_validate_hbase_happy_path(statement: str) -> None:
    result = validate_hbase(statement)
    assert result.valid, f"expected valid, got errors={result.errors}"
    assert result.errors == []


# ---------------------------------------------------------------------------
# Parse / shape errors
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "statement, expected_fragment",
    [
        ("", "empty"),
        ("   ", "empty"),
        ("not json", "not valid JSON"),
        ("{unclosed", "not valid JSON"),
        # Top-level array — alert dispatches by an "op" object key.
        ("[]", "must be a JSON object at top level"),
        # Top-level scalar.
        ("42", "must be a JSON object at top level"),
    ],
)
def test_validate_hbase_parse_errors(statement: str, expected_fragment: str) -> None:
    result = validate_hbase(statement)
    assert not result.valid
    joined = " | ".join(result.errors)
    assert expected_fragment in joined, joined


# ---------------------------------------------------------------------------
# Write-keys blacklist
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("write_key", sorted(WRITE_KEYS))
def test_validate_hbase_rejects_write_keys(write_key: str) -> None:
    """Every key in alert WRITE_KEYS must be rejected at top level."""
    statement = json.dumps({"table": "t", write_key: {}})
    result = validate_hbase(statement)
    assert not result.valid
    joined = " | ".join(result.errors)
    assert "write operation" in joined
    assert write_key in joined


# ---------------------------------------------------------------------------
# Op whitelist
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_op",
    ["upsert", "putAll", "replace", "drop", "create", "anything"],
)
def test_validate_hbase_rejects_unknown_op(bad_op: str) -> None:
    statement = json.dumps({"op": bad_op, "table": "t"})
    result = validate_hbase(statement)
    assert not result.valid
    joined = " | ".join(result.errors)
    assert "read-only ops" in joined
    assert bad_op in joined


@pytest.mark.parametrize("op", sorted(READ_OPS))
def test_validate_hbase_accepts_each_read_op(op: str) -> None:
    """Every op in alert READ_OPS reaches a non-op-rejection state.

    Some still fail downstream (get without rowKey, scan/count/etc.
    without table), but the *op* itself must pass the whitelist —
    that's what this test pins.
    """
    statement = json.dumps({"op": op, "table": "t", "rowKey": "k"})
    result = validate_hbase(statement)
    # Valid for every read op when minimal required fields are filled.
    assert result.valid, f"op={op} errors={result.errors}"


# ---------------------------------------------------------------------------
# get-without-rowKey
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "statement",
    [
        '{"op":"get", "table":"t"}',
        '{"op":"get", "table":"t", "rowKey":""}',
        '{"op":"get", "table":"t", "rowKey":"   "}',
    ],
)
def test_validate_hbase_get_requires_rowkey(statement: str) -> None:
    result = validate_hbase(statement)
    assert not result.valid
    joined = " | ".join(result.errors)
    assert 'op="get"' in joined
    assert "rowKey" in joined


# ---------------------------------------------------------------------------
# table required (except for list / list_namespaces)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "statement",
    [
        '{"op":"scan"}',
        '{"op":"count"}',
        '{"op":"describe"}',
        '{"rowKey":"u"}',
        '{"limit":10}',
    ],
)
def test_validate_hbase_table_required(statement: str) -> None:
    result = validate_hbase(statement)
    assert not result.valid
    joined = " | ".join(result.errors)
    assert '"table"' in joined


# ---------------------------------------------------------------------------
# Type-shape errors
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "statement, fragment",
    [
        # columns must be array of strings.
        ('{"op":"scan", "table":"t", "columns":"cf:q"}', '"columns"'),
        ('{"op":"scan", "table":"t", "columns":[1, 2]}', "columns[0]"),
        # limit shape.
        ('{"op":"scan", "table":"t", "limit":"10"}', '"limit"'),
        ('{"op":"scan", "table":"t", "limit":-1}', '"limit"'),
        ('{"op":"scan", "table":"t", "limit":true}', '"limit"'),
        # String-typed fields that arrive as wrong type.
        ('{"op":"scan", "table":"t", "startRow":123}', '"startRow"'),
        ('{"op":"scan", "table":"t", "stopRow":[]}', '"stopRow"'),
        ('{"op":"get", "table":"t", "rowKey":42}', '"rowKey"'),
        ('{"op":"list", "namespace":99}', '"namespace"'),
    ],
)
def test_validate_hbase_type_shape(statement: str, fragment: str) -> None:
    result = validate_hbase(statement)
    assert not result.valid
    joined = " | ".join(result.errors)
    assert fragment in joined, joined


# ---------------------------------------------------------------------------
# Dispatcher wiring
# ---------------------------------------------------------------------------


def test_validate_safety_dispatches_to_hbase() -> None:
    """``validate_safety(db_type="hbase", ...)`` must route to validate_hbase.

    Easier to assert by feeding a write-key statement and confirming
    the alert-style rejection wording appears — that wording is unique
    to validator_hbase.
    """
    result = validate_safety("hbase", '{"table":"t", "put":{}}')
    assert not result.valid
    joined = " | ".join(result.errors)
    assert "write operation" in joined


# ---------------------------------------------------------------------------
# Autocorrect
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "statement, expects_limit",
    [
        # Explicit scan, no limit → injected.
        ('{"op":"scan", "table":"t"}', True),
        # Explicit scan with startRow but no limit → injected.
        ('{"op":"scan", "table":"t", "startRow":"a"}', True),
        # Inferred scan (no rowKey, no op) → injected.
        ('{"table":"t"}', True),
        # Already has limit → untouched.
        ('{"op":"scan", "table":"t", "limit":5}', False),
        # Get / count / list / describe → untouched even without limit.
        ('{"op":"get", "table":"t", "rowKey":"k"}', False),
        ('{"op":"count", "table":"t"}', False),
        ('{"op":"list"}', False),
        ('{"op":"describe", "table":"t"}', False),
        # ``type`` alias for op → still recognised as scan.
        ('{"type":"scan", "table":"t"}', True),
    ],
)
def test_autocorrect_hbase_scan_limit(statement: str, expects_limit: bool) -> None:
    corrected = auto_correct("hbase", statement, errors=[])
    if expects_limit:
        assert corrected is not None, statement
        spec = json.loads(corrected)
        assert spec.get("limit") == 200, corrected
    else:
        # Untouched — auto_correct returns None when nothing changed.
        assert corrected is None, corrected


def test_autocorrect_hbase_idempotent() -> None:
    once = auto_correct("hbase", '{"op":"scan", "table":"t"}', errors=[])
    assert once is not None
    twice = auto_correct("hbase", once, errors=[])
    # Second pass is a no-op — limit is already in place.
    assert twice is None


def test_autocorrect_hbase_skips_table_missing() -> None:
    """When ``table`` is missing the statement is too broken to fix.

    Validator must drive that rewrite — autocorrect must not paper
    over the missing required field by injecting a limit.
    """
    corrected = auto_correct("hbase", '{"op":"scan"}', errors=[])
    assert corrected is None


def test_autocorrect_hbase_skips_unparseable() -> None:
    corrected = auto_correct("hbase", "not json", errors=[])
    assert corrected is None


# ---------------------------------------------------------------------------
# End-to-end: validate_query
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_validate_query_hbase_layer0_rejection() -> None:
    """Layer 0 rejection (write-key) must short-circuit and surface
    a hbase-flavoured error, no dry-run attempted."""
    result = await validate_query("hbase", '{"table":"t", "put":{}}')
    assert not result.valid
    joined = " | ".join(result.errors)
    assert "write operation" in joined


@pytest.mark.asyncio
async def test_validate_query_hbase_autocorrect_propagates() -> None:
    """A scan missing ``limit`` passes Layer 0 validation; downstream
    may surface the corrected form via ``corrected_query``. We assert
    that *if* a correction is present, the limit was populated."""
    result = await validate_query("hbase", '{"op":"scan", "table":"t"}')
    assert result.valid, result.errors
    if result.corrected_query is not None:
        spec = json.loads(result.corrected_query)
        assert spec.get("limit") == 200
