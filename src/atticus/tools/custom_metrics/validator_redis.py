"""Redis-specific static validation.

Lives in its own module (rather than the SQL-oriented
:mod:`atticus.tools.custom_metrics.validator_rules`) because Redis is a
command-string dialect, not a SQL-ish text — its rules don't fit the
``GRAMMAR_RULES`` regex table format.

Mirrors alert-core ``RedisQueryExecutorV2``:

- 25-command read-only whitelist (any other first token is rejected,
  including reflex errors like ``SET`` / ``DEL`` / ``KEYS`` / ``EVAL``).
- ``CLUSTER`` only allows read-only introspection subcommands.
- Minimal arg-count check per command (catches ``HGET k`` style
  mistakes before sending to alert).

Error messages are intentionally aligned with alert's wording so the LLM
sees the same error shape from local-reject and remote-reject paths.
The ``hints`` list carries the educational payload (whitelist enum,
``KEYS`` → ``SCAN`` correction guidance) — :func:`validate_safety`
splices these into the agent-visible rejection payload.
"""

from __future__ import annotations

from atticus.tools.custom_metrics.validator_rules import RuleResult

# ---------------------------------------------------------------------------
# Whitelists & arity table
# ---------------------------------------------------------------------------

# 25-command read-only whitelist — exact mirror of alert-core
# ``RedisQueryExecutorV2.READ_WHITELIST``. Adding a command here without
# adding it on the alert side will pass local validation only to be
# rejected remotely.
READ_WHITELIST: frozenset[str] = frozenset(
    {
        "GET",
        "MGET",
        "STRLEN",
        "HGET",
        "HMGET",
        "HGETALL",
        "HKEYS",
        "HLEN",
        "LRANGE",
        "LLEN",
        "SMEMBERS",
        "SCARD",
        "ZRANGE",
        "ZCARD",
        "ZSCORE",
        "SCAN",
        "HSCAN",
        "SSCAN",
        "ZSCAN",
        "TYPE",
        "TTL",
        "PTTL",
        "EXISTS",
        "DBSIZE",
        "CLUSTER",
    }
)

# Read-only CLUSTER subcommands. Mirrors alert
# ``CLUSTER_READONLY_SUBCMDS``. ``SHARDS`` is recognized but alert may
# fail it on jedis 2.9.0 — we still allow it locally so the user gets
# the explicit downstream message.
CLUSTER_READONLY_SUBCMDS: frozenset[str] = frozenset(
    {
        "INFO",
        "NODES",
        "SLOTS",
        "SHARDS",
    }
)

# Minimum total token count per command (command name itself counts as
# one token). Conservative — picks the tightest required arity from the
# Redis spec so we only reject obvious mistakes, not idiosyncratic-but-
# valid forms (e.g. ``SCAN`` with optional MATCH/COUNT).
_MIN_TOKENS: dict[str, int] = {
    # No args (just the command name)
    "DBSIZE": 1,
    # cursor
    "SCAN": 2,
    # 1 key
    "GET": 2,
    "STRLEN": 2,
    "TYPE": 2,
    "TTL": 2,
    "PTTL": 2,
    "HGETALL": 2,
    "HKEYS": 2,
    "HLEN": 2,
    "LLEN": 2,
    "SMEMBERS": 2,
    "SCARD": 2,
    "ZCARD": 2,
    # 1+ keys (variadic — at least 1 required)
    "MGET": 2,
    "EXISTS": 2,
    # key + field
    "HGET": 3,
    "ZSCORE": 3,
    # key + field+ (variadic — at least 1 field required)
    "HMGET": 3,
    # key + cursor
    "HSCAN": 3,
    "SSCAN": 3,
    "ZSCAN": 3,
    # key + start + stop
    "LRANGE": 4,
    "ZRANGE": 4,
    # subcommand (read-only ones enforced separately above)
    "CLUSTER": 2,
}


# ---------------------------------------------------------------------------
# Tokenizer (alert-compatible)
# ---------------------------------------------------------------------------


