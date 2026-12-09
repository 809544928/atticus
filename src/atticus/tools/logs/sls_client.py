"""Aliyun SLS (Log Service) client wrapper.

Provides a lazy-initialized LogClient with helper methods for log queries.
Supports multi-region configuration via JSON config.
"""

from __future__ import annotations

import asyncio
import json
import logging
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Any, Optional

from atticus.infra.config import dynamic_settings

if TYPE_CHECKING:
    from aliyun.log import GetLogsRequest, LogClient  # noqa: F401

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Resource isolation for SLS calls
# ---------------------------------------------------------------------------
# The Aliyun SLS SDK's `client.get_logs` is a blocking call that can hang for
# several minutes in the worst case (it has two layers of internal retries plus
# `time.sleep`s, see comments below). Running it on asyncio's default thread
# pool risks starving unrelated work (chat history persistence, git clone,
# etc.) when SLS itself is unhealthy.
#
# We therefore:
#   1. Submit SLS calls to a dedicated, bounded ThreadPoolExecutor so
#      misbehaving requests cannot leak into other subsystems' thread budget.
#   2. Gate submissions with a Semaphore of the same capacity and fail fast
#      when no slot is available — better to return a clear "SLS busy" error
#      to the agent than to silently queue and time out 60s later.
#   3. Wrap the call in `asyncio.wait_for` so the awaiting coroutine is
#      released promptly even if the SDK thread keeps running in the
#      background. The leaked thread will eventually finish on its own
#      (HTTP timeout + SDK retry caps), occupying at most one SLS slot
#      until then.
#
# SDK retry context (aliyun-log-python-sdk):
#   - `LogClient._send` retries up to 10x on 5xx / connection pool errors
#     (with `time.sleep(1)` between attempts).
#   - `LogClient.get_log` retries up to `DEFAULT_QUERY_RETRY_COUNT` (5) times
#     when the SLS response is incomplete (with `time.sleep(0.5)` between).
# So we deliberately do NOT add another retry layer on top.
_SLS_THREAD_POOL_SIZE = 8
_SLS_CALL_TIMEOUT_SECONDS = 60.0
_SLS_HTTP_TIMEOUT_SECONDS = 30

_SLS_EXECUTOR = ThreadPoolExecutor(
    max_workers=_SLS_THREAD_POOL_SIZE,
    thread_name_prefix="sls-worker",
)
_SLS_SEMAPHORE: Optional[asyncio.Semaphore] = None
_SLS_SEMAPHORE_LOOP: Optional[asyncio.AbstractEventLoop] = None


def _get_sls_semaphore() -> asyncio.Semaphore:
    """Return the Semaphore bound to the current running event loop.

    `asyncio.Semaphore` is tied to the loop it was created on; if the process
    happens to use multiple loops (e.g. tests), we rebuild it lazily.
    """
    global _SLS_SEMAPHORE, _SLS_SEMAPHORE_LOOP
    loop = asyncio.get_running_loop()
    if _SLS_SEMAPHORE is None or _SLS_SEMAPHORE_LOOP is not loop:
        _SLS_SEMAPHORE = asyncio.Semaphore(_SLS_THREAD_POOL_SIZE)
        _SLS_SEMAPHORE_LOOP = loop
    return _SLS_SEMAPHORE


class SLSBusyError(RuntimeError):
    """Raised when the SLS thread pool is saturated (fast-fail)."""


class SLSCallTimeoutError(RuntimeError):
    """Raised when an SLS call exceeds `_SLS_CALL_TIMEOUT_SECONDS`."""


def _is_logstore_not_exist_error(exc: BaseException) -> bool:
    """True when Aliyun SLS reports that the logstore does not exist."""
    try:
        from aliyun.log.logexception import LogException

        if isinstance(exc, LogException):
            return exc.get_error_code() == "LogStoreNotExist"
    except ImportError:
        pass
    return "LogStoreNotExist" in str(exc)


