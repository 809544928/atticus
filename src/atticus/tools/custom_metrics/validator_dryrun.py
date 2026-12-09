"""Layer 3: downstream dry-run (remote ``EXPLAIN``).

This layer validates query *semantics* — primarily that the tables, columns
and functions referenced in the query actually exist — by running
``EXPLAIN <query>`` against the same downstream service that executes the
real query.

Per-engine support:

- MySQL / ClickHouse:   EXPLAIN, enabled by default (fast, 3~200ms).
- Hive / Lindorm:       EXPLAIN, opt-in (slower, 500~800ms).
- InfluxDB:             NOT supported — InfluxDB silently returns empty
                        results for unknown measurements instead of an
                        error, so ``EXPLAIN`` tells us nothing useful.
                        Layer 3 is skipped.
- Prometheus / MongoDB: No EXPLAIN endpoint. Skipped.

Whether any dry-run runs is decided entirely inside this module (driven by
``query_validator_config`` — see
:func:`atticus.tools.custom_metrics.config.get_query_validator_config`).
Callers do not pass feature flags.

Network failures, timeouts, and unexpected response shapes are
intentionally treated as "pass" — a flaky downstream must never block
otherwise-valid queries.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Optional

import httpx

from atticus.infra.config import dynamic_settings
from atticus.tools.custom_metrics.config import get_query_validator_config
from atticus.tools.custom_metrics.validator_rules import RuleResult

logger = logging.getLogger(__name__)

# Engines where remote EXPLAIN is enabled whenever the master switch is on.
DRYRUN_DEFAULT_ENABLED = {"mysql", "clickhouse"}

# Engines where remote EXPLAIN is slow — gated by a separate config knob.
DRYRUN_OPTIONAL_SLOW = {"hive", "lindorm"}

# Engines that have no dry-run mechanism. Layer 3 is always skipped.
DRYRUN_UNSUPPORTED = {"prometheus", "mongodb", "influxdb", "redis", "hbase"}

_DEFAULT_DRYRUN_TIMEOUT_SECONDS = 5.0
_METADATA_QUERY_RE = re.compile(r"^\s*(SHOW|DESC(RIBE)?|EXPLAIN|USE|SET)\b", re.IGNORECASE)


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


def _should_dry_run(db_type: str) -> bool:
    dt = (db_type or "").strip().lower()
    if not dt or dt in DRYRUN_UNSUPPORTED:
        return False
    cfg = get_query_validator_config()
    if not cfg.enabled or not cfg.enable_layer3_dryrun:
        return False
    if dt in DRYRUN_DEFAULT_ENABLED:
        return True
    if dt in DRYRUN_OPTIONAL_SLOW and cfg.enable_dryrun_slow_engines:
        return True
    return False


# ---------------------------------------------------------------------------
# Default EXPLAIN executor (httpx against custom_metrics_query_url)
# ---------------------------------------------------------------------------


def _get_custom_metrics_query_url() -> str:
    return getattr(dynamic_settings, "custom_metrics_query_url", "") or ""


async def _default_explain_executor(
    explain_query: str,
    datasource_name: str,
    timeout_seconds: float = _DEFAULT_DRYRUN_TIMEOUT_SECONDS,
) -> dict:
    """Run ``EXPLAIN`` against the real datasource-query service.

    Returns the parsed JSON dict. Never raises — callers interpret any
    exception or non-dict response as "pass" (benefit of the doubt).
    """
    url = _get_custom_metrics_query_url()
    if not url:
        return {}
    payload = {
        "datasource": {"name": datasource_name},
        "statement": explain_query,
        "options": {"maxRows": 1},
    }
    try:
        async with httpx.AsyncClient(timeout=timeout_seconds) as client:
            resp = await client.post(url, json=payload)
            try:
                data = resp.json()
            except Exception:  # noqa: BLE001
                return {}
            return data if isinstance(data, dict) else {}
    except Exception as exc:  # noqa: BLE001
        logger.debug("default EXPLAIN executor raised: %s — pass", exc)
        return {}


def _extract_error_message(resp: dict) -> Optional[str]:
    """Return a non-empty error message from a downstream EXPLAIN response.

    alert-api conventionally returns ``status.code == 30005`` for query
    errors (invalid SQL / missing tables / columns), but we don't hard-code
    that code: any non-zero ``status.code`` with a non-empty
    ``status.detail`` counts. Ambiguous responses (no detail) fall through
    as "pass".
    """
    if not isinstance(resp, dict):
        return None
    status = resp.get("status") or {}
    if not isinstance(status, dict):
        return None
    code = status.get("code")
    detail = (status.get("detail") or "").strip()
    if isinstance(code, int) and code != 0 and detail:
        return detail
    return None


async def _remote_dry_run(
    db_type: str,
    query: str,
    datasource_name: str,
    timeout_seconds: float,
) -> RuleResult:
    explain_query = f"EXPLAIN {query}"
    try:
        resp = await asyncio.wait_for(
            _default_explain_executor(explain_query, datasource_name, timeout_seconds),
            timeout=timeout_seconds,
        )
    except asyncio.TimeoutError:
        logger.debug("dry-run timeout for %s — pass", db_type)
        return RuleResult(valid=True)
    except Exception as exc:  # noqa: BLE001
        logger.debug("dry-run raised for %s: %s — pass", db_type, exc)
        return RuleResult(valid=True)

    err = _extract_error_message(resp)
    if err:
        truncated = err if len(err) <= 500 else err[:497] + "..."
        return RuleResult(
            valid=False,
            errors=[f"Downstream rejected EXPLAIN: {truncated}"],
        )
    return RuleResult(valid=True)


# ---------------------------------------------------------------------------
# Public entrypoint
# ---------------------------------------------------------------------------


async def dry_run_query(
    db_type: str,
    query: str,
    *,
    datasource_name: Optional[str] = None,
    timeout_seconds: float = _DEFAULT_DRYRUN_TIMEOUT_SECONDS,
) -> RuleResult:
    """Run Layer 3 semantic validation if the engine + config allow it.

    Args:
        db_type: Engine identifier (case-insensitive).
        query: Raw query string.
        datasource_name: Target datasource name (required — Layer 3 sends
            ``EXPLAIN`` to the same downstream service the real query uses).
            When ``None``, Layer 3 is skipped.
        timeout_seconds: Timeout applied to each remote EXPLAIN call.

    Returns ``RuleResult(valid=True)`` whenever Layer 3 is disabled, not
    applicable to the engine, or the downstream call is ambiguous.
    """
    dt = (db_type or "").strip().lower()
    if not _should_dry_run(dt):
        return RuleResult(valid=True)
    if not datasource_name:
        return RuleResult(valid=True)
    if _METADATA_QUERY_RE.match(query):
        return RuleResult(valid=True)
    return await _remote_dry_run(dt, query, datasource_name, timeout_seconds)