def tokenize(statement: str) -> list[str]:
    """Whitespace-split with single/double-quoted token support.

    Mirrors alert ``RedisQueryExecutorV2.tokenize`` — no escape handling,
    a closing quote ends the token. Used both for the safety whitelist
    check and the arg-count check so atticus and alert agree on what
    "first token" / "argument count" means.
    """
    if not statement:
        return []
    tokens: list[str] = []
    i = 0
    n = len(statement)
    while i < n:
        ch = statement[i]
        if ch.isspace():
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            start = i + 1
            i += 1
            while i < n and statement[i] != quote:
                i += 1
            tokens.append(statement[start:i])
            if i < n:
                i += 1  # skip closing quote
        else:
            start = i
            while i < n and not statement[i].isspace():
                i += 1
            tokens.append(statement[start:i])
    return tokens


# ---------------------------------------------------------------------------
# Educational hint builders
# ---------------------------------------------------------------------------


def _whitelist_hint() -> str:
    """One-line whitelist enumeration for the rejection ``hints`` list."""
    return (
        "Read-only whitelist: GET, MGET, STRLEN, "
        "HGET, HMGET, HGETALL, HKEYS, HLEN, "
        "LRANGE, LLEN, SMEMBERS, SCARD, "
        "ZRANGE, ZCARD, ZSCORE, "
        "SCAN, HSCAN, SSCAN, ZSCAN, "
        "TYPE, TTL, PTTL, EXISTS, DBSIZE, "
        "CLUSTER {INFO|NODES|SLOTS}."
    )


def _keys_hint() -> str:
    return (
        "KEYS is forbidden — use `SCAN 0 MATCH <pattern> COUNT <N>` "
        "instead. In cluster mode alert auto-fans-out across masters "
        "and returns cursor=0 when done (capped at 1000 keys)."
    )


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def validate_redis(statement: str) -> RuleResult:
    """Static validation for a Redis statement.

    Returns:
        :class:`RuleResult` — invalid when the first token is not in the
        whitelist, when ``CLUSTER`` is followed by a non-read-only
        subcommand, or when the statement has fewer tokens than the
        command's required arity. ``hints`` carry the corrective
        guidance (whitelist enumeration, ``KEYS`` → ``SCAN`` migration).
    """
    if not isinstance(statement, str) or not statement.strip():
        return RuleResult(
            valid=False,
            errors=["redis statement is empty"],
            hints=[_whitelist_hint()],
        )

    tokens = tokenize(statement)
    if not tokens:
        return RuleResult(
            valid=False,
            errors=["redis statement is empty"],
            hints=[_whitelist_hint()],
        )

    cmd = tokens[0].upper()

    # Special-case ``KEYS`` for the most useful correction hint. Alert
    # rejects it under the generic "command not allowed" path; we add a
    # ``KEYS``-specific hint because it's the LLM's #1 reflex mistake.
    if cmd == "KEYS":
        return RuleResult(
            valid=False,
            errors=["redis command not allowed (write/dangerous operations are prohibited): KEYS"],
            hints=[_keys_hint()],
        )

    if cmd not in READ_WHITELIST:
        return RuleResult(
            valid=False,
            errors=[
                f"redis command not allowed (write/dangerous operations are prohibited): {cmd}"
            ],
            hints=[_whitelist_hint()],
        )

    if cmd == "CLUSTER":
        sub = tokens[1].upper() if len(tokens) > 1 else ""
        if sub not in CLUSTER_READONLY_SUBCMDS:
            return RuleResult(
                valid=False,
                errors=[
                    "redis CLUSTER subcommand not allowed "
                    "(read-only INFO/NODES/SLOTS/SHARDS only): "
                    f"{sub or '<missing>'}"
                ],
            )

    min_tokens = _MIN_TOKENS.get(cmd)
    if min_tokens is not None and len(tokens) < min_tokens:
        return RuleResult(
            valid=False,
            errors=[
                f"redis statement is missing argument at position {len(tokens)}, got: {tokens}"
            ],
        )

    return RuleResult(valid=True)
