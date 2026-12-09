"""Lifesaver service client.

Calls atticus-lifesaver REST endpoints used by the Experiment Harness
AI assistant. Follows the project HTTP client pattern (see
``CLAUDE.md`` and ``alert_api/client.py``):

- Connection pooling via shared ``httpx.AsyncClient``
- Retry with exponential backoff on transient failures
- Cookie pass-through so user-scoped endpoints (``/experiments``,
  ``/experiments/validate``) authenticate as the calling user.

The cookie is pulled from per-call kwargs, not module state.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Optional

import httpx

from atticus.infra.config import dynamic_settings
from atticus.tools.retry import TRANSIENT_EXCEPTIONS, with_retry

logger = logging.getLogger(__name__)

DEFAULT_LOCAL_LIFESAVER_BASE_URL = "http://127.0.0.1:8110"


# ── Endpoint paths ───────────────────────────────────────────────────
OPTIONS_ALL_PATH = "/lifesaver/options/all"
TRY_SAMPLE_PATH = "/lifesaver/options/try-sample"
EVALUATOR_DRY_RUN_PATH = "/lifesaver/evaluator/dry-run"
EXPERIMENTS_LIST_PATH = "/lifesaver/experiments"
EXPERIMENTS_VALIDATE_PATH = "/lifesaver/experiments/validate"


class LifesaverApiError(Exception):
    """Base exception for lifesaver API errors."""

    def __init__(self, message: str, code: Optional[int] = None):
        super().__init__(message)
        self.code = code


class LifesaverClient:
    """Async client for atticus-lifesaver."""

    def __init__(self, base_url: str, timeout: float = 15.0):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._client = httpx.AsyncClient(
            timeout=self.timeout,
            limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
        )

    async def close(self) -> None:
        await self._client.aclose()

    @staticmethod
    def _headers(cookie: Optional[str]) -> dict[str, str]:
        h = {"Content-Type": "application/json"}
        if cookie:
            h["Cookie"] = cookie
        return h

    @with_retry(max_retries=2)
    async def _get(
        self, url: str, *, headers: dict[str, str], params: Optional[dict] = None
    ) -> httpx.Response:
        return await self._client.get(url, headers=headers, params=params)

    @with_retry(max_retries=2)
    async def _post(
        self, url: str, *, headers: dict[str, str], json: dict[str, Any]
    ) -> httpx.Response:
        return await self._client.post(url, headers=headers, json=json)

    def _check(self, data: dict[str, Any], op: str) -> dict[str, Any]:
        status = data.get("status") or {}
        code = status.get("code", -1)
        if code != 0:
            raise LifesaverApiError(f"{op}: {status.get('detail') or 'upstream error'}", code=code)
        body = data.get("body")
        if body is None:
            raise LifesaverApiError(f"{op}: empty body")
        return body

    async def get_options(self, cookie: Optional[str] = None) -> dict[str, Any]:
        url = f"{self.base_url}{OPTIONS_ALL_PATH}"
        try:
            resp = await self._get(url, headers=self._headers(cookie))
            resp.raise_for_status()
            return self._check(resp.json(), "get_options")
        except TRANSIENT_EXCEPTIONS as e:
            raise LifesaverApiError(f"get_options: connection failed - {e}") from e
        except httpx.HTTPStatusError as e:
            raise LifesaverApiError(f"get_options: HTTP {e.response.status_code}") from e
        except (json.JSONDecodeError, ValueError) as e:
            raise LifesaverApiError(f"get_options: invalid JSON response - {e}") from e

    async def try_sample(
        self, payload: dict[str, Any], cookie: Optional[str] = None
    ) -> dict[str, Any]:
        url = f"{self.base_url}{TRY_SAMPLE_PATH}"
        try:
            resp = await self._post(url, headers=self._headers(cookie), json=payload)
            resp.raise_for_status()
            return self._check(resp.json(), "try_sample")
        except TRANSIENT_EXCEPTIONS as e:
            raise LifesaverApiError(f"try_sample: connection failed - {e}") from e
        except httpx.HTTPStatusError as e:
            raise LifesaverApiError(f"try_sample: HTTP {e.response.status_code}") from e
        except (json.JSONDecodeError, ValueError) as e:
            raise LifesaverApiError(f"try_sample: invalid JSON response - {e}") from e

    async def dry_run_evaluator(
        self, payload: dict[str, Any], cookie: Optional[str] = None
    ) -> dict[str, Any]:
        url = f"{self.base_url}{EVALUATOR_DRY_RUN_PATH}"
        try:
            resp = await self._post(url, headers=self._headers(cookie), json=payload)
            resp.raise_for_status()
            return self._check(resp.json(), "dry_run_evaluator")
        except TRANSIENT_EXCEPTIONS as e:
            raise LifesaverApiError(f"dry_run_evaluator: connection failed - {e}") from e
        except httpx.HTTPStatusError as e:
            raise LifesaverApiError(f"dry_run_evaluator: HTTP {e.response.status_code}") from e
        except (json.JSONDecodeError, ValueError) as e:
            raise LifesaverApiError(f"dry_run_evaluator: invalid JSON response - {e}") from e

    async def list_experiments(
        self,
        *,
        keyword: Optional[str] = None,
        datasource: Optional[str] = None,
        created_by: Optional[str] = None,
        page: int = 1,
        page_size: int = 20,
        cookie: Optional[str] = None,
    ) -> dict[str, Any]:
        url = f"{self.base_url}{EXPERIMENTS_LIST_PATH}"
        params: dict[str, Any] = {"page": page, "page_size": page_size}
        if keyword:
            params["keyword"] = keyword
        if datasource:
            params["datasource"] = datasource
        if created_by:
            params["created_by"] = created_by
        try:
            resp = await self._get(url, headers=self._headers(cookie), params=params)
            resp.raise_for_status()
            return self._check(resp.json(), "list_experiments")
        except TRANSIENT_EXCEPTIONS as e:
            raise LifesaverApiError(f"list_experiments: connection failed - {e}") from e
        except httpx.HTTPStatusError as e:
            raise LifesaverApiError(f"list_experiments: HTTP {e.response.status_code}") from e
        except (json.JSONDecodeError, ValueError) as e:
            raise LifesaverApiError(f"list_experiments: invalid JSON response - {e}") from e

    async def validate_spec(
        self, spec: dict[str, Any], cookie: Optional[str] = None
    ) -> dict[str, Any]:
        url = f"{self.base_url}{EXPERIMENTS_VALIDATE_PATH}"
        try:
            resp = await self._post(url, headers=self._headers(cookie), json={"spec": spec})
            resp.raise_for_status()
            return self._check(resp.json(), "validate_spec")
        except TRANSIENT_EXCEPTIONS as e:
            raise LifesaverApiError(f"validate_spec: connection failed - {e}") from e
        except httpx.HTTPStatusError as e:
            raise LifesaverApiError(f"validate_spec: HTTP {e.response.status_code}") from e
        except (json.JSONDecodeError, ValueError) as e:
            raise LifesaverApiError(f"validate_spec: invalid JSON response - {e}") from e


# ── Singleton factory ─────────────────────────────────────────────────
_client_instance: Optional[LifesaverClient] = None


def get_lifesaver_client() -> LifesaverClient:
    """Return a process-wide LifesaverClient (falls back to localhost if unconfigured)."""
    global _client_instance
    if _client_instance is not None:
        return _client_instance

    base_url = (
        getattr(dynamic_settings, "lifesaver_base_url", None) or DEFAULT_LOCAL_LIFESAVER_BASE_URL
    ).strip()

    _client_instance = LifesaverClient(base_url=base_url)
    return _client_instance
