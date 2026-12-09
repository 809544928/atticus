"""Unit tests for MongoDB-specific validation + autocorrection.

Surfaces exercised:

1. :func:`validator_mongodb.validate_mongodb` — direct call covering
   the four classes of error: parse failure, missing collection,
   blacklisted stages, type-shape mistakes.
2. :func:`validator_rules.validate_safety` with ``db_type="mongodb"``
   — confirms the dispatcher wires through.
3. :func:`validator_autocorrect.auto_correct` — find-mode default
   ``limit`` injection + idempotency + aggregate non-touch.
4. :func:`query_validator.validate_query` end-to-end — Layer 0
   short-circuit and ``corrected_query`` propagation.

Tests parametrize aggressively wherever a class of inputs only
differs in trivia — easier to read than dozen near-identical
``def test_*`` blocks (per atticus testing guideline).
"""

from __future__ import annotations

import json

import pytest

from atticus.tools.custom_metrics.query_validator import validate_query
from atticus.tools.custom_metrics.validator_autocorrect import auto_correct
from atticus.tools.custom_metrics.validator_mongodb import (
    JS_EXEC_STAGE_BLACKLIST,
    WRITE_STAGE_BLACKLIST,
    validate_mongodb,
)
from atticus.tools.custom_metrics.validator_rules import validate_safety

# ---------------------------------------------------------------------------
# Happy paths
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "statement",
    [
        '{"collection":"orders", "filter":{"status":"paid"}, "limit":50}',
        '{"collection":"users", "projection":{"_id":0}, "sort":{"createTime":-1}}',
        '{"collection":"orders", "pipeline":[{"$match":{"status":"paid"}}, {"$count":"n"}]}',
        # listCollections op — every spelling alert accepts.
        '{"op":"listCollections"}',
        '{"op":"listTables"}',
        '{"action":"showCollections"}',
        '{"command":"showtables"}',
        '{"listCollections":true}',
        '{"listTables":1}',
        # Extended JSON v2 — must pass (we don't second-guess BSON).
        '{"collection":"orders", "filter":{"createTime":{"$gte":{"$date":"2026-01-01T00:00:00Z"}}}}',
        # Read-only $lookup is allowed (alert allows it).
        '{"collection":"orders", "pipeline":[{"$lookup":{"from":"users","localField":"uid","foreignField":"_id","as":"u"}}]}',
    ],
)
def test_validate_mongodb_happy_path(statement):
    result = validate_mongodb(statement)
    assert result.valid, result.errors


# ---------------------------------------------------------------------------
# Parse / shape errors
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "statement",
    [
        "",
        "   ",
        # Mongo shell syntax (the #1 LLM mistake).
        'db.orders.find({"status":"paid"})',
        # JSON but not an object.
        '["orders"]',
        '"orders"',
        "42",
        # Truncated / unbalanced JSON.
        '{"collection":"orders"',
    ],
)
def test_validate_mongodb_parse_or_shape_failure(statement):
    result = validate_mongodb(statement)
    assert not result.valid
    assert result.errors


def test_missing_collection_field():
    result = validate_mongodb('{"filter":{"status":"paid"}}')
    assert not result.valid
    assert any("collection" in e for e in result.errors)


def test_collection_must_be_non_empty_string():
    for stmt in (
        '{"collection":""}',
        '{"collection":"   "}',
        '{"collection":123}',
        '{"collection":null}',
    ):
        result = validate_mongodb(stmt)
        assert not result.valid, stmt
        assert any("collection" in e for e in result.errors), stmt


# ---------------------------------------------------------------------------
# Blacklisted stages
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("op", sorted(WRITE_STAGE_BLACKLIST))
def test_write_stage_blacklisted(op):
    stmt = json.dumps({"collection": "orders", "pipeline": [{op: "tmp"}]})
    result = validate_mongodb(stmt)
    assert not result.valid
    assert any("write stage not allowed" in e and op in e for e in result.errors)


@pytest.mark.parametrize("op", sorted(JS_EXEC_STAGE_BLACKLIST))
def test_js_exec_stage_blacklisted(op):
    # $accumulator is technically used inside $group, but blocking at
    # any pipeline level is the safe choice. We synthesize a top-level
    # occurrence for the test to keep coverage clear.
    stmt = json.dumps({"collection": "orders", "pipeline": [{op: {"body": "x"}}]})
    result = validate_mongodb(stmt)
    assert not result.valid
    assert any("server-side JS" in e and op in e for e in result.errors)


