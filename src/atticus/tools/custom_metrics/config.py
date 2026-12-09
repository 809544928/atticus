"""Typed accessor for ``query_validator_config``.

The grammar-harness feature switches live in a single JSON-valued dynamic
setting so operators can flip them together (and we can add fields later
without registering new config keys). Callers should use
:func:`get_query_validator_config`; never parse the raw JSON by hand.

The underlying ``ConfigDefinition`` is registered in
:mod:`atticus.infra.config_definitions` with ``config_type=str``; the
stored value is a JSON string.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from atticus.infra.config import dynamic_settings

logger = logging.getLogger(__name__)


class QueryValidatorConfig(BaseModel):
    """Pydantic model for ``dynamic_settings.query_validator_config``.

    Field defaults match the registered ``default_value`` so tests that
    don't configure the setting still get the intended first-launch
    behaviour (validator on, Layer 3 off, prompt injection on).
    """

    enabled: bool = Field(
        default=True,
        description=(
            "Master switch: false skips all validator layers and emits no validator metrics. "
            "Use only for emergency rollback when rules misfire; prefer tuning other flags."
        ),
    )
    enable_layer3_dryrun: bool = Field(
        default=False,
        description="Run remote EXPLAIN against MySQL/ClickHouse.",
    )
    enable_dryrun_slow_engines: bool = Field(
        default=False,
        description="Extend Layer 3 to Hive/Lindorm. Requires enable_layer3_dryrun=true.",
    )
    enable_prompt_injection: bool = Field(
        default=False,
        description="Inject datasource declarations into the main agent prompt.",
    )


def _coerce_to_dict(raw: Any, *, key: str = "config") -> dict:
    """Accept either a JSON string (production) or a dict (tests /
    hand-crafted settings object). Return an empty dict on any parse
    failure so the caller falls back to pydantic defaults.

    ``key`` is used in warning logs so operators can tell which dynamic
    setting was malformed.
    """
    if raw is None:
        return {}
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        s = raw.strip()
        if not s:
            return {}
        try:
            parsed = json.loads(s)
        except (ValueError, TypeError):
            logger.warning("%s is not valid JSON, using defaults: %r", key, raw)
            return {}
        if not isinstance(parsed, dict):
            logger.warning(
                "%s JSON must be an object, got %s; using defaults",
                key,
                type(parsed).__name__,
            )
            return {}
        return parsed
    logger.warning(
        "%s has unexpected type %s; using defaults",
        key,
        type(raw).__name__,
    )
    return {}


def get_query_validator_config() -> QueryValidatorConfig:
    """Return the parsed validator config, falling back to defaults on any
    configuration problem. Always returns a valid model — callers don't
    need to handle errors."""
    raw = getattr(dynamic_settings, "query_validator_config", None)
    data = _coerce_to_dict(raw, key="query_validator_config")
    try:
        return QueryValidatorConfig.model_validate(data)
    except ValidationError as exc:
        logger.warning("query_validator_config failed validation (%s); using defaults", exc)
        return QueryValidatorConfig()


# ---------------------------------------------------------------------------
# Per-engine timeouts for execute_datasource_query
# ---------------------------------------------------------------------------


class DatasourceQueryTimeouts(BaseModel):
    """Pydantic model for ``dynamic_settings.datasource_query_timeouts``.

    The four ``httpx.Timeout`` axes are split for two reasons:

    - **connect / write / pool stay short** so transport-layer failures
      (DNS, TCP refusal, connection-pool starvation) are surfaced
      quickly with a non-timeout error class — the agent shouldn't
      retry with a smaller scope when DNS is broken.
    - **read** is the only axis that varies by engine, since "alert is
      still computing" is the part that scales with query complexity.

    Field defaults must match the registered ``default_value`` so unit
    tests that don't override the dynamic setting still observe sane
    timeouts.
    """

    connect: float = Field(default=5.0, gt=0)
    write: float = Field(default=10.0, gt=0)
    pool: float = Field(default=5.0, gt=0)
    read_default: float = Field(default=30.0, gt=0)
    read_by_engine: dict[str, float] = Field(
        default_factory=lambda: {"hive": 120.0, "hbase": 60.0},
        description=(
            "Override ``read_default`` per engine. Lower-case db_type keys; values in seconds."
        ),
    )

    def read_for(self, db_type: str | None) -> float:
        """Return the read timeout for ``db_type``, falling back to
        ``read_default`` for unknown / missing engines."""
        if not db_type:
            return self.read_default
        return self.read_by_engine.get(db_type.strip().lower(), self.read_default)


def get_datasource_query_timeouts() -> DatasourceQueryTimeouts:
    """Return the parsed per-engine timeout config, falling back to
    defaults on any configuration problem. Always returns a valid model
    — callers don't need to handle errors."""
    raw = getattr(dynamic_settings, "datasource_query_timeouts", None)
    data = _coerce_to_dict(raw, key="datasource_query_timeouts")
    try:
        return DatasourceQueryTimeouts.model_validate(data)
    except ValidationError as exc:
        logger.warning("datasource_query_timeouts failed validation (%s); using defaults", exc)
        return DatasourceQueryTimeouts()
