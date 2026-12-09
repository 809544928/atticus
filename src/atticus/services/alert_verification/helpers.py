"""Shared helpers for alert verifiers."""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timezone, timedelta
from typing import Any, Optional

import httpx

from atticus.infra.config import dynamic_settings
from atticus.tools.apm.appcenter_client import AppCenterClient
from atticus.tools.logs.sls_client import SLSClient

logger = logging.getLogger(__name__)

_LOGSTORE_CACHE: dict[tuple[str, str], tuple[float, Optional[str]]] = {}
_LOGSTORE_CACHE_TTL_SECONDS = 600
_BEIJING_TZ = timezone(timedelta(hours=8))


def format_time_range_beijing(start_ms: int, end_ms: int) -> str:
    """Format a ms-epoch time range as ``YYYY-MM-DD HH:MM:SS ~ HH:MM:SS (北京时间)``."""
    start_dt = datetime.fromtimestamp(start_ms / 1000, tz=_BEIJING_TZ)
    end_dt = datetime.fromtimestamp(end_ms / 1000, tz=_BEIJING_TZ)
    if start_dt.date() == end_dt.date():
        return f"{start_dt.strftime('%Y-%m-%d %H:%M:%S')} ~ {end_dt.strftime('%H:%M:%S')} (北京时间)"
    return f"{start_dt.strftime('%Y-%m-%d %H:%M:%S')} ~ {end_dt.strftime('%Y-%m-%d %H:%M:%S')} (北京时间)"


def resolve_istio_logstore() -> str:
    return getattr(dynamic_settings, "istio_logstore", None) or "istio"


def get_sls_client() -> SLSClient:
    return SLSClient()


async def resolve_istio_app_name(app_name: str) -> str:
    """Resolve the ``_app_`` value used in Istio logs (= k8s deployment_name).

    Falls back to *app_name* itself when AppCenter lookup fails.
    """
    try:
        client = AppCenterClient()
        deployment_name = await client.resolve_deployment_name(app_name=app_name)
        if deployment_name:
            return deployment_name
    except Exception:
        logger.debug("Failed to resolve deployment_name for '%s'", app_name, exc_info=True)
    return app_name


async def resolve_region(app_name: str, metadata: dict[str, Any]) -> Optional[str]:
    """Resolve SLS region from metadata or AppCenter."""
    region = str(metadata.get("dataSourceRegion") or metadata.get("region") or "").strip()
    if region:
        return region
    try:
        client = AppCenterClient()
        return await client.resolve_app_region_exact(name=app_name)
    except Exception:
        return None


async def fetch_alert_config(config_id: str) -> Optional[dict[str, Any]]:
    """Fetch full alert rule config by id via ``GET {alert_api_base_url}/alertConfig?id=xxx``.

    This endpoint does not require cookie auth, unlike the ``/alert-admin/alertConfig``
    proxy used by the frontend.

    Returns the raw body dict (matching ``AlertConfigBody`` shape), or None.
    """
    base_url = (getattr(dynamic_settings, "alert_api_base_url", "") or "").rstrip("/")
    if not base_url:
        logger.warning("fetch_alert_config: alert_api_base_url not configured")
        return None

    url = f"{base_url}/alertConfig"
    params = {"id": str(config_id).strip()}

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(url, params=params)
            resp.raise_for_status()
            data = resp.json()
    except Exception as e:
        logger.warning("fetch_alert_config failed for id=%s: %s", config_id, e, exc_info=True)
        return None

    body = data.get("body") if isinstance(data, dict) else None
    if not isinstance(body, dict):
        return None
    return body


def resolve_region_from_config(config: Optional[dict[str, Any]]) -> Optional[str]:
    """Resolve region from fetched alert config body."""
    if not config:
        return None
    region = str(config.get("dataSourceRegion") or config.get("region") or "").strip()
    return region or None


def get_node_id_from_config(config: Optional[dict[str, Any]], fallback: str) -> str:
    """Resolve alert nodeId from config, falling back to provided app name."""
    if config:
        node_id = str(config.get("nodeId") or "").strip()
        if node_id:
            return node_id
    return fallback


