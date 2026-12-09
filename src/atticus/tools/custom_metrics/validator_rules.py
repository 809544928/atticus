"""Layer 0 (safety) + Layer 1 (heuristic) validation rules.

ADDING NEW RULES
----------------
When you discover a new cross-dialect confusion or safety pattern, add a
single tuple to the right bucket below:

    DANGEROUS_PATTERNS:  add (r"pattern", "why this is unsafe")
    GRAMMAR_RULES[db]["reject"]:
                         add (r"pattern", "what's wrong, what to use instead")
    GRAMMAR_RULES[db]["require"]:
                         add (r"pattern", "what's required and why")
    GRAMMAR_RULES[db]["require_if_aggregate"]:
                         add (r"pattern", "...")  # only checked when query has aggregates

Rules are purely declarative. Adding a rule = adding one tuple.
No changes needed in validator logic or agent prompts.

Example — LLM uses PostgreSQL's :: cast syntax in ClickHouse:
    GRAMMAR_RULES["clickhouse"]["reject"].append(
        (r"::\\w+", "Use toType() functions for casting, not PostgreSQL :: syntax"),
    )

All rule patterns are applied with ``re.IGNORECASE`` by default. When a rule
is inherently case-sensitive (e.g. a function name that the DB itself treats
as case-sensitive, like ClickHouse ``now()`` vs ``NOW()``), wrap the pattern
in ``(?-i:...)`` to locally disable IGNORECASE.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass(frozen=True)
class RuleResult:
    """Lightweight result returned by rule-set validators in this module.

    Separate from ``ValidationResult`` in ``query_validator.py`` to keep this
    module free of upward imports.
    """

    valid: bool
    errors: list[str] = field(default_factory=list)
    hints: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Layer 0: safety — block DDL/DML/destructive operations on all engines.
# ---------------------------------------------------------------------------
# We match a leading keyword (after optional whitespace / comments) rather
# than any occurrence of the word, to avoid false positives on keywords
# appearing inside string literals or identifiers. A final best-effort check
# also catches the keyword followed by whitespace anywhere at top level.

DANGEROUS_PATTERNS: list[tuple[str, str]] = [
    (r"^\s*DROP\s+", "DROP is a destructive DDL operation and is not allowed"),
    (r"^\s*DELETE\s+", "DELETE is a write operation and is not allowed"),
    (r"^\s*TRUNCATE\s+", "TRUNCATE is destructive and is not allowed"),
    (r"^\s*ALTER\s+", "ALTER is a DDL operation and is not allowed"),
    (r"^\s*CREATE\s+", "CREATE is a DDL operation and is not allowed"),
    (r"^\s*INSERT\s+", "INSERT is a write operation and is not allowed"),
    (r"^\s*UPDATE\s+", "UPDATE is a write operation and is not allowed"),
    (r"^\s*REPLACE\s+", "REPLACE is a write operation and is not allowed"),
    (r"^\s*GRANT\s+", "GRANT is a privilege-changing operation and is not allowed"),
    (r"^\s*REVOKE\s+", "REVOKE is a privilege-changing operation and is not allowed"),
    (r"^\s*RENAME\s+", "RENAME is a DDL operation and is not allowed"),
    # Defense-in-depth: catch chained statements that begin a write verb
    # anywhere in the string (best effort — regex can't parse SQL perfectly).
    (
        r";\s*(DROP|DELETE|TRUNCATE|ALTER|CREATE|INSERT|UPDATE|REPLACE|GRANT|REVOKE|RENAME)\b",
        "Chained write/DDL statements are not allowed",
    ),
]


def validate_safety(db_type: str, query: str) -> RuleResult:
    """Layer 0: block destructive / write operations.

    Dispatches by ``db_type``:

    - **SQL-ish engines** (clickhouse / mysql / hive / lindorm /
      influxdb / prometheus): apply the regex-based DDL/DML keyword
      blacklist below. PromQL and InfluxQL never start with these verbs
      anyway, so the cost of running the same blacklist on them is zero
      and it adds defense-in-depth against prompt-injection-style misuse.
    - **redis**: delegate to :func:`validator_redis.validate_redis` —
      Redis is a command-string dialect, the SQL keyword blacklist is
      irrelevant; the whitelist + KEYS-correction logic does the safety
      job instead.
    - **unknown / future engines**: fall back to the SQL blacklist (safe
      default — engines that genuinely accept SQL won't be impacted, and
      a new engine missing its dispatch branch fails closed on writes).
    """
    if db_type == "redis":
        # Local import to avoid a top-level cycle: validator_redis
        # imports RuleResult from this module.
        from atticus.tools.custom_metrics.validator_redis import validate_redis

        return validate_redis(query)

    if db_type == "mongodb":
        # Local import for the same cycle reason as redis above.
        from atticus.tools.custom_metrics.validator_mongodb import validate_mongodb

        return validate_mongodb(query)

    if db_type == "hbase":
        # Local import for the same cycle reason as redis above.
        from atticus.tools.custom_metrics.validator_hbase import validate_hbase

        return validate_hbase(query)

    errors: list[str] = []
    for pattern, message in DANGEROUS_PATTERNS:
        if re.search(pattern, query, re.IGNORECASE):
            errors.append(message)
            break  # One safety violation is enough; stop and report.
    return RuleResult(valid=len(errors) == 0, errors=errors)


# ---------------------------------------------------------------------------
# Layer 1: heuristic cross-dialect confusion rules (per db_type).
# ---------------------------------------------------------------------------

# Aggregate detector used by ``require_if_aggregate`` and by LIMIT exemption
# logic. Matches common aggregate functions at word boundaries.
_AGGREGATE_REGEX = re.compile(
    r"\b(COUNT|SUM|AVG|MIN|MAX|MEAN|MEDIAN|PERCENTILE|SPREAD|MODE|FIRST|LAST|"
    r"TOP|BOTTOM|QUANTILE|QUANTILES|UNIQ|UNIQEXACT|GROUPARRAY|PERCENTILE_APPROX)\s*\(",
    re.IGNORECASE,
)

# Metadata / descriptive queries that don't need LIMIT (cheap to run, small result).
_METADATA_PREFIX_REGEX = re.compile(
    r"^\s*(SHOW|DESC(RIBE)?|EXPLAIN|USE|SET)\b",
    re.IGNORECASE,
)


def _is_pure_aggregate_query(query: str) -> bool:
    """Return True if the query is a pure aggregate (one row per group) with no
    sub-select that could return detail rows.

    Used to exempt such queries from the ``require LIMIT`` rule on engines
    where unbounded detail scans are dangerous but aggregates are safe.
    """
    if not _AGGREGATE_REGEX.search(query):
        return False
    # If there is a nested SELECT, we can't easily tell whether the inner
    # query returns bounded rows — be conservative and still require LIMIT.
    # We look for SELECT after position 0 (i.e. the outermost one doesn't count).
    selects = list(re.finditer(r"\bSELECT\b", query, re.IGNORECASE))
    if len(selects) > 1:
        return False
    return True


def _is_metadata_query(query: str) -> bool:
    return bool(_METADATA_PREFIX_REGEX.match(query))


# Rule schema:
#   "reject":               always an error if the pattern MATCHES.
#   "require":              always an error if the pattern DOES NOT match.
#   "require_if_aggregate": same as "require" but only when the query has
#                           aggregates (used for engines where LIMIT is
#                           required only on detail queries).
GRAMMAR_RULES: dict[str, dict[str, list[tuple[str, str]]]] = {
    # ---------------- ClickHouse ---------------------------------------
    "clickhouse": {
        "reject": [
            (
                r"\bdate_trunc\s*\(",
                "Use toStartOfInterval() not date_trunc — that's PostgreSQL/Snowflake",
            ),
            (r"(?-i:\bCOUNT\s*\(\s*\*\s*\))", "Use count() not COUNT(*) — ClickHouse idiom"),
            (
                r"INTERVAL\s+'[^']*'",
                "No quotes around INTERVAL: INTERVAL 1 HOUR not INTERVAL '1 hour'",
            ),
            (
                r"(?-i:\bNOW\s*\(\s*\))",
                "Use now() not NOW() — ClickHouse is case-sensitive for functions",
            ),
            (r"\bDATE_FORMAT\s*\(", "DATE_FORMAT is MySQL — use formatDateTime() in ClickHouse"),
            (r"\bTIMESTAMPDIFF\s*\(", "TIMESTAMPDIFF is MySQL — use dateDiff() in ClickHouse"),
            (r"\bGROUP_CONCAT\s*\(", "GROUP_CONCAT is MySQL — use groupArray() in ClickHouse"),
            (r"::\w+", "Use toType() functions for casting, not PostgreSQL :: syntax"),
        ],
    },
    # ---------------- MySQL --------------------------------------------
    "mysql": {
        "reject": [
            (r"\bILIKE\b", "MySQL has no ILIKE — use LOWER(col) LIKE '%pattern%'"),
            (r"\bcount\s*\(\s*\)", "MySQL requires COUNT(*) or COUNT(col), not count()"),
            (r"\btoStartOf\w+\s*\(", "toStartOf* is ClickHouse — use DATE_FORMAT() in MySQL"),
            (r"\bquantile\s*\(", "quantile() is ClickHouse — MySQL has no native percentile"),
            (
                r"\bFILTER\s*\(\s*WHERE",
                "MySQL has no FILTER — use SUM(CASE WHEN ... THEN 1 ELSE 0 END)",
            ),
            (r"\barrayJoin\s*\(", "arrayJoin is ClickHouse — not available in MySQL"),
            (r"\buniq\s*\(", "uniq() is ClickHouse — use COUNT(DISTINCT col) in MySQL"),
            (r"\bformatDateTime\s*\(", "formatDateTime is ClickHouse — use DATE_FORMAT() in MySQL"),
            (r"\bINTERVAL\s+\d+\s+HOURS\b", "MySQL uses HOUR not HOURS — singular form only"),
            (r"\bINTERVAL\s+\d+\s+DAYS\b", "MySQL uses DAY not DAYS — singular form only"),
            (r"\bINTERVAL\s+\d+\s+MINUTES\b", "MySQL uses MINUTE not MINUTES — singular form only"),
            (r"\bINTERVAL\s+\d+\s+SECONDS\b", "MySQL uses SECOND not SECONDS — singular form only"),
        ],
    },
    # ---------------- Prometheus (PromQL) ------------------------------
    "prometheus": {
        "reject": [
            (r"^\s*SELECT\b", "PromQL does not use SELECT — write the expression directly"),
            (r"\bFROM\b", "PromQL does not use FROM — use metric_name{labels}"),
            (r"\bWHERE\b", 'PromQL does not use WHERE — use label matchers: metric{label="value"}'),
            (r"\bGROUP\s+BY\b", "PromQL uses 'by' or 'without' for grouping, not GROUP BY"),
            (r"\bORDER\s+BY\b", "PromQL does not have ORDER BY — use sort() or topk()"),
            (r"\bLIMIT\b", "PromQL does not have LIMIT — use topk(N, expr) to limit results"),
            (r"\bCOUNT\s*\(\s*\*\s*\)", "PromQL uses count(expr), not COUNT(*)"),
        ],
    },
    # ---------------- InfluxDB (InfluxQL) ------------------------------
    # NOTE: we intentionally do NOT require `GROUP BY time(...)` for aggregate
    # queries — InfluxQL legitimately supports aggregates that return a single
    # value over the entire WHERE-bounded range. The prompt declaration
    # nudges the agent toward `GROUP BY time()` when appropriate.
    "influxdb": {
        "reject": [
            # Single-quoted tag keys: 'key' = '...'. In InfluxQL, keys must be
            # double-quoted and values single-quoted.
            (
                r"'[^']+'\s*=\s*'[^']*'",
                "InfluxQL: double-quote KEYS, single-quote VALUES — \"tag\" = 'value'",
            ),
            (r"\bJOIN\b", "InfluxQL does not support JOINs — query measurements separately"),
            (r"\bcount\s*\(\s*\)", "InfluxQL requires COUNT(field_name), not count()"),
            (r"\bLIKE\b", "InfluxQL does not support LIKE — use regex: =~ /pattern/"),
            (r"\bCASE\s+WHEN\b", "InfluxQL does not support CASE WHEN — compute separately"),
        ],
    },
    # ---------------- Hive (HiveQL) ------------------------------------
    "hive": {
        "reject": [
            (r"\btoStartOf\w+\s*\(", "toStartOf* is ClickHouse — use date_format() in Hive"),
            (
                r"\bformatDateTime\s*\(",
                "formatDateTime is ClickHouse — use date_format() (lowercase) in Hive",
            ),
            (r"\bILIKE\b", "ILIKE is PostgreSQL — use LOWER(col) LIKE ... or RLIKE in Hive"),
            (
                r"\bquantile\s*\(",
                "quantile() is ClickHouse — use percentile_approx(col, N) in Hive",
            ),
            (r"\bLIMIT\s+\d+\s+BY\b", "LIMIT N BY is ClickHouse-only — not supported in Hive"),
            (r"\bNOW\s*\(\s*\)", "Hive has no NOW() — use current_timestamp() or unix_timestamp()"),
        ],
    },
    # ---------------- Lindorm ------------------------------------------
    "lindorm": {
        "reject": [
            (r"\btoStartOf\w+\s*\(", "toStartOf* is ClickHouse — not supported in Lindorm"),
            (r"\bformatDateTime\s*\(", "formatDateTime is ClickHouse — not supported in Lindorm"),
            (r"\bJOIN\b", "Lindorm does not support JOIN — query tables separately"),
            (r"\bWITH\s+\w+\s+AS\s*\(", "Lindorm does not support CTE (WITH ... AS ...)"),
            (r"\bOVER\s*\(", "Lindorm does not support window functions (OVER)"),
            (r"\bquantile\s*\(", "quantile() is ClickHouse — not supported in Lindorm"),
            (
                r"\bDATE_FORMAT\s*\(",
                "Lindorm has no DATE_FORMAT — use epoch arithmetic on the timestamp column",
            ),
            (r"\bINTERVAL\s+\d+\s+\w+\b", "Lindorm has no INTERVAL syntax — use epoch arithmetic"),
        ],
    },
}


# Engines that require LIMIT on detail queries (exempting pure aggregates /
# metadata). These engines' tables are typically huge.
_LIMIT_REQUIRED_ENGINES = {"clickhouse", "hive", "lindorm"}


def validate_heuristics(db_type: str, query: str) -> RuleResult:
    """Layer 1: per-engine heuristic rules (cross-dialect confusion, LIMIT enforcement)."""
    errors: list[str] = []
    hints: list[str] = []

    rules = GRAMMAR_RULES.get(db_type, {})

    # reject: any match is an error
    for pattern, message in rules.get("reject", []):
        if re.search(pattern, query, re.IGNORECASE):
            errors.append(message)

    # require: must match somewhere
    for pattern, message in rules.get("require", []):
        if not re.search(pattern, query, re.IGNORECASE):
            errors.append(message)

    # require_if_aggregate: only enforced when the query uses aggregates
    if "require_if_aggregate" in rules and _AGGREGATE_REGEX.search(query):
        for pattern, message in rules["require_if_aggregate"]:
            if not re.search(pattern, query, re.IGNORECASE):
                errors.append(message)

    # LIMIT enforcement (separate from rules table because it needs contextual
    # exemption for pure-aggregate and metadata queries).
    if db_type in _LIMIT_REQUIRED_ENGINES and not _is_metadata_query(query):
        has_limit = re.search(r"\bLIMIT\b", query, re.IGNORECASE)
        if not has_limit and not _is_pure_aggregate_query(query):
            errors.append(
                f"{db_type} queries MUST have LIMIT — tables can be very large. "
                f"Use LIMIT N (or GROUP BY with a pure aggregate)."
            )

    return RuleResult(valid=len(errors) == 0, errors=errors, hints=hints)
