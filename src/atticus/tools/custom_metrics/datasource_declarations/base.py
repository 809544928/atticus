"""Dataclasses for Datasource Declarations.

A ``DatasourceDeclaration`` is a *type-level* (per ``db_type``) static
configuration providing the prompt-injection payload for one engine:

    - ``prompt_rules``: short, high-impact rules injected into the main prompt

These declarations live in code (not in the DB) because they are versioned
alongside the validator rules that enforce them, rarely change, and iterate
via PR without DB migrations. Instance-level fields (name, tables, host,
etc.) come from user-configured ``metrics_sources`` and are merged at
prompt-build time.

For the full engine grammar reference see the Feishu wiki
"Grammar Essentials — All DB Types" — intentionally not duplicated in code
to avoid stale forks.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class DatasourceDeclaration:
    """Type-level declaration for one ``db_type``.

    Attributes:
        db_type: Canonical lowercase engine identifier (e.g. "clickhouse").
        dialect: Human-readable dialect name for prompts (e.g. "ClickHouse SQL").
        prompt_rules: Short prompt-optimized rules focused on syntax
            that causes execution failures, empty results, or expensive scans.
            Empty string means "this engine relies on the tool description
            and validator feedback instead of prompt injection" — see
            ``redis.py`` and ``mongodb.py``.
    """

    db_type: str
    dialect: str
    prompt_rules: str