async def resolve_service_logstore(app_name: str, region: Optional[str]) -> Optional[str]:
    """Resolve service logstore from Rhino logstore API."""
    base_url = (getattr(dynamic_settings, "apm_rhino_base_url", "") or "").rstrip("/")
    if not base_url:
        return None

    raw_config = getattr(dynamic_settings, "sls_region_config", None)
    config_json: Optional[dict[str, Any]] = None
    if raw_config is not None:
        try:
            if isinstance(raw_config, str):
                config_json = json.loads(raw_config)
            elif isinstance(raw_config, dict):
                config_json = raw_config
        except Exception:
            config_json = None

    resolved_region = region or getattr(dynamic_settings, "sls_default_region", None) or "cn"
    project = (config_json.get(resolved_region, {}) or {}).get("projectName") if config_json else resolved_region
    project = project or resolved_region

    cache_key = (project, app_name)
    now = time.monotonic()
    cached = _LOGSTORE_CACHE.get(cache_key)
    if cached is not None:
        expires_at, value = cached
        if now < expires_at:
            return value

    try:
        url = f"{base_url}/api/v1/logservice/logstore/list"
        params = {"project": project, "name": app_name, "pageSize": 20, "page": 1}
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(url, params=params)
            resp.raise_for_status()
            data = resp.json()

        logstores = (data.get("body") or {}).get("logstores") or []
        logstore_name: Optional[str] = None
        for item in logstores:
            if isinstance(item, dict) and item.get("logstore") and item.get("app") == app_name:
                logstore_name = item["logstore"]
                break
        if logstore_name is None:
            for item in logstores:
                if isinstance(item, dict) and item.get("logstore"):
                    logstore_name = item["logstore"]
                    break

        _LOGSTORE_CACHE[cache_key] = (now + _LOGSTORE_CACHE_TTL_SECONDS, logstore_name)
        return logstore_name
    except Exception as exc:
        logger.warning("resolve_service_logstore failed for app=%s: %s", app_name, exc, exc_info=True)
        return None


def extract_thresholds(
    config: Optional[dict[str, Any]],
    *,
    default_warn: float,
    default_err: Optional[float] = None,
) -> tuple[float, Optional[float]]:
    """Extract the most sensitive warnMax/errMax across all threshold groups.

    For "exceeds max" rules, the *smallest* max across groups is the easiest to
    trigger, so we take min().
    """
    warn_candidates: list[float] = []
    err_candidates: list[float] = []

    for group in _iter_threshold_groups(config):
        if group.get("warnMax") is not None:
            warn_candidates.append(float(group["warnMax"]))
        if group.get("errMax") is not None:
            err_candidates.append(float(group["errMax"]))

    warn = min(warn_candidates) if warn_candidates else default_warn
    err = min(err_candidates) if err_candidates else default_err
    return warn, err


def extract_min_thresholds(
    config: Optional[dict[str, Any]],
    *,
    default_warn: float,
    default_err: Optional[float] = None,
) -> tuple[float, Optional[float]]:
    """Extract the most sensitive warnMin/errMin across all threshold groups.

    For "below min" rules (e.g. success rate), the *largest* min across groups
    is the easiest to trigger, so we take max().
    """
    warn_candidates: list[float] = []
    err_candidates: list[float] = []

    for group in _iter_threshold_groups(config):
        if group.get("warnMin") is not None:
            warn_candidates.append(float(group["warnMin"]))
        if group.get("errMin") is not None:
            err_candidates.append(float(group["errMin"]))

    warn = max(warn_candidates) if warn_candidates else default_warn
    err = max(err_candidates) if err_candidates else default_err
    return warn, err


def _iter_threshold_groups(config: Optional[dict[str, Any]]):
    """Yield all group dicts from alertConfig.thresholds."""
    if not config:
        return
    alert_config = config.get("alertConfig")
    if not isinstance(alert_config, dict):
        return
    for threshold_item in alert_config.get("thresholds") or []:
        if not isinstance(threshold_item, dict):
            continue
        for group in threshold_item.get("groups") or []:
            if isinstance(group, dict):
                yield group