class SLSClient:
    """Minimal Aliyun SLS client wrapper with lazy initialization.

    Supports region-based configuration via JSON:
    {
        "cn": {
            "projectName": "k8s-log-custom-fintopia-prod",
            "endpoint": "cn-beijing.log.aliyuncs.com",
            "accessId": "xxx",
            "accessKey": "xxx"
        },
        "id": { ... }
    }
    """

    def __init__(
        self,
        *,
        region: Optional[str] = None,
        logstore: Optional[str] = None,
        timeout_seconds: int = _SLS_HTTP_TIMEOUT_SECONDS,
    ):
        """Initialize SLS client configuration.

        Args:
            region: Region key (e.g., 'cn', 'id'). If None, uses sls_default_region.
            logstore: SLS logstore name (required for queries).
            timeout_seconds: Per-HTTP-request timeout passed to the SDK
                (caps a single `requests` call). The overall SDK invocation
                may still take longer due to internal retries; the outer
                async wait is bounded by `_SLS_CALL_TIMEOUT_SECONDS`.
        """
        self._region = region
        self._logstore = logstore
        self._timeout_seconds = timeout_seconds
        self._client: Any = None
        self._client_region: Optional[str] = None  # Track which region client was built for

    def _get_region_config(self, region: Optional[str] = None) -> tuple[str, dict[str, Any]]:
        """Get configuration for a specific region.

        Args:
            region: Region key. If None, uses default.

        Returns:
            Tuple of (region_key, config_dict)

        Raises:
            RuntimeError: If config is missing or invalid.
        """
        # Get the JSON config
        config_json = getattr(dynamic_settings, "sls_region_config", None)
        if not config_json:
            raise RuntimeError(
                "SLS not configured. Set 'sls_region_config' with region-based JSON config."
            )

        # Parse JSON
        try:
            if isinstance(config_json, str):
                all_regions = json.loads(config_json)
            elif isinstance(config_json, dict):
                all_regions = config_json
            else:
                raise ValueError(f"Invalid config type: {type(config_json)}")
        except json.JSONDecodeError as e:
            raise RuntimeError(f"Invalid sls_region_config JSON: {e}") from e

        # Determine region
        resolved_region = (
            region or self._region or getattr(dynamic_settings, "sls_default_region", None) or "cn"
        )

        # Get region config
        region_config = all_regions.get(resolved_region)
        if not region_config:
            available = list(all_regions.keys())
            raise RuntimeError(
                f"SLS region '{resolved_region}' not found in config. "
                f"Available regions: {available}"
            )

        return resolved_region, region_config

    def _ensure_client(self, region: Optional[str] = None) -> tuple[Any, str, str]:
        """Lazily initialize the SLS LogClient for a region.

        Returns:
            Tuple of (client, project_name, resolved_region)
        """
        resolved_region, config = self._get_region_config(region)

        # Import here to avoid import errors if SDK not installed
        try:
            from aliyun.log import GetLogsRequest, LogClient
        except ImportError as e:
            raise RuntimeError(
                "aliyun-log-python-sdk is not installed. "
                "Install it with: pip install aliyun-log-python-sdk"
            ) from e
        self._GetLogsRequest = GetLogsRequest

        # Re-create client if region changed
        if self._client is not None and self._client_region == resolved_region:
            project = config.get("projectName") or config.get("project")
            return self._client, project, resolved_region

        # Extract config values (support both camelCase and snake_case)
        endpoint = config.get("endpoint")
        access_id = config.get("accessId") or config.get("access_id")
        access_key = config.get("accessKey") or config.get("access_key")
        project = config.get("projectName") or config.get("project")
        security_token = config.get("securityToken") or config.get("security_token")

        if not endpoint:
            raise RuntimeError(f"SLS region '{resolved_region}' missing 'endpoint'")
        if not access_id:
            raise RuntimeError(f"SLS region '{resolved_region}' missing 'accessId'")
        if not access_key:
            raise RuntimeError(f"SLS region '{resolved_region}' missing 'accessKey'")
        if not project:
            raise RuntimeError(f"SLS region '{resolved_region}' missing 'projectName'")

        self._client = LogClient(
            endpoint=endpoint,
            accessKeyId=access_id,
            accessKey=access_key,
            securityToken=security_token,
        )
        self._client.timeout = self._timeout_seconds
        self._client_region = resolved_region

        return self._client, project, resolved_region

    def _get_logstore(self, logstore: Optional[str] = None) -> str:
        """Get the SLS logstore name."""
        store = logstore or self._logstore
        if not store:
            raise RuntimeError("SLS logstore not specified. Pass 'logstore' parameter.")
        return store

    async def _get_logs_with_retry(self, client: Any, request: Any) -> Any:
        """Submit `client.get_logs` to the isolated SLS thread pool.

        Behavior:
          - Fail fast with `SLSBusyError` when the pool is fully occupied,
            so the agent gets an actionable error instead of silently waiting.
          - Bound the wait with `asyncio.wait_for` (`_SLS_CALL_TIMEOUT_SECONDS`)
            to keep the calling coroutine responsive. The underlying SDK call
            may continue running in the background thread; it will end on its
            own once the SDK exhausts its internal retries / HTTP timeouts.
          - Do NOT add an extra retry layer here — the SDK already retries
            (up to 10x in `_send`, up to 5x in `get_log`).
        """
        semaphore = _get_sls_semaphore()
        if semaphore.locked():
            raise SLSBusyError(
                f"SLS request rejected: all {_SLS_THREAD_POOL_SIZE} worker "
                "slots are busy. The backend may be slow or unavailable; "
                "please retry shortly or narrow the time range."
            )

        async with semaphore:
            loop = asyncio.get_running_loop()
            future = loop.run_in_executor(_SLS_EXECUTOR, client.get_logs, request)
            try:
                return await asyncio.wait_for(future, timeout=_SLS_CALL_TIMEOUT_SECONDS)
            except asyncio.TimeoutError as exc:
                # Best-effort cancel: only succeeds if the task is still
                # queued in the executor. If a worker has already picked
                # it up, the thread keeps the slot until the SDK finishes
                # naturally (bounded by HTTP timeout × SDK retry counts).
                future.cancel()
                raise SLSCallTimeoutError(
                    f"SLS request exceeded {_SLS_CALL_TIMEOUT_SECONDS:.0f}s "
                    "and was abandoned. The backend may be slow or "
                    "unavailable; please retry shortly or narrow the time range."
                ) from exc

    async def query_logs(
        self,
        query: str,
        from_time_ms: int,
        to_time_ms: int,
        *,
        limit: int = 100,
        offset: int = 0,
        reverse: bool = False,
        region: Optional[str] = None,
        logstore: Optional[str] = None,
    ) -> dict[str, Any]:
        """Query logs using SLS search syntax.

        Args:
            query: SLS query string (e.g., "level:ERROR AND message:timeout")
            from_time_ms: Start time in milliseconds since epoch
            to_time_ms: End time in milliseconds since epoch
            limit: Maximum number of logs to return
            offset: Offset for pagination
            reverse: If True, return newest logs first
            region: Override region (e.g., 'cn', 'id')
            logstore: Override logstore name

        Returns:
            Dict with 'ok', 'logs', 'count', 'progress', 'error' fields
        """
        resolved_region: Optional[str] = None
        project: Optional[str] = None
        store: Optional[str] = None
        try:
            client, project, resolved_region = self._ensure_client(region)
            store = self._get_logstore(logstore)

            from_time_s = int(from_time_ms / 1000)
            to_time_s = int(to_time_ms / 1000)

            request = self._GetLogsRequest(
                project=project,
                logstore=store,
                fromTime=from_time_s,
                toTime=to_time_s,
                query=query,
                line=limit,
                offset=offset,
                reverse=reverse,
            )
            response = await self._get_logs_with_retry(client, request)

            logs = []
            for log in response.get_logs():
                log_dict = dict(log.get_contents())
                log_dict["__time__"] = log.get_time()
                logs.append(log_dict)

            return {
                "ok": True,
                "logs": logs,
                "count": response.get_count(),
                "progress": response.is_completed(),
                "region": resolved_region,
            }
        except Exception as e:
            if _is_logstore_not_exist_error(e):
                logger.warning(
                    "SLS query_logs: logstore not found (region=%s, project=%s, logstore=%s): %s",
                    resolved_region,
                    project,
                    store,
                    e,
                )
            elif isinstance(e, (SLSBusyError, SLSCallTimeoutError)):
                logger.warning(
                    "SLS query_logs degraded (region=%s, project=%s, logstore=%s): %s",
                    resolved_region,
                    project,
                    store,
                    e,
                )
            else:
                logger.exception(
                    "SLS query_logs failed: region=%s, project=%s, logstore=%s",
                    resolved_region,
                    project,
                    store,
                )
            return {
                "ok": False,
                "error": str(e),
                "logs": [],
                "count": 0,
                "debug": {"region": resolved_region, "project": project, "logstore": store},
            }

    async def execute_sql(
        self,
        query: str,
        from_time_ms: int,
        to_time_ms: int,
        *,
        region: Optional[str] = None,
        logstore: Optional[str] = None,
        power_sql: bool = False,
    ) -> dict[str, Any]:
        """Execute SQL analytics query on SLS.

        Args:
            query: SQL query with optional search prefix
                   (e.g., "level:ERROR | SELECT count(*) as cnt GROUP BY error_code")
            from_time_ms: Start time in milliseconds since epoch
            to_time_ms: End time in milliseconds since epoch
            region: Override region (e.g., 'cn', 'id')
            logstore: Override logstore name
            power_sql: Use PowerSQL mode for complex queries

        Returns:
            Dict with 'ok', 'rows', 'keys', 'count', 'error' fields
        """
        resolved_region: Optional[str] = None
        project: Optional[str] = None
        store: Optional[str] = None
        try:
            client, project, resolved_region = self._ensure_client(region)
            store = self._get_logstore(logstore)

            from_time_s = int(from_time_ms / 1000)
            to_time_s = int(to_time_ms / 1000)

            request = self._GetLogsRequest(
                project=project,
                logstore=store,
                fromTime=from_time_s,
                toTime=to_time_s,
                query=query,
                power_sql=power_sql,
            )
            response = await self._get_logs_with_retry(client, request)

            rows = []
            keys = set()
            for log in response.get_logs():
                row = dict(log.get_contents())
                keys.update(row.keys())
                rows.append(row)

            return {
                "ok": True,
                "rows": rows,
                "keys": list(keys),
                "count": len(rows),
                "region": resolved_region,
            }
        except Exception as e:
            logger.warning(
                "SLS execute_sql failed: region=%s, project=%s, logstore=%s",
                resolved_region,
                project,
                store,
            )
            return {
                "ok": False,
                "error": str(e),
                "rows": [],
                "keys": [],
                "count": 0,
                "debug": {"region": resolved_region, "project": project, "logstore": store},
            }

    def check_configured(self, region: Optional[str] = None) -> tuple[bool, str]:
        """Check if SLS is properly configured for a region.

        Args:
            region: Region to check. If None, checks default region.

        Returns:
            Tuple of (is_configured, error_message)
        """
        try:
            self._get_region_config(region)
            return True, ""
        except RuntimeError as e:
            return False, str(e)

    def list_regions(self) -> list[str]:
        """List available SLS regions.

        Returns:
            List of region keys (e.g., ['cn', 'id'])
        """
        config_json = getattr(dynamic_settings, "sls_region_config", None)
        if not config_json:
            return []

        try:
            if isinstance(config_json, str):
                all_regions = json.loads(config_json)
            elif isinstance(config_json, dict):
                all_regions = config_json
            else:
                return []
            return list(all_regions.keys())
        except Exception:
            return []
