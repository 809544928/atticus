"""MongoDB-specific static validation.

Lives in its own module (rather than the SQL-oriented ``validator_rules``)
because Mongo statements are JSON envelopes, not SQL text — the
``GRAMMAR_RULES`` regex table format doesn't fit. Mirrors / extends
alert-core ``MongoQueryExecutorV2``:

- alert enforces ``$out`` / ``$merge`` blacklist on aggregate pipelines
  (write stages). We mirror the same wording so local rejection looks
  identical to remote rejection.
- alert does **not** explicitly block ``$function`` / ``$accumulator``
  (server-side JS execution). Atticus blocks them as defense in depth
  — they are remote-code-execution adjacent and an LLM could
  accidentally synthesize one.
- alert requires a top-level ``collection`` field (or the ``listCollections``
  op). We catch the missing-field case locally so the agent gets a
  precise error before round-tripping to alert.
- Light type checks (filter is dict, pipeline is list, limit is int)
  catch a class of agent mistakes that would otherwise hit alert as
  generic "failed to parse" errors.

Stages allowed by alert that we intentionally do **not** block:
``$lookup``, ``$graphLookup``, ``$facet``, ``$unionWith`` etc. — they
are read-only and validating their arguments would balloon scope.
"""

from __future__ import annotations

import json
from typing import Any

from atticus.tools.custom_metrics.validator_rules import RuleResult

# ---------------------------------------------------------------------------
# Blacklists
# ---------------------------------------------------------------------------

# Aggregate stages that produce side effects on the database. Mirrors
# alert ``MongoQueryExecutorV2.WRITE_STAGE_BLACKLIST`` exactly so the
# agent sees identical wording from local-reject and remote-reject.
WRITE_STAGE_BLACKLIST: frozenset[str] = frozenset({"$out", "$merge"})

# Server-side JS execution stages. alert does not block these (they
# don't write), but they're the closest thing to RCE in MongoDB. We
# block them locally because:
#   1. agents have no legitimate use for them in diagnosis;
#   2. an LLM hallucinating a $function arg could exfiltrate data
#      via crafted JS even on a read-only role.
JS_EXEC_STAGE_BLACKLIST: frozenset[str] = frozenset({"$function", "$accumulator"})


# ---------------------------------------------------------------------------
# listCollections op detection — must mirror alert's tolerance
# ---------------------------------------------------------------------------

# alert accepts any of the keys ``op`` / ``action`` / ``type`` / ``command``
# with the value being one of these (case-insensitive); see
# ``MongoQueryExecutorV2.isListCollectionsOp``. We check the same set so
# local validation never rejects something alert would accept.
_LIST_COLLECTIONS_OP_KEYS: frozenset[str] = frozenset({"op", "action", "type", "command"})
_LIST_COLLECTIONS_OP_VALUES: frozenset[str] = frozenset(
    {"listcollections", "listtables", "showcollections", "showtables"}
)
_LIST_COLLECTIONS_FLAG_KEYS: frozenset[str] = frozenset(
    {"listCollections", "listTables", "showCollections", "showTables"}
)


def _is_list_collections_op(spec: dict) -> bool:
    """Return True if ``spec`` is a ``listCollections`` request in any of
    the forms alert recognizes. Mirrors alert tolerance so we never
    reject a form alert would accept."""
    for key in _LIST_COLLECTIONS_OP_KEYS:
        v = spec.get(key)
        if isinstance(v, str) and v.strip().lower() in _LIST_COLLECTIONS_OP_VALUES:
            return True
    for flag in _LIST_COLLECTIONS_FLAG_KEYS:
        if _truthy(spec.get(flag)):
            return True
    return False


def _truthy(v: Any) -> bool:
    """Mirror alert's ``truthy``: accepts True, non-zero number, or
    a string in {'true','1','yes','y','t'}."""
    if v is None or v is False:
        return False
    if v is True:
        return True
    if isinstance(v, (int, float)):
        return v != 0
    if isinstance(v, str):
        return v.strip().lower() in {"true", "1", "yes", "y", "t"}
    return False


# ---------------------------------------------------------------------------
# Pipeline scanning
# ---------------------------------------------------------------------------


