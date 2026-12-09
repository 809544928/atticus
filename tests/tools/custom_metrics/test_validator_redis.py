"""Unit tests for Redis-specific validation + autocorrection.

Three surfaces are exercised:

1. :func:`validator_redis.validate_redis` — direct call (whitelist,
   ``CLUSTER`` subcommand, arity).
2. :func:`validator_rules.validate_safety` with ``db_type="redis"`` —
   confirms the dispatch wires through to ``validate_redis``.
3. :func:`query_validator.validate_query` end-to-end — confirms layer 0
   short-circuit + ``corrected_query`` injection (KEYS → SCAN).
"""

from __future__ import annotations

import pytest

from atticus.tools.custom_metrics.query_validator import validate_query
from atticus.tools.custom_metrics.validator_autocorrect import auto_correct
from atticus.tools.custom_metrics.validator_redis import (
    READ_WHITELIST,
    tokenize,
    validate_redis,
)
from atticus.tools.custom_metrics.validator_rules import validate_safety

# ---------------------------------------------------------------------------
# tokenize — alert-compatible behaviour
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("GET foo", ["GET", "foo"]),
        ("  GET   foo  ", ["GET", "foo"]),
        ("SCAN 0 MATCH order:* COUNT 100", ["SCAN", "0", "MATCH", "order:*", "COUNT", "100"]),
        ('HGET "user:1001" "name"', ["HGET", "user:1001", "name"]),
        ("HGET 'a b' 'c d'", ["HGET", "a b", "c d"]),
        ("", []),
        ("   ", []),
    ],
)
def test_tokenize_matches_alert_behaviour(raw, expected):
    assert tokenize(raw) == expected


# ---------------------------------------------------------------------------
# Whitelist + KEYS-special-case
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "cmd",
    ["SET k v", "DEL k", "FLUSHDB", "FLUSHALL", "CONFIG GET *", "EVAL 'x' 0", "SCRIPT LOAD 'x'"],
)
def test_validate_redis_rejects_writes_and_dangerous(cmd):
    res = validate_redis(cmd)
    assert not res.valid
    assert any("not allowed" in e for e in res.errors)


def test_validate_redis_rejects_keys_with_specific_hint():
    res = validate_redis("KEYS user:*")
    assert not res.valid
    assert any("KEYS" in e for e in res.errors)
    assert any("SCAN" in h for h in res.hints), "Should teach the SCAN replacement"


@pytest.mark.parametrize(
    "cmd",
    [
        "GET foo",
        "MGET a b c",
        "HGETALL user:1001",
        "HGET user:1001 name",
        "HMGET user:1001 a b",
        "LRANGE queue:tasks 0 9",
        "LLEN queue:tasks",
        "SMEMBERS tag:set",
        "SCARD tag:set",
        "ZRANGE leaderboard 0 -1",
        "ZSCORE leaderboard alice",
        "SCAN 0",
        "SCAN 0 MATCH order:* COUNT 100",
        "HSCAN user:1001 0",
        "TYPE foo",
        "TTL foo",
        "PTTL foo",
        "EXISTS foo bar",
        "DBSIZE",
        "STRLEN foo",
    ],
)
def test_validate_redis_accepts_whitelisted_commands(cmd):
    res = validate_redis(cmd)
    assert res.valid, f"{cmd!r} should be accepted: errors={res.errors}"


@pytest.mark.parametrize(
    "cmd",
    ["CLUSTER INFO", "CLUSTER NODES", "CLUSTER SLOTS", "CLUSTER SHARDS"],
)
def test_validate_redis_cluster_readonly_subcommands(cmd):
    assert validate_redis(cmd).valid


@pytest.mark.parametrize(
    "cmd",
    ["CLUSTER FORGET abc", "CLUSTER MEET 1.2.3.4 6379", "CLUSTER", "CLUSTER FAILOVER"],
)
def test_validate_redis_cluster_rejects_non_readonly_subcommands(cmd):
    res = validate_redis(cmd)
    assert not res.valid
    assert any("CLUSTER" in e for e in res.errors)


# ---------------------------------------------------------------------------
# Arity
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "cmd",
    [
        "GET",  # missing key
        "HGET user:1",  # missing field
        "LRANGE queue 0",  # missing stop
        "MGET",  # variadic but min 1 key
        "SCAN",  # missing cursor
        "ZSCORE leaderboard",  # missing member
    ],
)
def test_validate_redis_rejects_too_few_args(cmd):
    res = validate_redis(cmd)
    assert not res.valid


def test_validate_redis_rejects_empty():
    assert not validate_redis("").valid
    assert not validate_redis("   ").valid


# ---------------------------------------------------------------------------
# Whitelist surface
# ---------------------------------------------------------------------------


def test_read_whitelist_count_matches_alert():
    """Sanity: the whitelist should match alert's 25-command surface
    (24 explicit reads + CLUSTER). If alert adds/removes a command,
    update READ_WHITELIST and bump this count."""
    assert len(READ_WHITELIST) == 25


# ---------------------------------------------------------------------------
# validate_safety dispatch
# ---------------------------------------------------------------------------


def test_validate_safety_dispatches_to_redis():
    res = validate_safety("redis", "DEL key")
    assert not res.valid
    assert any("redis command not allowed" in e for e in res.errors)


def test_validate_safety_redis_accepts_get():
    assert validate_safety("redis", "GET foo").valid


# ---------------------------------------------------------------------------
# autocorrect — KEYS → SCAN
# ---------------------------------------------------------------------------


def test_autocorrect_keys_pattern_to_scan():
    fixed = auto_correct("redis", "KEYS user:*", errors=[])
    assert fixed == "SCAN 0 MATCH user:* COUNT 100"


def test_autocorrect_keys_lowercase_normalized():
    fixed = auto_correct("redis", "keys order:*", errors=[])
    assert fixed == "SCAN 0 MATCH order:* COUNT 100"


def test_autocorrect_no_change_for_get():
    assert auto_correct("redis", "GET foo", errors=[]) is None


def test_autocorrect_idempotent_on_already_corrected():
    """Applying autocorrect to a SCAN command is a no-op."""
    assert auto_correct("redis", "SCAN 0 MATCH user:* COUNT 100", errors=[]) is None


# ---------------------------------------------------------------------------
# End-to-end via validate_query
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_validate_query_redis_keys_returns_corrected_query():
    res = await validate_query("redis", "KEYS user:*")
    assert not res.valid
    assert res.layer == "safety"
    assert res.corrected_query == "SCAN 0 MATCH user:* COUNT 100"
    assert any("SCAN" in h for h in res.hints)


@pytest.mark.asyncio
async def test_validate_query_redis_get_passes_layers():
    res = await validate_query("redis", "GET foo")
    assert res.valid


@pytest.mark.asyncio
async def test_validate_query_redis_unbalanced_brackets_in_key_is_ok():
    """Redis key patterns may include `[...]` (Redis glob char class).
    Layer 2 must NOT flag unbalanced brackets for redis."""
    res = await validate_query("redis", "GET order:[2024]")
    assert res.valid


@pytest.mark.asyncio
async def test_validate_query_redis_write_returns_no_corrected_query():
    """SET has no deterministic correction — only KEYS does."""
    res = await validate_query("redis", "SET k v")
    assert not res.valid
    assert res.layer == "safety"
    assert res.corrected_query is None
