"""Auto-correction for simple, mechanical cross-dialect mistakes.

Rules of engagement:

- Only apply deterministic, single-token substitutions (e.g. ``COUNT(*)``
  → ``count()``) that never change query semantics for the target engine.
- Never try to rewrite arguments, re-order clauses, or guess intent.
- Always return ``None`` when no correction was applied so the caller can
  distinguish "unchanged" from "corrected" cleanly.

Adding a new correction:

    - Add a regex + replacement to the engine's section below.
    - Ensure the regex is idempotent (applying twice == once).
"""

from __future__ import annotations

import json
import re
from typing import Optional

_DEFAULT_LIMIT = 100


def _add_limit_if_missing(query: str, limit: int = _DEFAULT_LIMIT) -> str:
    """Append a ``LIMIT N`` clause when the query has none.

    Preserves any trailing semicolon by placing the LIMIT before it.
    """
    if re.search(r"\bLIMIT\b", query, re.IGNORECASE):
        return query
    stripped = query.rstrip()
    had_semicolon = stripped.endswith(";")
    core = stripped.rstrip(";").rstrip()
    suffix = ";" if had_semicolon else ""
    return f"{core}\nLIMIT {limit}{suffix}"


def _clickhouse_fixes(query: str) -> str:
    q = query
    # COUNT(*) -> count()  (case-sensitive uppercase form only)
    q = re.sub(r"\bCOUNT\s*\(\s*\*\s*\)", "count()", q)
    # NOW() -> now()
    q = re.sub(r"\bNOW\s*\(\s*\)", "now()", q)
    # UPPERCASE INTERVAL units with surrounding quotes → drop quotes
    # Covers common mistake: INTERVAL '1 hour' → INTERVAL 1 HOUR
    # (Only safe when the quoted content is `N UNIT`.)
    q = re.sub(
        r"INTERVAL\s+'(\d+)\s+(SECOND|MINUTE|HOUR|DAY|WEEK|MONTH|YEAR)S?'",
        lambda m: f"INTERVAL {m.group(1)} {m.group(2).upper()}",
        q,
        flags=re.IGNORECASE,
    )
    return q


def _mongodb_fixes(query: str) -> str:
    """Mongo autocorrect — only the *find*-mode missing-``limit`` case.

    We deliberately skip the more tempting "rewrite ``db.coll.find(...)``
    shell syntax → JSON envelope" fix: parsing the shell form (chained
    ``.limit().sort()``, JS literals, comments) without a real JS lexer
    is a footgun that produces silently-wrong queries. Better to let
    the validator's error message guide the agent's rewrite.

    Idempotency: parses the JSON, only injects ``limit`` when the key is
    absent, then re-serializes — running the function twice produces
    the same string.
    """
    try:
        spec = json.loads(query)
    except (ValueError, TypeError):
        return query
    if not isinstance(spec, dict):
        return query
    # Only ``find`` mode (no pipeline) needs a default limit; aggregate
    # pipelines often legitimately produce small result sets via
    # ``$group`` / ``$count`` without any ``limit``.
    if "pipeline" in spec:
        return query
    if "limit" in spec:
        return query
    if not isinstance(spec.get("collection"), str) or not spec["collection"].strip():
        # Don't fix something that has bigger problems — the validator's
        # collection-required error is the actionable signal here.
        return query
    spec["limit"] = _DEFAULT_LIMIT
    # ``sort_keys=False`` keeps the agent's original key order, so the
    # corrected_query reads naturally next to its original.
    return json.dumps(spec, ensure_ascii=False)


_HBASE_DEFAULT_SCAN_LIMIT = 200


