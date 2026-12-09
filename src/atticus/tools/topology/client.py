"""HTTP client for the Service Topology API.

Replaces the previous MCP-based integration. Direct HTTP against
``https://rhino.fintopia.tech`` (no auth required). Responses follow the
standard envelope ``{"status": {"code": 0, "detail": ""}, "body": {...}}``
and are recursively unwrapped to the innermost ``body`` payload (some
endpoints, e.g. ``/topology/edge/iface-metrics``, return doubly-nested
envelopes). A non-zero ``status.code`` at any layer raises
:class:`TopologyAPIError`.
"""

from __future__ import annotations

from typing import Any, Optional

import httpx

from atticus.infra.config import dynamic_settings


class TopologyAPIError(RuntimeError):
    """Raised when the Topology API returns a non-zero envelope status code."""


class TopologyAPIClient:
    """Minimal Topology HTTP client (no auth)."""

    def __init__(self, base_url: Optional[str] = None, timeout_seconds: int = 15):
        self.base_url = (
            base_url
            or getattr(dynamic_settings, "topology_api_base_url", "")
            or ""
        ).rstrip("/")
        self.timeout_seconds = timeout_seconds

    def _url(self, path: str) -> str:
        if not self.base_url:
            raise RuntimeError(
                "Topology API base URL not configured (topology_api_base_url)."
            )
        if not path.startswith("/"):
            path = "/" + path
        return f"{self.base_url}{path}"

    async def get(
        self,
        path: str,
        params: Optional[dict[str, Any]] = None,
    ) -> Any:
        """GET *path* with *params* and return the unwrapped ``body``.

        Raises:
            TopologyAPIError: envelope ``status.code`` is non-zero.
            httpx.HTTPError: transport / HTTP-level failures (propagated).
        """
        url = self._url(path)
        clean_params = self._clean_params(params)
        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            resp = await client.get(url, params=clean_params)
            resp.raise_for_status()
            data = resp.json()

        return self._unwrap(path, data)

    @staticmethod
    def _unwrap(path: str, payload: Any) -> Any:
        """Recursively strip ``{status, body}`` envelopes.

        Some Topology endpoints (notably ``/topology/edge/iface-metrics``)
        return a doubly-wrapped payload: ``{status, body: {status, body: ...}}``.
        We peel envelopes until the inner payload no longer matches the shape
        so callers always receive the actual data.
        """
        depth = 0
        while (
            isinstance(payload, dict)
            and depth < 5
            and "body" in payload
            and isinstance(payload.get("status"), dict)
        ):
            status = payload["status"]
            code = status.get("code")
            if code not in (0, "0", None):
                detail = status.get("detail") or ""
                raise TopologyAPIError(
                    f"Topology API {path} status.code={code} detail={detail!r}"
                )
            payload = payload.get("body")
            depth += 1
        return payload

    @staticmethod
    def _clean_params(params: Optional[dict[str, Any]]) -> dict[str, Any]:
        """Drop ``None`` values so httpx doesn't serialize them as ``None`` strings."""
        if not params:
            return {}
        out: dict[str, Any] = {}
        for key, value in params.items():
            if value is None:
                continue
            if isinstance(value, bool):
                out[key] = "true" if value else "false"
            else:
                out[key] = value
        return out
