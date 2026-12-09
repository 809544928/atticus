"""Grammar Harness — main validator entrypoint.

Layered validation for data-source queries. Layers are ordered cheap →
expensive; expensive layers are only invoked when the cheaper ones passed.

    Layer 0:  safety      — DDL/DML hard rejection (short-circuits)
    Layer 1:  heuristics  — cross-dialect confusion + LIMIT enforcement
    Layer 2:  structural  — bracket balance, SELECT/FROM sanity, PromQL
                            range vectors, ...
    Layer 3:  dry-run     — remote ``EXPLAIN`` against the real downstream
                            (MySQL / ClickHouse / Hive / Lindorm only).
                            Gated by ``query_validator_config``; see
                            :mod:`atticus.tools.custom_metrics.validator_dryrun`.

Callers only need to supply ``db_type``, ``query``, and — when they want
Layer 3 to be able to target the real datasource — ``datasource_name``.
All feature switches live in the config center; callers don't pass them.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Optional

from atticus.tools.custom_metrics.validator_autocorrect import auto_correct
from atticus.tools.custom_metrics.validator_dryrun import dry_run_query
from atticus.tools.custom_metrics.validator_rules import (
    validate_heuristics,
    validate_safety,
)
from atticus.tools.custom_metrics.validator_structure import validate_structure


@dataclass
class ValidationResult:
    """Aggregate validation result across all layers.

    ``layer`` identifies which layer first produced an error — useful for
    metrics tagging. ``None`` when the query is valid.
    """

    valid: bool
    errors: list[str] = field(default_factory=list)
    hints: list[str] = field(default_factory=list)
    corrected_query: Optional[str] = None
    layer: Optional[str] = None

    def to_dict(self) -> dict:
        return asdict(self)


async def validate_query(
    db_type: str,
    query: str,
    *,
    datasource_name: Optional[str] = None,
) -> ValidationResult:
    """Run all applicable layers and return an aggregated result.

    Args:
        db_type: Engine identifier (case-insensitive; e.g. ``"ClickHouse"``).
        query: Raw query string written by the agent.
        datasource_name: Target datasource name. Required for Layer 3
            (remote ``EXPLAIN``) to reach the right downstream; when
            omitted, Layer 3 is silently skipped.

    Returns:
        :class:`ValidationResult`. ``valid=False`` when any layer reported
        errors. ``layer`` is the earliest layer that produced an error.

    Note:
        This function always runs Layer 0/1/2 and (per-engine) Layer 3.
        The ``query_validator_config.enabled`` kill-switch is applied
        *outside* — in :mod:`atticus.tools.custom_metrics.tools` — so that
        the emergency off-path skips validation AND metrics emission in
        one place. Callers that want to honour the kill-switch should
        read ``get_query_validator_config().enabled`` themselves.
    """
    if not isinstance(query, str) or not query.strip():
        return ValidationResult(
            valid=False,
            errors=["Query is empty"],
            layer="safety",
        )

    normalized_db_type = (db_type or "").strip().lower()

    # Layer 0: safety — short-circuit on any write/DDL hit.
    # Redis is handled inside ``validate_safety`` via dispatch (whitelist
    # + KEYS guidance); the SQL keyword blacklist runs for all other
    # engines including unknown/future ones (fail-closed default).
    safety = validate_safety(normalized_db_type, query)
    if not safety.valid:
        # Even at the safety layer we offer auto-correction for the one
        # rewrite that's both safe and high-frequency: ``KEYS pattern``
        # → ``SCAN 0 MATCH pattern COUNT 100``. Other safety hits stay
        # uncorrected by design.
        corrected = auto_correct(normalized_db_type, query, list(safety.errors))
        return ValidationResult(
            valid=False,
            errors=list(safety.errors),
            hints=list(safety.hints),
            corrected_query=corrected,
            layer="safety",
        )

    # Layer 1 + Layer 2: aggregate errors across both so the agent sees a
    # complete picture in a single round-trip.
    heuristic = validate_heuristics(normalized_db_type, query)
    structure = validate_structure(normalized_db_type, query)

    errors: list[str] = list(heuristic.errors) + list(structure.errors)
    hints: list[str] = list(heuristic.hints) + list(structure.hints)

    if errors:
        first_layer = "heuristic" if heuristic.errors else "structure"
        corrected = auto_correct(normalized_db_type, query, errors)
        return ValidationResult(
            valid=False,
            errors=errors,
            hints=hints,
            corrected_query=corrected,
            layer=first_layer,
        )

    # Layer 3: dry-run. Whether it actually runs is decided inside the
    # module based on engine + query_validator_config.
    dry = await dry_run_query(normalized_db_type, query, datasource_name=datasource_name)
    if not dry.valid:
        return ValidationResult(
            valid=False,
            errors=list(dry.errors),
            hints=hints + list(dry.hints),
            layer="dryrun",
        )
    hints.extend(dry.hints)

    return ValidationResult(valid=True, errors=[], hints=hints)
