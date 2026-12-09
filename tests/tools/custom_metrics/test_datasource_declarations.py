"""Tests for datasource declaration prompt payloads."""

from __future__ import annotations

from atticus.tools.custom_metrics import DATASOURCE_DECLARATIONS

# Engines whose ``prompt_rules`` may legitimately be empty. Both Redis
# and MongoDB delegate per-engine teaching to the
# ``execute_datasource_query`` tool description plus the validator's
# rejection messages — see their declaration modules for the rationale.
_PROMPT_RULES_OPTIONAL: set[str] = {"redis", "mongodb", "hbase"}


def test_all_supported_engines_are_registered():
    assert set(DATASOURCE_DECLARATIONS) == {
        "clickhouse",
        "mysql",
        "prometheus",
        "influxdb",
        "hive",
        "lindorm",
        "redis",
        "mongodb",
        "hbase",
    }


def test_engines_outside_optional_have_prompt_rules():
    for db_type, decl in DATASOURCE_DECLARATIONS.items():
        if db_type in _PROMPT_RULES_OPTIONAL:
            assert decl.prompt_rules == "", (
                f"{db_type} is in _PROMPT_RULES_OPTIONAL but its prompt_rules "
                "is non-empty — either remove it from the optional set or "
                "clear the rules in its declaration module."
            )
            continue
        assert decl.prompt_rules.strip(), f"{db_type} must have non-empty prompt_rules"


_PROMPT_RULES_MAX_CHARS = 1000


def test_prompt_rules_stay_within_token_budget():
    """Hard ceiling on prompt_rules size to keep the injected section concise.

    Per engine this should comfortably fit critical traps + one example.
    If you bump this limit, also confirm the addition is a real "trap" (silent
    empty / wrong result / expensive scan) and not something the validator
    already rejects.
    """
    for db_type, decl in DATASOURCE_DECLARATIONS.items():
        assert len(decl.prompt_rules) <= _PROMPT_RULES_MAX_CHARS, (
            f"{db_type} prompt_rules is {len(decl.prompt_rules)} chars, "
            f"over the {_PROMPT_RULES_MAX_CHARS} budget"
        )


def test_prompt_rules_focus_on_critical_runtime_rules():
    """Prompt text should stay focused on failures / empty results / scans,
    not become a complete SQL manual."""
    for decl in DATASOURCE_DECLARATIONS.values():
        prompt = decl.prompt_rules
        assert "JOINs" not in prompt
        assert "Window Functions" not in prompt
        assert "Subqueries & CTEs" not in prompt


def test_prompt_rules_include_at_most_one_inline_example():
    for decl in DATASOURCE_DECLARATIONS.values():
        assert decl.prompt_rules.count("Example:") <= 1
