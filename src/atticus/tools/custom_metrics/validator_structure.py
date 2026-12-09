"""Layer 2: structural validation.

Light-weight checks that don't need a full SQL parser:

- Balanced parentheses / brackets / braces
- SQL-ish queries must have FROM (MySQL; ClickHouse allows SELECT without FROM)
- PromQL rate()/irate()/increase() must have a range vector [duration]
- PromQL histogram_quantile() must use a _bucket metric
- InfluxQL WHERE quote usage sanity check

These checks are intentionally simple and prefer false negatives over
false positives — it's better to miss a structural issue than to reject
a valid query.
"""

from __future__ import annotations

import re

from atticus.tools.custom_metrics.validator_rules import RuleResult

_SELECT_ANCHOR = re.compile(r"^\s*SELECT\b", re.IGNORECASE)
_FROM_ANCHOR = re.compile(r"\bFROM\b", re.IGNORECASE)

_PROMQL_RATE_CALL = re.compile(
    r"\b(rate|irate|increase|resets)\s*\(([^)]*)\)",
    re.IGNORECASE,
)
_PROMQL_RANGE_VECTOR = re.compile(r"\[\d+\s*[smhdwy](?:[\dsmhdwy]*)\]")


def _balanced(query: str, open_ch: str, close_ch: str) -> bool:
    """Return True iff the two bracket characters are balanced, ignoring
    any occurrences inside single- or double-quoted string literals."""
    depth = 0
    i = 0
    n = len(query)
    while i < n:
        ch = query[i]
        # Skip string literals (single or double quoted). Handles simple
        # escapes like \' and doubled quotes '' → '.
        if ch in ("'", '"'):
            quote = ch
            i += 1
            while i < n:
                c2 = query[i]
                if c2 == "\\" and i + 1 < n:
                    i += 2
                    continue
                if c2 == quote:
                    if i + 1 < n and query[i + 1] == quote:
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            continue
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth < 0:
                return False
        i += 1
    return depth == 0


def validate_structure(db_type: str, query: str) -> RuleResult:
    """Layer 2: structural sanity checks."""
    errors: list[str] = []
    hints: list[str] = []

    # Redis is a command-line dialect — bracket-balance has no meaning
    # (key names like ``order:[2024]`` are perfectly legal) and the
    # whitelist + arity checks already happened in
    # :func:`validator_rules.validate_safety` ⇒ ``validate_redis``.
    # Layer 2 has nothing to add for this engine; return early to avoid
    # SQL-shaped false positives.
    if db_type == "redis":
        return RuleResult(valid=True)

    # MongoDB statements are JSON envelopes — ``json.loads`` already
    # guarantees balanced ``{}`` / ``[]`` (anything unbalanced was
    # rejected at Layer 0 by ``validate_mongodb``). Re-running the
    # quote-aware bracket scanner here would be a no-op at best and
    # could mis-flag legitimate values.
    if db_type == "mongodb":
        return RuleResult(valid=True)

    # HBase statements are JSON envelopes too — same rationale as
    # mongodb: bracket balance is enforced by Layer 0 ``json.loads``,
    # and SQL-shaped checks have no meaning here.
    if db_type == "hbase":
        return RuleResult(valid=True)

    # Universal: bracket balance.
    if not _balanced(query, "(", ")"):
        errors.append("Unbalanced parentheses")
    if not _balanced(query, "[", "]"):
        errors.append("Unbalanced square brackets")
    if not _balanced(query, "{", "}"):
        errors.append("Unbalanced curly braces")

    # SQL-ish engines: SELECT without FROM.
    if db_type in ("mysql", "hive", "lindorm"):
        if _SELECT_ANCHOR.match(query) and not _FROM_ANCHOR.search(query):
            errors.append("SELECT without FROM — did you forget the table?")
    # ClickHouse allows bare `SELECT 1+1` for expression evaluation, so we
    # intentionally don't check for FROM there.

    # PromQL: rate()/irate()/increase()/resets() require a range vector.
    if db_type == "prometheus":
        for match in _PROMQL_RATE_CALL.finditer(query):
            func = match.group(1)
            args = match.group(2)
            if not _PROMQL_RANGE_VECTOR.search(args):
                errors.append(
                    f"{func}() requires a range vector [duration] — e.g., {func}(metric[5m])"
                )

        # histogram_quantile must use a _bucket suffix metric.
        if re.search(r"\bhistogram_quantile\b", query, re.IGNORECASE):
            if "_bucket" not in query:
                errors.append(
                    "histogram_quantile() requires a _bucket suffix metric "
                    "(e.g. histogram_quantile(0.99, rate(http_duration_seconds_bucket[5m])))"
                )

    # InfluxQL: flag suspicious quote usage inside WHERE clauses (common
    # pitfall: single-quoting the tag key silently returns empty results).
    if db_type == "influxdb":
        where_match = re.search(
            r"WHERE\s+(.+?)(?:\bGROUP\b|\bORDER\b|\bLIMIT\b|\bSLIMIT\b|$)",
            query,
            re.IGNORECASE | re.DOTALL,
        )
        if where_match:
            where_body = where_match.group(1)
            # Pattern: '...' = '...'  (both operands single-quoted — key should be double-quoted)
            if re.search(r"'[^']+'\s*=\s*'[^']*'", where_body):
                hints.append(
                    "InfluxQL quote usage: keys should be double-quoted, "
                    "values single-quoted — \"tag\" = 'value'"
                )

    return RuleResult(valid=len(errors) == 0, errors=errors, hints=hints)
