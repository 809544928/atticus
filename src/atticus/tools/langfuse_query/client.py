"""Langfuse HTTP client.

Two access paths live here side-by-side:

1. Public API (Basic Auth, pk/sk): used by the quality-risk *scanning* phase
   (``collect_candidates``) because it's the contract Langfuse supports publicly
   and works even if the admin session token rotates.

2. Internal tRPC (Session Cookie): used by the *Analyst Agent* tools
   (``langfuse_get_trace`` / ``langfuse_get_observation``). The public trace
   endpoint (GET /api/public/traces/{id}) returns HTTP 500 for traces whose
   observations exceed 80 MB, so we fall back to the tRPC endpoint
   ``traces.byIdWithObservationsAndScores`` which returns a *stripped*
   representation (large input/output/metadata fields are not included in the
   observations list — only the trace-level fields need client-side trimming).

The client follows the pattern from ``atticus.tools.phabricator.client``:
shared httpx.AsyncClient with pooling, @with_retry on transient failures,
module-level singleton factory.
"""

from __future__ import annotations

import base64
import json
import logging
from typing import Any, Optional
from urllib.parse import quote

import httpx

from atticus.infra import dynamic_settings
from atticus.tools.retry import with_retry

logger = logging.getLogger(__name__)

_DEFAULT_TEXT_TRIM = 8000
_DEFAULT_METADATA_TRIM = 2000

_NO_RETRY_CODES = {200, 400, 401, 403, 404}


class LangfuseClientError(Exception):
    """Base error for LangfuseClient."""


class LangfuseTRPCNotConfigured(LangfuseClientError):
    """Raised when tRPC access is attempted without session token / project id."""


class LangfuseTRPCUnauthorized(LangfuseClientError):
    """Raised when tRPC responds 401/403 (token invalid/expired)."""


def _truncate_text(value: Any, max_chars: int) -> tuple[Any, bool, int]:
    """Trim arbitrary value (dict/list/str/etc.) to ``max_chars`` after JSON-dumping.

    Returns (trimmed_value, was_truncated, original_size).
    Non-string values are JSON-serialised first; if they fit under the limit we
    return them unchanged. If trimmed we return the truncated string with a
    ``... [truncated]`` suffix.
    """
    if value is None:
        return None, False, 0
    if isinstance(value, str):
        size = len(value)
        if size <= max_chars:
            return value, False, size
        return value[:max_chars] + "\n... [truncated]", True, size
    # fallback: serialize for size check
    try:
        serialized = json.dumps(value, ensure_ascii=False, default=str)
    except Exception:
        serialized = str(value)
    size = len(serialized)
    if size <= max_chars:
        return value, False, size
    return serialized[:max_chars] + "\n... [truncated]", True, size


def trim_io_fields(
    obj: dict[str, Any],
    *,
    text_max: int = _DEFAULT_TEXT_TRIM,
    metadata_max: int = _DEFAULT_METADATA_TRIM,
) -> dict[str, Any]:
    """Trim ``input`` / ``output`` / ``metadata`` of a trace/observation dict.

    Mutates and returns the same dict, adding ``input_truncated`` /
    ``input_original_size`` / ... sibling keys for downstream agents to reason
    about truncation.
    """
    if not isinstance(obj, dict):
        return obj

    for key, limit in (("input", text_max), ("output", text_max), ("metadata", metadata_max)):
        if key not in obj:
            continue
        trimmed, was_trunc, original_size = _truncate_text(obj.get(key), limit)
        obj[key] = trimmed
        obj[f"{key}_truncated"] = bool(was_trunc)
        obj[f"{key}_original_size"] = int(original_size)
    return obj


def _basic_auth_header(public_key: str, secret_key: str) -> str:
    credentials = f"{public_key}:{secret_key}"
    return "Basic " + base64.b64encode(credentials.encode()).decode()