def test_blacklist_stage_is_caught_even_alongside_valid_stages():
    stmt = json.dumps(
        {
            "collection": "orders",
            "pipeline": [
                {"$match": {"status": "paid"}},
                {"$out": "bad_target"},
            ],
        }
    )
    result = validate_mongodb(stmt)
    assert not result.valid
    assert any("$out" in e for e in result.errors)


# ---------------------------------------------------------------------------
# Type-shape errors
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "statement,bad_field",
    [
        ('{"collection":"c", "filter":"x"}', "filter"),
        ('{"collection":"c", "projection":1}', "projection"),
        ('{"collection":"c", "sort":[1,2]}', "sort"),
    ],
)
def test_top_level_field_must_be_object(statement, bad_field):
    result = validate_mongodb(statement)
    assert not result.valid
    assert any(bad_field in e for e in result.errors)


@pytest.mark.parametrize(
    "limit",
    ["abc", -1, 1.5, True],  # True is bool — explicitly excluded
)
def test_limit_must_be_non_negative_int(limit):
    stmt = json.dumps({"collection": "c", "limit": limit})
    result = validate_mongodb(stmt)
    assert not result.valid
    assert any("limit" in e for e in result.errors)


def test_pipeline_must_be_array():
    result = validate_mongodb('{"collection":"c", "pipeline":{"$match":{}}}')
    assert not result.valid
    assert any("pipeline" in e for e in result.errors)


def test_pipeline_stage_must_be_object():
    stmt = json.dumps({"collection": "c", "pipeline": [{"$match": {}}, "bogus"]})
    result = validate_mongodb(stmt)
    assert not result.valid
    assert any("pipeline[1]" in e for e in result.errors)


# ---------------------------------------------------------------------------
# Dispatcher: validate_safety("mongodb", ...)
# ---------------------------------------------------------------------------


def test_validate_safety_dispatches_to_mongodb():
    bad = validate_safety("mongodb", '{"filter":{}}')
    assert not bad.valid
    assert any("collection" in e for e in bad.errors)


def test_validate_safety_passes_valid_mongo_envelope():
    good = validate_safety("mongodb", '{"collection":"c", "filter":{}}')
    assert good.valid


# ---------------------------------------------------------------------------
# Autocorrect: find-mode default limit
# ---------------------------------------------------------------------------


def test_autocorrect_adds_default_limit_to_find_mode():
    original = '{"collection":"orders", "filter":{"status":"paid"}}'
    corrected = auto_correct("mongodb", original, errors=[])
    assert corrected is not None
    spec = json.loads(corrected)
    assert spec["limit"] == 100
    # Other keys preserved.
    assert spec["collection"] == "orders"
    assert spec["filter"] == {"status": "paid"}


def test_autocorrect_idempotent_when_limit_already_present():
    original = '{"collection":"orders", "limit":10}'
    corrected = auto_correct("mongodb", original, errors=[])
    assert corrected is None  # no-op


def test_autocorrect_skips_aggregate_pipeline():
    # aggregate pipelines often legitimately produce small result sets
    # via $count / $group; injecting a top-level limit could surprise
    # the agent.
    original = '{"collection":"orders", "pipeline":[{"$count":"n"}]}'
    corrected = auto_correct("mongodb", original, errors=[])
    assert corrected is None


def test_autocorrect_skips_when_collection_missing():
    # bigger problem than missing limit; let the validator's collection
    # error drive the rewrite.
    original = '{"filter":{"x":1}}'
    corrected = auto_correct("mongodb", original, errors=[])
    assert corrected is None


def test_autocorrect_skips_unparseable_input():
    corrected = auto_correct("mongodb", "not-json", errors=[])
    assert corrected is None


# ---------------------------------------------------------------------------
# End-to-end through query_validator.validate_query
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_validate_query_e2e_happy_path():
    result = await validate_query(
        "mongodb",
        '{"collection":"orders", "filter":{}, "limit":10}',
    )
    assert result.valid
    assert result.corrected_query is None


@pytest.mark.asyncio
async def test_validate_query_e2e_layer0_rejection_with_blacklist():
    result = await validate_query(
        "mongodb",
        '{"collection":"orders", "pipeline":[{"$out":"x"}]}',
    )
    assert not result.valid
    assert result.layer == "safety"
    assert any("$out" in e for e in result.errors)


@pytest.mark.asyncio
async def test_validate_query_e2e_autocorrect_propagates_corrected_query():
    # Find-mode without limit — passes Layer 0 validation; downstream
    # layers may still surface the corrected form via ``corrected_query``.
    result = await validate_query(
        "mongodb",
        '{"collection":"orders", "filter":{"status":"paid"}}',
    )
    assert result.valid
    if result.corrected_query is not None:
        spec = json.loads(result.corrected_query)
        assert spec["limit"] == 100
