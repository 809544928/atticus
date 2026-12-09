from __future__ import annotations

import time
from typing import Any, Optional

import httpx

from atticus.infra.config import dynamic_settings


class AppCenterClient:
    """Minimal AppCenter OpenAPI client used to resolve appId by app name."""

    # Class-level caches shared across all instances
    _app_records_cache: dict[tuple[str, str], tuple[float, list[dict[str, Any]]]] = {}
    _deployment_name_cache: dict[str, tuple[float, Optional[str]]] = {}

    def __init__(
        self,
        base_url: Optional[str] = None,
        timeout_seconds: int = 15,
        cache_ttl_seconds: int = 600,
    ):
        self.base_url = (
            base_url or getattr(dynamic_settings, "apm_appcenter_base_url", "") or ""
        ).rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.cache_ttl_seconds = max(0, int(cache_ttl_seconds))

    def _url(self, path: str) -> str:
        if not self.base_url:
            raise RuntimeError("AppCenter base URL not configured (apm_appcenter_base_url).")
        if not path.startswith("/"):
            path = "/" + path
        return f"{self.base_url}{path}"

    async def _fetch_app_records(self, *, name: str, status: str = "运行中") -> list[dict[str, Any]]:
        cache_key = (name, status)
        now = time.monotonic()
        if self.cache_ttl_seconds > 0:
            cached = self._app_records_cache.get(cache_key)
            if cached:
                expires_at, records = cached
                if now < expires_at:
                    return records

        url = self._url("/api/v1/openApi/app/list")
        params = {
            "page": 1,
            "pageSize": 999,
            "sort": 1,
            "status": status,
            "name": name,
        }
        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            resp = await client.get(url, params=params)
            resp.raise_for_status()
            data = resp.json()

        # Expected shape:
        # { status: { code: 0, ... }, body: { data: [ {id, name, region, ...}, ... ] } }
        body = data.get("body") if isinstance(data, dict) else None
        records = (body or {}).get("data") if isinstance(body, dict) else None
        if not isinstance(records, list):
            return []
        filtered = [item for item in records if isinstance(item, dict)]
        if self.cache_ttl_seconds > 0:
            self._app_records_cache[cache_key] = (now + self.cache_ttl_seconds, filtered)
        return filtered

    async def list_applications(
        self,
        *,
        name: Optional[str] = None,
        page: int = 1,
        page_size: int = 20,
        region: Optional[str] = None,
    ) -> dict[str, Any]:
        """List applications with pagination, proxying to AppCenter.

        Returns the raw body dict: {"data": [...], "total": N}.
        The *region* parameter is forwarded as ``fintopia-rhino-region`` header.
        """
        url = self._url("/api/v1/openApi/app/list")
        params: dict[str, Any] = {
            "page": page,
            "pageSize": page_size,
            "sort": 1,
        }
        if name:
            params["name"] = name

        headers: dict[str, str] = {}
        if region:
            headers["fintopia-rhino-region"] = region

        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            resp = await client.get(url, params=params, headers=headers)
            resp.raise_for_status()
            data = resp.json()

        body = data.get("body") if isinstance(data, dict) else None
        if not isinstance(body, dict):
            return {"data": [], "total": 0}

        records = body.get("data")
        if not isinstance(records, list):
            records = []

        return {"data": records, "total": body.get("total", 0)}

    async def resolve_app_id_exact(self, *, name: str, status: str = "运行中") -> Optional[int]:
        """Resolve appId by exact name match.

        AppCenter API supports fuzzy search by 'name', so we must filter results
        to find the record whose 'name' equals the requested name.
        """
        records = await self._fetch_app_records(name=name, status=status)
        for item in records:
            if item.get("name") == name:
                app_id = item.get("id")
                try:
                    return int(app_id)
                except Exception:
                    return None
        return None

    async def resolve_app_region_exact(self, *, name: str, status: str = "运行中") -> Optional[str]:
        """Resolve region by exact app name match (Rhino header)."""
        records = await self._fetch_app_records(name=name, status=status)
        for item in records:
            if item.get("name") == name:
                region = item.get("region")
                if isinstance(region, str) and region.strip():
                    return region.strip()
                return None
        return None

    async def resolve_deployment_name(self, *, app_name: str, env: str = "prod") -> Optional[str]:
        """Resolve k8s deployment_name from app_name via appConfig API.

        Istio access logs record ``_app_`` = deployment_name (e.g.,
        ``java-yqg-risk-internal-api-offline``), which may differ from the
        AppCenter app_name (e.g., ``cn-cashloan-yqg-risk-internal-api-offline``).

        Response shape::

            body -> {env} -> {cluster} -> { deployment_name, namespace, ... }

        Returns the first deployment_name found for the given env, or None.
        """
        now = time.monotonic()
        cache_key = f"{app_name}:{env}"
        if self.cache_ttl_seconds > 0:
            cached = self._deployment_name_cache.get(cache_key)
            if cached:
                expires_at, value = cached
                if now < expires_at:
                    return value

        try:
            url = self._url("/api/v1/openApi/appConfig/listByApp")
            params = {"app_name": app_name}
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                resp = await client.get(url, params=params)
                resp.raise_for_status()
                data = resp.json()

            body = data.get("body") if isinstance(data, dict) else None
            if not isinstance(body, dict):
                return None

            env_data = body.get(env)
            if not isinstance(env_data, dict):
                return None

            for _cluster, cluster_cfg in env_data.items():
                if isinstance(cluster_cfg, dict):
                    dn = cluster_cfg.get("deployment_name")
                    if isinstance(dn, str) and dn.strip():
                        result = dn.strip()
                        if self.cache_ttl_seconds > 0:
                            self._deployment_name_cache[cache_key] = (now + self.cache_ttl_seconds, result)
                        return result

            if self.cache_ttl_seconds > 0:
                self._deployment_name_cache[cache_key] = (now + self.cache_ttl_seconds, None)
            return None
        except Exception:
            return None