class LangfuseClient:
    """Async Langfuse client with dual-path access.

    Use ``get_langfuse_client()`` as the entry point; direct instantiation is
    allowed for tests but not recommended for callers.
    """

    def __init__(
        self,
        *,
        host: str,
        public_key: Optional[str] = None,
        secret_key: Optional[str] = None,
        project_id: Optional[str] = None,
        admin_session_token: Optional[str] = None,
        timeout: float = 30.0,
    ):
        self.host = host.rstrip("/")
        self.public_key = public_key or ""
        self.secret_key = secret_key or ""
        self.project_id = (project_id or "").strip()
        self.admin_session_token = (admin_session_token or "").strip()
        self.timeout = timeout
        self._client = httpx.AsyncClient(
            timeout=self.timeout,
            limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
        )

    async def close(self) -> None:
        await self._client.aclose()

    # ------------------------------------------------------------------
    # Common helpers
    # ------------------------------------------------------------------

    def _public_headers(self) -> dict[str, str]:
        return {
            "Authorization": _basic_auth_header(self.public_key, self.secret_key),
            "Accept": "application/json",
        }

    def _trpc_cookies(self) -> dict[str, str]:
        if not self.admin_session_token:
            raise LangfuseTRPCNotConfigured(
                "langfuse_admin_session_token is not configured; tRPC access disabled"
            )
        # Langfuse uses next-auth; session cookie name differs between dev/prod.
        # Prod (https) uses __Secure- prefix. We set both to be safe — servers
        # ignore unknown cookies.
        return {
            "next-auth.session-token": self.admin_session_token,
            "__Secure-next-auth.session-token": self.admin_session_token,
        }

    def _require_trpc_config(self) -> None:
        if not self.project_id:
            raise LangfuseTRPCNotConfigured(
                "langfuse_project_id is not configured; tRPC access disabled"
            )
        if not self.admin_session_token:
            raise LangfuseTRPCNotConfigured(
                "langfuse_admin_session_token is not configured; tRPC access disabled"
            )

    # ------------------------------------------------------------------
    # Public API (Basic Auth) — used by scanning phase
    # ------------------------------------------------------------------

    @with_retry(max_retries=2)
    async def _public_get(self, path: str, params: dict[str, Any]) -> httpx.Response:
        resp = await self._client.get(
            f"{self.host}{path}",
            headers=self._public_headers(),
            params=params,
        )
        return resp

    async def _public_delete(self, path: str, json_body: dict[str, Any]) -> httpx.Response:
        # No @with_retry: DELETE is not idempotent in terms of side-effects
        # (each call re-enqueues a Langfuse deletion job); on transient failure
        # we let the caller decide.
        headers = self._public_headers()
        headers["Content-Type"] = "application/json"
        resp = await self._client.request(
            "DELETE",
            f"{self.host}{path}",
            headers=headers,
            json=json_body,
        )
        return resp

    async def list_traces(
        self,
        *,
        from_timestamp: str,
        to_timestamp: str,
        page: int = 1,
        limit: int = 100,
        tags: Optional[str] = None,
        order_by: Optional[str] = None,
    ) -> dict[str, Any]:
        """Call ``GET /api/public/traces`` with pagination.

        Returns the raw JSON dict: ``{"data": [...], "meta": {...}}``.
        """
        params: dict[str, Any] = {
            "page": page,
            "limit": limit,
            "fromTimestamp": from_timestamp,
            "toTimestamp": to_timestamp,
        }
        if tags:
            params["tags"] = tags
        if order_by:
            params["orderBy"] = order_by
        resp = await self._public_get("/api/public/traces", params)
        resp.raise_for_status()
        return resp.json()

    async def list_traces_by_ids(
        self,
        trace_ids: list[str],
        *,
        start: "datetime | None" = None,
        end: "datetime | None" = None,
    ) -> list[dict[str, Any]]:
        """Fetch multiple traces by ID using the list endpoint with a filter.

        Uses ``GET /api/public/traces?filter=[{column:id, operator:any of, value:[...]}]``
        which returns a lighter payload than individual trace GETs (no nested
        observations detail that can cause 500 on huge traces).

        Passing ``start``/``end`` adds fromTimestamp/toTimestamp for better
        query performance (ClickHouse partition pruning).

        Returns the ``data`` array of trace objects.
        """
        import json as _json

        id_filter = _json.dumps(
            [
                {
                    "type": "stringOptions",
                    "column": "id",
                    "operator": "any of",
                    "value": trace_ids,
                }
            ]
        )
        params: dict[str, Any] = {
            "limit": len(trace_ids),
            "filter": id_filter,
        }
        if start is not None:
            params["fromTimestamp"] = start.strftime("%Y-%m-%dT%H:%M:%SZ")
        if end is not None:
            params["toTimestamp"] = end.strftime("%Y-%m-%dT%H:%M:%SZ")
        resp = await self._public_get("/api/public/traces", params)
        if resp.status_code not in _NO_RETRY_CODES:
            import asyncio as _asyncio

            logger.warning("list_traces_by_ids got %d, retrying once after 2s", resp.status_code)
            await _asyncio.sleep(2)
            resp = await self._public_get("/api/public/traces", params)
        resp.raise_for_status()
        data = resp.json()
        return data.get("data") or []

    async def delete_traces(self, trace_ids: list[str]) -> dict[str, Any]:
        """Call ``DELETE /api/public/traces`` to enqueue batch deletion.

        Langfuse deletion is asynchronous: the API returns immediately once
        the job is enqueued (typical response ``{"message": "Traces deleted
        successfully"}``); actual removal from ClickHouse / blob storage runs
        in the background and may take minutes to hours under rate-limiting.

        Empty input is a no-op (returns an empty dict without an HTTP call).
        Caller is responsible for batching and pacing.
        """
        if not trace_ids:
            return {}
        resp = await self._public_delete(
            "/api/public/traces",
            {"traceIds": list(trace_ids)},
        )
        resp.raise_for_status()
        try:
            return resp.json()
        except ValueError:
            return {}

    async def get_session(self, session_id: str) -> dict[str, Any]:
        """Call ``GET /api/public/sessions/{sessionId}``.

        Returns ``{"id": ..., "createdAt": ..., "traces": [...]}``.
        """
        resp = await self._public_get(f"/api/public/sessions/{session_id}", {})
        resp.raise_for_status()
        return resp.json()

    async def get_trace(self, trace_id: str, *, fields: str | None = None) -> dict[str, Any]:
        """Call ``GET /api/public/traces/{traceId}``.

        Returns the trace object. Use ``fields`` to limit response payload:
        available groups are ``core``, ``io``, ``scores``, ``observations``, ``metrics``.
        Example: ``fields="core,metrics"`` skips input/output/observations.
        When ``fields`` is None all data is returned (may 500 on huge traces).
        """
        params: dict[str, Any] = {}
        if fields:
            params["fields"] = fields
        resp = await self._public_get(f"/api/public/traces/{trace_id}", params)
        if resp.status_code not in _NO_RETRY_CODES:
            import asyncio as _asyncio

            logger.warning(
                "get_trace %s got %d, retrying once after 2s", trace_id, resp.status_code
            )
            await _asyncio.sleep(2)
            resp = await self._public_get(f"/api/public/traces/{trace_id}", params)
        resp.raise_for_status()
        return resp.json()

    async def list_observations(
        self,
        *,
        from_start_time: str,
        to_start_time: str,
        page: int = 1,
        limit: int = 100,
        observation_type: Optional[str] = None,
        level: Optional[str] = None,
    ) -> dict[str, Any]:
        """Call ``GET /api/public/observations`` over a time window."""
        params: dict[str, Any] = {
            "page": page,
            "limit": limit,
            "fromStartTime": from_start_time,
            "toStartTime": to_start_time,
        }
        if observation_type:
            params["type"] = observation_type
        if level:
            params["level"] = level
        resp = await self._public_get("/api/public/observations", params)
        resp.raise_for_status()
        return resp.json()

    # ------------------------------------------------------------------
    # tRPC (Session Cookie) — used by Analyst Agent tools
    # ------------------------------------------------------------------

    @with_retry(max_retries=2)
    async def _trpc_get(self, procedure: str, input_payload: dict[str, Any]) -> httpx.Response:
        """Call a tRPC ``query`` procedure with its JSON-encoded input payload.

        Langfuse wraps inputs as ``{"0": {"json": {...}}}`` for batched calls;
        we use the single-procedure form: ``?input={"json": {...}}``.
        """
        encoded = quote(json.dumps({"json": input_payload}, ensure_ascii=False), safe="")
        url = f"{self.host}/api/trpc/{procedure}?input={encoded}"
        resp = await self._client.get(
            url,
            cookies=self._trpc_cookies(),
            headers={"Accept": "application/json"},
        )
        return resp

    @staticmethod
    def _unwrap_trpc(resp: httpx.Response, procedure: str) -> Any:
        """Extract ``result.data.json`` from a tRPC response.

        Raises LangfuseTRPCUnauthorized on 401/403, generic error otherwise.
        """
        if resp.status_code in (401, 403):
            raise LangfuseTRPCUnauthorized(
                f"tRPC {procedure} unauthorized (status={resp.status_code}); "
                "session token may have expired — refresh langfuse_admin_session_token"
            )
        resp.raise_for_status()
        try:
            payload = resp.json()
        except ValueError as e:
            raise LangfuseClientError(f"tRPC {procedure} returned non-JSON: {e}") from e
        # Error envelope
        if isinstance(payload, dict) and payload.get("error"):
            err = payload["error"].get("json", payload["error"])
            raise LangfuseClientError(f"tRPC {procedure} error: {err}")
        # Success envelope: {"result": {"data": {"json": {...}}}}
        result = payload.get("result") if isinstance(payload, dict) else None
        if not isinstance(result, dict):
            raise LangfuseClientError(f"tRPC {procedure} unexpected shape: {payload}")
        data = result.get("data")
        if isinstance(data, dict) and "json" in data:
            return data["json"]
        return data

    async def trpc_get_trace_with_observations(
        self,
        trace_id: str,
        *,
        text_max: int = _DEFAULT_TEXT_TRIM,
        metadata_max: int = _DEFAULT_METADATA_TRIM,
    ) -> dict[str, Any]:
        """Fetch trace metadata + full observations list via tRPC.

        Observations arrive already *stripped* of heavy input/output by the
        server; we additionally trim the trace-level ``input``/``output``/
        ``metadata`` here to keep Agent context manageable.

        Returns a dict: ``{"trace": {...}, "observations": [...], "scores": [...]}``.
        """
        self._require_trpc_config()
        procedure = "traces.byIdWithObservationsAndScores"
        resp = await self._trpc_get(
            procedure,
            {"traceId": trace_id, "projectId": self.project_id},
        )
        data = self._unwrap_trpc(resp, procedure)
        if not isinstance(data, dict):
            raise LangfuseClientError(f"tRPC {procedure} returned non-dict data")

        trace = data.get("trace") if isinstance(data.get("trace"), dict) else {}
        observations = data.get("observations") or []
        scores = data.get("scores") or []

        trim_io_fields(trace, text_max=text_max, metadata_max=metadata_max)
        return {"trace": trace, "observations": observations, "scores": scores}

    async def trpc_get_observation(
        self,
        observation_id: str,
        *,
        trace_id: Optional[str] = None,
        text_max: int = _DEFAULT_TEXT_TRIM,
        metadata_max: int = _DEFAULT_METADATA_TRIM,
    ) -> dict[str, Any]:
        """Fetch a single observation (full input/output) via tRPC.

        The server returns the full payload; we trim input/output/metadata for
        LLM context safety.
        """
        self._require_trpc_config()
        procedure = "observations.byId"
        payload: dict[str, Any] = {
            "observationId": observation_id,
            "projectId": self.project_id,
        }
        if trace_id:
            payload["traceId"] = trace_id
        resp = await self._trpc_get(procedure, payload)
        data = self._unwrap_trpc(resp, procedure)
        if not isinstance(data, dict):
            raise LangfuseClientError(f"tRPC {procedure} returned non-dict data")
        trim_io_fields(data, text_max=text_max, metadata_max=metadata_max)
        return data

    async def trpc_get_session_metrics(
        self,
        session_ids: list[str],
    ) -> list[dict[str, Any]]:
        """Batch-fetch session-level metrics via tRPC ``sessions.metrics``.

        Returns a list of dicts, one per session, each containing:
        ``id``, ``countTraces``, ``totalCost``, ``sessionDuration``,
        ``total_observations``, ``userIds``, ``traceTags``, token counts, etc.
        """
        if not session_ids:
            return []
        self._require_trpc_config()
        procedure = "sessions.metrics"
        resp = await self._trpc_get(
            procedure,
            {"projectId": self.project_id, "sessionIds": session_ids},
        )
        data = self._unwrap_trpc(resp, procedure)
        if not isinstance(data, list):
            raise LangfuseClientError(f"tRPC {procedure} expected list, got {type(data).__name__}")
        return data

    async def trpc_list_sessions(
        self,
        *,
        filter_state: list[dict[str, Any]],
        order_by: dict[str, str] | None = None,
        page: int = 0,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """List sessions via tRPC ``sessions.all`` with filter + pagination.

        Returns list of ``{"id", "userIds", "countTraces", "traceTags", "createdAt", ...}``.
        """
        self._require_trpc_config()
        procedure = "sessions.all"
        payload: dict[str, Any] = {
            "projectId": self.project_id,
            "filter": filter_state,
            "orderBy": order_by,
            "page": page,
            "limit": limit,
        }
        resp = await self._trpc_get(procedure, payload)
        data = self._unwrap_trpc(resp, procedure)
        if isinstance(data, dict):
            return data.get("sessions") or []
        return []

    async def trpc_count_sessions(
        self,
        *,
        filter_state: list[dict[str, Any]],
    ) -> int:
        """Count sessions via tRPC ``sessions.countAll`` with filter.

        Returns total count as int.
        """
        self._require_trpc_config()
        procedure = "sessions.countAll"
        payload: dict[str, Any] = {
            "projectId": self.project_id,
            "filter": filter_state,
            "orderBy": None,
            "page": 0,
            "limit": 1,
        }
        resp = await self._trpc_get(procedure, payload)
        data = self._unwrap_trpc(resp, procedure)
        if isinstance(data, dict):
            return int(data.get("totalCount") or 0)
        return 0


# ----------------------------------------------------------------------
# Singleton factory (recreates when session token rotates in config)
# ----------------------------------------------------------------------
_client_instance: Optional[LangfuseClient] = None
_client_config_signature: tuple = ()


def _current_config_signature() -> tuple:
    return (
        (dynamic_settings.langfuse_host or "").rstrip("/"),
        dynamic_settings.langfuse_public_key or "",
        dynamic_settings.langfuse_secret_key or "",
        (getattr(dynamic_settings, "langfuse_project_id", None) or "").strip(),
        (getattr(dynamic_settings, "langfuse_admin_session_token", None) or "").strip(),
    )


def get_langfuse_client() -> Optional[LangfuseClient]:
    """Return a shared LangfuseClient, or None if ``langfuse_host`` is not set.

    If the underlying config changes between calls (e.g. admin rotated the
    session token in the config centre), a fresh client replaces the old one.
    """
    global _client_instance, _client_config_signature

    sig = _current_config_signature()
    host = sig[0]
    if not host:
        return None

    if _client_instance is not None and sig == _client_config_signature:
        return _client_instance

    # Config changed (or first init): swap instance.
    if _client_instance is not None:
        # best-effort close of the old client; don't block caller
        try:
            import asyncio

            loop = asyncio.get_event_loop()
            if loop.is_running():
                loop.create_task(_client_instance.close())
            else:
                loop.run_until_complete(_client_instance.close())
        except Exception:
            logger.debug("failed to close previous LangfuseClient; continuing", exc_info=True)

    _client_instance = LangfuseClient(
        host=sig[0],
        public_key=sig[1],
        secret_key=sig[2],
        project_id=sig[3],
        admin_session_token=sig[4],
    )
    _client_config_signature = sig
    return _client_instance
