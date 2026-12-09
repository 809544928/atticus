"""Resolve LLM routing for alert analysis from dynamic config (by alertType).

The ``alert_analysis_model_routing`` value (looked up by ``alertType`` then
``default``) points to either:

* a **model name** (``llm_model_config`` key) → single-model path (that model +
  its static 429 ``llm_fallback_chain``); or
* a **pool name** (``llm_model_pools`` key) → multi-vendor routing: a primary is
  picked up front and the pool name is passed for on-failure fallback.

``resolve_alert_model_and_pool`` is the resolver the request entry points use; it
returns ``(model_name, pool_name)`` so both entries stay free of routing detail.
"""

from __future__ import annotations

import json
import logging
from typing import Optional

from atticus.infra.config import get_config_value

logger = logging.getLogger(__name__)


def _resolve_routing_value(*, alert_type: str = "") -> Optional[str]:
    """Raw routing value (model OR pool name) for ``alertType`` → ``default``.

    Config is a flat JSON object keyed by ``alertType`` strings (e.g.
    ``CUSTOMIZE``); ``default`` is used when ``alert_type`` is empty/unlisted.
    Returns None when nothing is configured.
    """
    raw = get_config_value("alert_analysis_model_routing") or "{}"
    try:
        cfg = json.loads(raw) if isinstance(raw, str) else raw
    except (json.JSONDecodeError, TypeError):
        logger.warning("alert_analysis_model_routing parse error, skip routing")
        return None

    if not isinstance(cfg, dict):
        return None

    at = (alert_type or "").strip()
    if at and at in cfg:
        m = cfg[at]
        if isinstance(m, str) and m.strip():
            return m.strip()

    d = cfg.get("default")
    if isinstance(d, str) and d.strip():
        return d.strip()

    return None


def resolve_alert_pool_name(*, alert_type: str = "") -> Optional[str]:
    """Return the pool name for ``alert_type`` if the routing value names a pool.

    This is a lightweight check (no ``pick``) so callers that already have a
    decided ``model_name`` can still benefit from pool-based fallback.
    Returns None when routing is unconfigured or the value names a model.
    """
    value = _resolve_routing_value(alert_type=alert_type)
    if not value:
        return None

    from atticus.infra import model_router

    pool = model_router.get_pool(value)
    return value if pool else None


async def resolve_alert_model_and_pool(
    *, alert_type: str = ""
) -> tuple[Optional[str], Optional[str]]:
    """Resolve ``(model_name, pool_name)`` for an alert-analysis request.

    * value names a **pool** → pick the primary now (one ``model_router.pick``)
      and return ``(picked_primary, pool_name)``; the pool is consulted again
      only if the primary call fails.
    * value names a **model** → ``(model_name, None)`` (single-model path).
    * nothing configured → ``(None, None)`` (caller keeps the agent default).
    """
    value = _resolve_routing_value(alert_type=alert_type)
    if not value:
        return None, None

    from atticus.infra import model_router

    pool = model_router.get_pool(value)
    if pool:
        picked = await model_router.pick(pool, set(), model_router.load_params())
        return (picked or pool[0]), value
    return value, None