def _scan_pipeline_stages(pipeline: list, errors: list[str], hints: list[str]) -> None:
    """Walk pipeline stages, flagging blacklisted ones.

    A ``stage`` is a dict whose top-level keys are pipeline operators
    (``$match``, ``$group``, ``$out``, …). We only inspect top-level
    keys — going deeper would require modeling Mongo's whole expression
    grammar, while alert and the read-only credential stop write
    side-effects at execution time anyway.
    """
    for idx, stage in enumerate(pipeline):
        if not isinstance(stage, dict):
            errors.append(f"mongodb pipeline[{idx}] must be an object, got {type(stage).__name__}")
            continue
        for op in stage.keys():
            if op in WRITE_STAGE_BLACKLIST:
                errors.append(
                    f"mongodb write stage not allowed (read-only aggregate stages only): {op}"
                )
            elif op in JS_EXEC_STAGE_BLACKLIST:
                errors.append(
                    "mongodb server-side JS stage not allowed "
                    f"(blocked by atticus as defense in depth): {op}"
                )
                hints.append(
                    "Replace server-side JS with native pipeline operators "
                    "($expr / $accumulator-free $group accumulators / $function-free transforms)."
                )


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def validate_mongodb(statement: str) -> RuleResult:
    """Static validation for a Mongo statement.

    Layered checks:

    1. JSON parse must succeed and produce an object.
    2. ``listCollections`` op short-circuits — no further fields needed.
    3. ``collection`` is required (alert rejects without it anyway, but
       the local message is more actionable).
    4. ``pipeline`` (if present) must be a list; each stage is scanned
       for the write-stage and JS-exec-stage blacklists.
    5. ``filter`` / ``projection`` / ``sort`` (if present) must be dicts;
       ``limit`` must be a non-negative int. These are common mis-types.

    Returns a :class:`RuleResult` whose ``errors`` are aimed at the
    agent (concrete, actionable) and ``hints`` carry corrective guidance.
    """
    if not isinstance(statement, str) or not statement.strip():
        return RuleResult(
            valid=False,
            errors=["mongodb statement is empty"],
            hints=[
                'Use a JSON envelope: {"collection":"<c>", "filter":{...}, "limit":N} '
                'or {"collection":"<c>", "pipeline":[...], "limit":N}'
            ],
        )

    try:
        spec = json.loads(statement)
    except (ValueError, TypeError) as exc:
        return RuleResult(
            valid=False,
            errors=[f"mongodb statement is not valid JSON: {exc}"],
            hints=[
                "statement must be a JSON object (NOT Mongo shell syntax like db.coll.find({...}))."
            ],
        )

    if not isinstance(spec, dict):
        return RuleResult(
            valid=False,
            errors=[
                f"mongodb statement must be a JSON object at top level, got {type(spec).__name__}"
            ],
        )

    if _is_list_collections_op(spec):
        return RuleResult(valid=True)

    errors: list[str] = []
    hints: list[str] = []

    collection = spec.get("collection")
    if not isinstance(collection, str) or not collection.strip():
        errors.append(
            'mongodb statement is missing required field "collection" '
            '(or use {"op":"listCollections"} to enumerate available collections)'
        )

    pipeline = spec.get("pipeline")
    has_pipeline_key = "pipeline" in spec
    if has_pipeline_key:
        if not isinstance(pipeline, list):
            errors.append(f'mongodb "pipeline" must be a JSON array, got {type(pipeline).__name__}')
        else:
            _scan_pipeline_stages(pipeline, errors, hints)

    # In find mode (no pipeline), filter/projection/sort/limit type
    # checks. Skip these in aggregate mode — limit is the only top-level
    # field that applies, and it's checked separately below.
    for field in ("filter", "projection", "sort"):
        if field in spec and not isinstance(spec[field], dict):
            errors.append(
                f'mongodb "{field}" must be a JSON object, got {type(spec[field]).__name__}'
            )

    if "limit" in spec:
        limit = spec["limit"]
        if not isinstance(limit, int) or isinstance(limit, bool) or limit < 0:
            errors.append(f'mongodb "limit" must be a non-negative integer, got {limit!r}')

    return RuleResult(valid=not errors, errors=errors, hints=hints)