def _hbase_fixes(query: str) -> str:
    """HBase autocorrect — scan-mode missing-``limit`` only.

    alert ``HBaseQueryExecutorV2`` already imposes a 1000-row default
    when ``limit`` is missing. We still inject ``200`` here because the
    agent benefits from *seeing* the cap in its own statement: it can
    then deliberately raise it (alert clamps to ``MAX_SCAN_LIMIT=10000``)
    or shrink with ``startRow``/``stopRow``. 200 also stays well clear
    of alert's tool-level ``max_rows`` default (50) so a single scan
    still surfaces enough rows to be useful.

    Mirrors alert's ``resolveOp`` fallback: explicit ``op`` (or ``type``)
    wins; otherwise non-blank ``rowKey`` → ``get`` else ``scan``. The
    fix only fires for the *scan* branch (explicit or inferred). Get,
    count, list, list_namespaces, describe are untouched.

    Idempotency: parses the JSON, only injects ``limit`` when key is
    absent, then re-serializes — running twice produces the same string.
    """
    try:
        spec = json.loads(query)
    except (ValueError, TypeError):
        return query
    if not isinstance(spec, dict):
        return query

    raw_op: str | None = None
    for key in ("op", "type"):
        v = spec.get(key)
        if isinstance(v, str) and v.strip():
            raw_op = v.strip().lower()
            break
    if raw_op is None:
        row_key = spec.get("rowKey")
        raw_op = "get" if isinstance(row_key, str) and row_key.strip() else "scan"

    if raw_op != "scan":
        return query
    if "limit" in spec:
        return query
    if not isinstance(spec.get("table"), str) or not spec["table"].strip():
        # Don't fix something with bigger problems — let the validator's
        # table-required error drive the rewrite.
        return query

    spec["limit"] = _HBASE_DEFAULT_SCAN_LIMIT
    return json.dumps(spec, ensure_ascii=False)


def _redis_fixes(query: str) -> str:
    """Rewrite the single high-frequency reflex error: ``KEYS pattern``.

    ``KEYS`` is alert-blocked (and dangerous on production redis), but
    LLMs reflexively reach for it. The deterministic safe rewrite is::

        KEYS user:*  →  SCAN 0 MATCH user:* COUNT 100

    Only the leading-token form is rewritten (we don't try to handle
    ``KEYS`` appearing as a value or quoted string). The substitution
    is idempotent because ``SCAN`` doesn't start with ``KEYS``.
    """
    return re.sub(
        r"^\s*KEYS\s+(\S.*?)\s*$",
        r"SCAN 0 MATCH \1 COUNT 100",
        query,
        flags=re.IGNORECASE,
    )


def _mysql_fixes(query: str) -> str:
    q = query
    # ILIKE -> LIKE (we don't wrap the column in LOWER(); that changes semantics)
    q = re.sub(r"\bILIKE\b", "LIKE", q, flags=re.IGNORECASE)
    # count() -> COUNT(*)
    q = re.sub(r"\bcount\s*\(\s*\)", "COUNT(*)", q)
    # plural INTERVAL units → singular (MySQL accepts only singular forms)
    for plural, singular in (
        ("HOURS", "HOUR"),
        ("DAYS", "DAY"),
        ("MINUTES", "MINUTE"),
        ("SECONDS", "SECOND"),
        ("WEEKS", "WEEK"),
        ("MONTHS", "MONTH"),
        ("YEARS", "YEAR"),
    ):
        q = re.sub(
            rf"\b(\d+)\s+{plural}\b",
            rf"\1 {singular}",
            q,
            flags=re.IGNORECASE,
        )
    return q


def auto_correct(db_type: str, query: str, errors: list[str]) -> Optional[str]:
    """Attempt to produce a corrected query for ``db_type``.

    Returns the corrected query string, or ``None`` if no changes were made.
    Safe to call with an empty ``errors`` list (runs all known transforms).
    """
    corrected = query
    if db_type == "clickhouse":
        corrected = _clickhouse_fixes(corrected)
        corrected = _add_limit_if_missing(corrected)
    elif db_type == "mysql":
        corrected = _mysql_fixes(corrected)
    elif db_type in ("hive", "lindorm"):
        corrected = _add_limit_if_missing(corrected)
    elif db_type == "redis":
        corrected = _redis_fixes(corrected)
    elif db_type == "mongodb":
        corrected = _mongodb_fixes(corrected)
    elif db_type == "hbase":
        corrected = _hbase_fixes(corrected)
    # Prometheus / InfluxDB: no safe automatic corrections — leave the
    # agent to rewrite based on the rejection errors.

    return corrected if corrected != query else None
