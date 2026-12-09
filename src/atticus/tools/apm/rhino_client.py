from __future__ import annotations

from typing import Any, Optional

import httpx

from atticus.infra.config import dynamic_settings


class RhinoAPMClient:
    """Minimal Rhino APM HTTP client (no auth)."""

    def __init__(self, base_url: Optional[str] = None, timeout_seconds: int = 30):
        self.base_url = (base_url or getattr(dynamic_settings, "apm_rhino_base_url", "") or "").rstrip("/")
        self.timeout_seconds = timeout_seconds

    def _url(self, path: str) -> str:
        if not self.base_url:
            raise RuntimeError("Rhino APM base URL not configured (apm_rhino_base_url).")
        if not path.startswith("/"):
            path = "/" + path
        return f"{self.base_url}{path}"

    async def post_json(
        self,
        path: str,
        payload: dict[str, Any],
        headers: Optional[dict[str, str]] = None,
    ) -> dict[str, Any]:
        url = self._url(path)
        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            resp = await client.post(url, json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()
            if isinstance(data, dict):
                return data
            return {"body": data}

