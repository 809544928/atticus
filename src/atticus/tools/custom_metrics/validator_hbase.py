"""HBase-specific static validation.

Mirrors / extends alert-core ``HBaseQueryExecutorV2`` so local rejection
wording matches remote rejection wording — the agent then sees one
consistent error vocabulary regardless of which side (atticus, alert)
caught the mistake.

Layered checks:

1. JSON parse must succeed and produce an object.
2. Top-level write-keys (``put`` / ``delete`` / ``increment`` / …) are
   forbidden — this is alert's ``WRITE_KEYS`` set verbatim.
3. ``op`` field (or ``type`` fallback, matching alert's resolveOp
   priority) must be in :data:`READ_OPS` when present. When absent
   alert defaults to ``get`` (if ``rowKey`` non-blank) or ``scan``;
   we mirror that fallback so ``op:"get" missing rowKey`` and
   implicit ``scan`` validations apply correctly.
4. ``op`` ∈ ``{list, list_namespaces}`` short-circuits — no ``table``
   needed; just type-check ``namespace`` if present.
5. ``op == "get"`` requires non-blank ``rowKey``. Atticus surfaces this
   as a structured error; alert's executor would NPE later.
6. All other ops require non-blank ``table``.
7. Type-shape for the common fields (``columns`` array, ``limit`` int,
   string fields).

We deliberately do NOT block ``op == "describe"`` here — alert allows
it, and atticus only declines to *teach* it via the tool description
(per product decision: schema discovery happens at config time).
"""

from __future__ import annotations

import json
from typing import Any

from atticus.tools.custom_metrics.validator_rules import RuleResult

# ---------------------------------------------------------------------------
# alert-core mirrors
# ---------------------------------------------------------------------------

# Read-only ops that alert ``HBaseQueryExecutorV2`` recognises. Lowercase
# canonical form — alert lower-cases ``op`` before comparison, so we do
# the same before the membership check.
READ_OPS: frozenset[str] = frozenset(
    {"get", "scan", "count", "list", "list_namespaces", "describe"}
)

# Write-side fields that, if present anywhere at the top level, indicate
# a write attempt. Mirrors alert ``HBaseQueryExecutorV2.WRITE_KEYS``
# exactly — keeping the spelling identical means a local-reject error
# message reads the same as a remote-reject one.
WRITE_KEYS: frozenset[str] = frozenset(
    {
        "put",
        "delete",
        "deletes",
        "increment",
        "append",
        "mutate",
        "mutations",
        "batch",
    }
)

# Fields that may carry the op (alert checks ``op`` first, then ``type``).
_OP_KEYS: tuple[str, ...] = ("op", "type")

# Ops that don't need a ``table`` field. Mirrors the dispatch table in
# alert ``HBaseQueryExecutorV2.doQuery``.
_NO_TABLE_OPS: frozenset[str] = frozenset({"list", "list_namespaces"})


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _resolve_op(spec: dict) -> str:
    """Mirror alert ``resolveOp``: explicit ``op`` / ``type`` (lowered);
    otherwise infer from rowKey presence."""
    for key in _OP_KEYS:
        v = spec.get(key)
        if isinstance(v, str) and v.strip():
            return v.strip().lower()
    row_key = spec.get("rowKey")
    if isinstance(row_key, str) and row_key.strip():
        return "get"
    return "scan"


def _is_blank_str(v: Any) -> bool:
    return not (isinstance(v, str) and v.strip())


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def validate_hbase(statement: str) -> RuleResult:
    """Static validation for an HBase statement.

    Returns a :class:`RuleResult`. ``errors`` are aimed at the agent
    (concrete, actionable, alert-compatible wording); ``hints`` carry
    corrective guidance such as suggesting the right op when the
    rejection is ambiguous.
    """
    if not isinstance(statement, str) or not statement.strip():
        return RuleResult(
            valid=False,
            errors=["hbase statement is empty"],
            hints=[
                'Use a JSON envelope, e.g. {"op":"get", "table":"<t>", "rowKey":"<k>"} '
                'or {"op":"scan", "table":"<t>", "limit":N}'
            ],
        )

    try:
        spec = json.loads(statement)
    except (ValueError, TypeError) as exc:
        return RuleResult(
            valid=False,
            errors=[f"hbase statement is not valid JSON: {exc}"],
            hints=[
                "statement must be a JSON object — alert dispatches by the "
                '"op" field (get / scan / count / list / list_namespaces).'
            ],
        )

    if not isinstance(spec, dict):
        return RuleResult(
            valid=False,
            errors=[
                f"hbase statement must be a JSON object at top level, got {type(spec).__name__}"
            ],
        )

    errors: list[str] = []
    hints: list[str] = []

    # ── write-keys blacklist (alert WRITE_KEYS, defense in depth) ──────
    for key in spec.keys():
        if isinstance(key, str) and key.lower() in WRITE_KEYS:
            errors.append(f"hbase statement contains a write operation which is not allowed: {key}")

    # ── op normalization + read-only check ─────────────────────────────
    raw_op_value: str | None = None
    for key in _OP_KEYS:
        v = spec.get(key)
        if isinstance(v, str) and v.strip():
            raw_op_value = v.strip()
            break

    if raw_op_value is not None and raw_op_value.lower() not in READ_OPS:
        errors.append(f"hbase only supports read-only ops {sorted(READ_OPS)}, got: {raw_op_value}")
        # Stop further per-op checks — the op is invalid, downstream
        # checks (rowKey, table) would just add noise.
        return RuleResult(valid=False, errors=errors, hints=hints)

    op = _resolve_op(spec)

    # ── per-op required-field checks ────────────────────────────────────
    if op in _NO_TABLE_OPS:
        ns = spec.get("namespace")
        if "namespace" in spec and not isinstance(ns, str):
            errors.append(f'hbase "namespace" must be a string, got {type(ns).__name__}')
        return RuleResult(valid=not errors, errors=errors, hints=hints)

    table = spec.get("table")
    if _is_blank_str(table):
        errors.append('hbase statement is missing required field "table"')

    if op == "get":
        if _is_blank_str(spec.get("rowKey")):
            errors.append(
                'hbase op="get" requires a non-empty "rowKey" field '
                "(or omit op and let alert infer scan from absence of rowKey)"
            )

    # ── light type-shape checks ────────────────────────────────────────
    columns = spec.get("columns")
    if "columns" in spec and not isinstance(columns, list):
        errors.append(
            f'hbase "columns" must be a JSON array of "cf:qualifier" strings, '
            f"got {type(columns).__name__}"
        )
    elif isinstance(columns, list):
        for idx, item in enumerate(columns):
            if not isinstance(item, str):
                errors.append(
                    f"hbase columns[{idx}] must be a string "
                    f'(format "cf:qualifier" or "cf:*"), '
                    f"got {type(item).__name__}"
                )
                break

    limit = spec.get("limit")
    if "limit" in spec and (not isinstance(limit, int) or isinstance(limit, bool) or limit < 0):
        errors.append(f'hbase "limit" must be a non-negative integer, got {limit!r}')

    for str_field in ("startRow", "stopRow", "rowKey", "namespace"):
        v = spec.get(str_field)
        if str_field in spec and not isinstance(v, str):
            errors.append(f'hbase "{str_field}" must be a string, got {type(v).__name__}')

    return RuleResult(valid=not errors, errors=errors, hints=hints)
