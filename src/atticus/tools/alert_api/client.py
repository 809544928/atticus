"""Alert API client for yqg_alert (Rhino) backend.

Provides async methods for ticket and alert management:
- list_groups: Get alert groups
- list_employees: Get employee list for notifications
- query_tickets: Query tickets with filters
- get_ticket_detail: Get single ticket details
- get_alert_config: Get alert rule configuration
- query_reason_tags: Get reason tags for ticket processing
- process_ticket: Update ticket with report/tags/status
- resolve_tickets: Mark tickets as resolved
- hands_off_ticket: Transfer ticket ownership
- upload_oncall_file: Upload file for ticket (screenshot paste)

Optimizations:
- Connection pooling: shared httpx.AsyncClient per instance
- Retry with exponential backoff for transient failures
- TTL-based caching for groups and employees (rarely change)
"""

from __future__ import annotations

import logging
import time
from typing import Any, Optional

import httpx

from atticus.infra.config import dynamic_settings
from atticus.tools.retry import TRANSIENT_EXCEPTIONS, with_retry

logger = logging.getLogger(__name__)

# -----------------------------------------------------------------------------
# TTL-based caching
# -----------------------------------------------------------------------------
_groups_cache: dict[str, tuple[float, list]] = {}
_employees_cache: dict[str, tuple[float, list]] = {}
# 值班组成员（权限判定用）。单组 key=str(group_id)；批量 key="all"。
# Value: 单组为 set[str]（成员邮箱小写）；批量为 dict[str, set[str]]。
_group_members_cache: dict[str, tuple[float, Any]] = {}
# Per-id group-name cache used by ``get_group_name_by_id`` (anonymous endpoint).
# Key: ``str(group_id)``; Value: ``(expires_monotonic, name)``.
_group_name_by_id_cache: dict[str, tuple[float, str]] = {}
_CACHE_TTL = 300  # 5 minutes


def _cache_get(cache: dict[str, tuple[float, Any]], key: str) -> Optional[Any]:
    """Get value from cache if not expired."""
    if key in cache:
        expires, value = cache[key]
        if time.monotonic() < expires:
            return value
        del cache[key]
    return None


def _cache_set(cache: dict[str, tuple[float, Any]], key: str, value: Any) -> None:
    """Set value in cache with TTL."""
    cache[key] = (time.monotonic() + _CACHE_TTL, value)


# -----------------------------------------------------------------------------
# Endpoints
# -----------------------------------------------------------------------------
ALERT_GROUP_QUERY_PATH = "/alert-admin/alertGroup/queryNameList"
# 带成员关系的组接口（需 cookie / 用户态，@PreAuthorize ALERT.QUERY）。
# 单组：/alert-admin/alertGroup/{id}；全量：/alert-admin/alertGroup。
# 仅取 userIds + leaderUserId 做权限判定，绝不读上游 groupTag。
ALERT_GROUP_BY_ID_PATH = "/alert-admin/alertGroup"
ALERT_GROUP_RELATION_LIST_PATH = "/alert-admin/alertGroup"
# Anonymous (no-cookie) endpoint: query a single group by id. Lives at the
# domain root, NOT under ``/alert-admin``. Used by server-side jobs that have
# no user cookie (e.g. Langfuse group tag injection).
ALERT_GROUP_LIST_PATH_ANON = "/v2/alertGroup/list"
ALERT_QUERY_PATH = "/alert-admin/v2/alert/query"
ALERT_CONFIG_PATH = "/alert-admin/alertConfig"
EMPLOYEE_INFO_LIST_PATH = "/alert-admin/employeeInfo/list"
TICKET_PROCESS_PATH = "/alert-admin/v2/ticket/process"
TICKET_RESOLVE_PATH = "/alert-admin/v2/ticket/resolve"
TICKET_HANDSOFF_PATH = "/alert-admin/v2/ticket/handsOff"
TICKET_DETAIL_PATH = "/alert-admin/v2/ticket/queryDetail"
REASON_TAGS_PATH = "/alert-admin/v2/template/queryReasonTags"
FILE_UPLOAD_PATH = "/alert-admin/file/uploadOnCallFile"


# -----------------------------------------------------------------------------
# Exceptions
# -----------------------------------------------------------------------------
class AlertApiError(Exception):
    """Base exception for Alert API errors."""

    def __init__(self, message: str, code: Optional[int] = None):
        super().__init__(message)
        self.code = code


# -----------------------------------------------------------------------------
# Client
# -----------------------------------------------------------------------------
class AlertApiClient:
    """Async Alert API client with connection pooling and retry."""

    def __init__(
        self,
        base_url: str,
        timeout: float = 15.0,
    ):
        """Initialize client.

        Args:
            base_url: Base URL for Alert API (all endpoints)
            timeout: Request timeout in seconds
        """
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._client = httpx.AsyncClient(
            timeout=self.timeout,
            limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
        )

    async def close(self) -> None:
        """Close the underlying HTTP client."""
        await self._client.aclose()

    def _headers(self, cookie: Optional[str] = None) -> dict[str, str]:
        """Build request headers with optional cookie."""
        headers = {"Content-Type": "application/json"}
        if cookie:
            headers["Cookie"] = cookie
        return headers

    @with_retry(max_retries=2)
    async def _get(
        self, url: str, headers: dict[str, str], params: Optional[dict] = None
    ) -> httpx.Response:
        """GET request with automatic retry on transient failures."""
        return await self._client.get(url, headers=headers, params=params)

    @with_retry(max_retries=2)
    async def _post(
        self, url: str, headers: dict[str, str], json: dict[str, Any]
    ) -> httpx.Response:
        """POST request with automatic retry on transient failures."""
        return await self._client.post(url, headers=headers, json=json)

    @with_retry(max_retries=2)
    async def _post_multipart(
        self, url: str, headers: dict[str, str], files: dict[str, Any]
    ) -> httpx.Response:
        """POST multipart/form-data request with automatic retry."""
        # Remove Content-Type header - httpx sets it automatically for multipart
        headers = {k: v for k, v in headers.items() if k.lower() != "content-type"}
        return await self._client.post(url, headers=headers, files=files)

    def _check_response(self, data: dict[str, Any], operation: str) -> None:
        """Check API response for errors."""
        status = data.get("status") or {}
        code = status.get("code", -1)
        if code != 0:
            detail = status.get("detail", "Unknown error")
            raise AlertApiError(f"{operation}: {detail}", code=code)

    # -------------------------------------------------------------------------
    # Read Operations
    # -------------------------------------------------------------------------

    async def list_groups(self, cookie: Optional[str] = None) -> list[dict[str, str]]:
        """Get alert group list.

        Returns:
            List of {"id": str, "name": str} dicts
        """
        cache_key = "groups"
        cached = _cache_get(_groups_cache, cache_key)
        if cached is not None:
            return cached

        url = f"{self.base_url}{ALERT_GROUP_QUERY_PATH}"
        try:
            resp = await self._get(url, self._headers(cookie))
            resp.raise_for_status()
            data = resp.json()
        except TRANSIENT_EXCEPTIONS as e:
            raise AlertApiError(f"list_groups: connection failed - {e}") from e
        except httpx.HTTPStatusError as e:
            raise AlertApiError(f"list_groups: HTTP {e.response.status_code}") from e

        body_data = data.get("body") or {}
        group_name_map = body_data.get("groupNameMap")
        if not isinstance(group_name_map, dict):
            return []

        items = [
            {"id": str(k), "name": str(v)}
            for k, v in sorted(group_name_map.items(), key=lambda x: str(x[0]))
        ]
        _cache_set(_groups_cache, cache_key, items)
        return items

    @staticmethod
    def _extract_members(vo: dict[str, Any]) -> set[str]:
        """从单个组 VO 取成员邮箱集合（``userIds ∪ {leaderUserId}``），小写归一。"""
        members: set[str] = set()
        for uid in vo.get("userIds") or []:
            s = str(uid or "").strip().lower()
            if s:
                members.add(s)
        leader = str(vo.get("leaderUserId") or "").strip().lower()
        if leader:
            members.add(leader)
        return members

    async def get_group_members(
        self, group_id: str, cookie: Optional[str] = None
    ) -> set[str]:
        """取单个值班组成员邮箱集合（``userIds ∪ {leaderUserId}``，小写）。

        调 ``GET /alert-admin/alertGroup/{id}``（需 cookie）。仅用于权限判定，
        **不读上游 groupTag**。结果 TTL 缓存 5min；失败返回空集合（调用方按只读处理）。
        """
        gid = str(group_id or "").strip()
        if not gid:
            return set()
        cached = _cache_get(_group_members_cache, gid)
        if cached is not None:
            return set(cached)

        url = f"{self.base_url}{ALERT_GROUP_BY_ID_PATH}/{gid}"
        try:
            resp = await self._get(url, self._headers(cookie))
            resp.raise_for_status()
            data = resp.json()
        except TRANSIENT_EXCEPTIONS as e:
            raise AlertApiError(f"get_group_members: connection failed - {e}") from e
        except httpx.HTTPStatusError as e:
            raise AlertApiError(
                f"get_group_members: HTTP {e.response.status_code}"
            ) from e

        vo = data.get("body") or {}
        if not isinstance(vo, dict):
            return set()
        members = self._extract_members(vo)
        _cache_set(_group_members_cache, gid, members)
        return members

    async def list_group_members(
        self, cookie: Optional[str] = None
    ) -> dict[str, set[str]]:
        """批量取所有值班组成员映射 ``{group_id: members}``（小写邮箱）。

        调 ``GET /alert-admin/alertGroup``（需 cookie），供前端一次性算各组可编辑态。
        仅用于权限判定，**不读上游 groupTag**。TTL 缓存 5min；失败返回空 dict。
        """
        cache_key = "all"
        cached = _cache_get(_group_members_cache, cache_key)
        if cached is not None:
            return {gid: set(m) for gid, m in cached.items()}

        url = f"{self.base_url}{ALERT_GROUP_RELATION_LIST_PATH}"
        try:
            resp = await self._get(url, self._headers(cookie))
            resp.raise_for_status()
            data = resp.json()
        except TRANSIENT_EXCEPTIONS as e:
            raise AlertApiError(f"list_group_members: connection failed - {e}") from e
        except httpx.HTTPStatusError as e:
            raise AlertApiError(
                f"list_group_members: HTTP {e.response.status_code}"
            ) from e

        items = data.get("body")
        result: dict[str, set[str]] = {}
        if isinstance(items, list):
            for vo in items:
                if not isinstance(vo, dict):
                    continue
                gid = str(vo.get("id") or "").strip()
                if not gid:
                    continue
                result[gid] = self._extract_members(vo)
        _cache_set(_group_members_cache, cache_key, result)
        return result

    async def get_group_name_by_id(self, group_id: str) -> Optional[str]:
        """Resolve an alert group name by id via the anonymous ``/v2/alertGroup/list`` endpoint.

        Unlike :meth:`list_groups`, this endpoint does NOT require a cookie,
        which makes it suitable for server-side use (e.g. Langfuse group tag
        injection from background jobs without a user session).

        Returns the group name on success, or ``None`` when the id is empty,
        not found, or the upstream call fails. Per-id results are cached for
        ``_CACHE_TTL`` seconds.
        """
        gid = str(group_id or "").strip()
        if not gid or gid == "0":
            return None

        cached = _cache_get(_group_name_by_id_cache, gid)
        if cached is not None:
            return cached or None  # empty string sentinel => cached miss

        url = f"{self.base_url}{ALERT_GROUP_LIST_PATH_ANON}"
        try:
            resp = await self._get(url, self._headers(), params={"id": gid})
            resp.raise_for_status()
            data = resp.json()
        except TRANSIENT_EXCEPTIONS as e:
            raise AlertApiError(f"get_group_name_by_id: connection failed - {e}") from e
        except httpx.HTTPStatusError as e:
            raise AlertApiError(f"get_group_name_by_id: HTTP {e.response.status_code}") from e

        body_data = data.get("body") or {}
        items = body_data.get("alertGroupVOList")
        if not isinstance(items, list) or not items:
            # Cache the miss to avoid hammering upstream for ids that simply
            # do not exist. Empty string is the miss sentinel.
            _cache_set(_group_name_by_id_cache, gid, "")
            return None
        name = str((items[0] or {}).get("name") or "").strip()
        if not name:
            _cache_set(_group_name_by_id_cache, gid, "")
            return None
        _cache_set(_group_name_by_id_cache, gid, name)
        return name

    async def list_employees(self, cookie: Optional[str] = None) -> list[dict[str, str]]:
        """Get employee list for notifications.

        Returns:
            List of {"id": str, "name": str, "mail": str} dicts
        """
        cache_key = "employees"
        cached = _cache_get(_employees_cache, cache_key)
        if cached is not None:
            return cached

        url = f"{self.base_url}{EMPLOYEE_INFO_LIST_PATH}"
        try:
            resp = await self._get(url, self._headers(cookie))
            resp.raise_for_status()
            data = resp.json()
        except TRANSIENT_EXCEPTIONS as e:
            raise AlertApiError(f"list_employees: connection failed - {e}") from e
        except httpx.HTTPStatusError as e:
            raise AlertApiError(f"list_employees: HTTP {e.response.status_code}") from e

        body_data = data.get("body") or data
        if isinstance(body_data, list):
            raw_list = body_data
        elif isinstance(body_data, dict):
            raw_list = body_data.get("data")
        else:
            raw_list = None

        if not isinstance(raw_list, list):
            return []

        items: list[dict[str, str]] = []
        for row in raw_list:
            if not isinstance(row, dict):
                continue
            eid = (
                row.get("employeeNumber")
                or row.get("id")
                or row.get("employeeId")
                or row.get("userId")
                or ""
            )
            display_name = (
                row.get("name") or row.get("userName") or row.get("realName") or ""
            ).strip()
            department = (
                row.get("departmentName")
                or row.get("department")
                or row.get("deptName")
                or row.get("orgName")
                or ""
            ).strip()
            mail = (row.get("mail") or "").strip() if row.get("mail") else ""
            if not display_name:
                display_name = eid or "—"
            option_id = str(eid) if eid else display_name
            if option_id:
                items.append(
                    {
                        "id": option_id,
                        "name": display_name,
                        "department": department,
                        "mail": mail,
                    }
                )

        _cache_set(_employees_cache, cache_key, items)
        return items

    async def query_tickets(
        self,
        cookie: Optional[str] = None,
        group_id: str = "",
        start_time_ms: Optional[int] = None,
        end_time_ms: Optional[int] = None,
        page_no: int = 1,
        page_size: int = 10,
        ticket_ids: Optional[list[str]] = None,
        exclude_ticket_ids: Optional[list[str]] = None,
    ) -> tuple[list[dict[str, Any]], int, Optional[str]]:
        """Query tickets with filters.

        Returns:
            Tuple of (items, total, group_id_from_response)
        """
        url = f"{self.base_url}{ALERT_QUERY_PATH}"

        body: dict[str, Any] = {
            "viewType": "group",
            "userIds": [],
            "pageNo": page_no,
            "pageSize": page_size,
        }
        if group_id:
            body["groupIds"] = [group_id.strip()]
        if start_time_ms is not None:
            body["startTime"] = start_time_ms
        if end_time_ms is not None:
            body["endTime"] = end_time_ms
        if ticket_ids is not None:
            body["ticketIds"] = ticket_ids
        if exclude_ticket_ids:
            body["excludeTicketIds"] = exclude_ticket_ids

        try:
            resp = await self._post(url, self._headers(cookie), body)
            resp.raise_for_status()
            data = resp.json()
        except TRANSIENT_EXCEPTIONS as e:
            raise AlertApiError(f"query_tickets: connection failed - {e}") from e
        except httpx.HTTPStatusError as e:
            raise AlertApiError(f"query_tickets: HTTP {e.response.status_code}") from e

        body_data = data.get("body") or {}
        raw_list = body_data.get("queryAlertVOList")
        total = body_data.get("total", 0)
        if not isinstance(raw_list, list):
            return [], total, None

        items: list[dict[str, Any]] = []
        group_id_from_response: Optional[str] = None

        for row in raw_list:
            if not isinstance(row, dict):
                continue
            ticket_id = row.get("ticketId")
            if ticket_id is None:
                continue

            row_group_id = row.get("groupId")
            if row_group_id and not group_id_from_response:
                group_id_from_response = str(row_group_id)

            items.append(row)

        return items, total, group_id_from_response

    async def get_alert_config(
        self,
        config_id: str,
        cookie: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        """Get alert rule configuration.

        Returns:
            Config dict or None if not found
        """
        url = f"{self.base_url}{ALERT_CONFIG_PATH}"
        params = {"id": config_id.strip()}

        try:
            resp = await self._get(url, self._headers(cookie), params=params)
            resp.raise_for_status()
            data = resp.json()
        except TRANSIENT_EXCEPTIONS as e:
            raise AlertApiError(f"get_alert_config: connection failed - {e}") from e
        except httpx.HTTPStatusError as e:
            raise AlertApiError(f"get_alert_config: HTTP {e.response.status_code}") from e

        body_data = data.get("body")
        if not isinstance(body_data, dict):
            return None
        return body_data

    async def get_ticket_detail(
        self,
        ticket_id: int,
        cookie: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        """Get ticket detail by ID.

        Args:
            ticket_id: The ticket ID to query

        Returns:
            Full ticket detail dict or None if not found.
            Contains: ticketId, startTime, endTime, activeTimes, groupKey,
            configName, ticketProcessStatus, ticketStatus, tags, showTags,
            reason, processing, desc, reach, handler, responsibleUser,
            futurePlans, alertEventList, fileUrlMap, tapdGroupId,
            linkStoryList, linkBug, groupId, relationTicketId,
            atticusAgentName, atticusReportVersion, atticusTraceId
        """
        url = f"{self.base_url}{TICKET_DETAIL_PATH}"
        params = {"ticketId": ticket_id}

        try:
            resp = await self._get(url, self._headers(cookie), params=params)
            resp.raise_for_status()
            data = resp.json()
        except TRANSIENT_EXCEPTIONS as e:
            raise AlertApiError(f"get_ticket_detail: connection failed - {e}") from e
        except httpx.HTTPStatusError as e:
            raise AlertApiError(f"get_ticket_detail: HTTP {e.response.status_code}") from e

        self._check_response(data, "get_ticket_detail")
        body_data = data.get("body")
        if not isinstance(body_data, dict):
            return None
        return body_data

    async def query_reason_tags(
        self,
        group_ids: Optional[list[int]] = None,
        cookie: Optional[str] = None,
    ) -> list[str]:
        """Get reason tags for ticket processing.

        Args:
            group_ids: Optional list of group IDs to filter tags.
                       If None, returns tags for all groups.

        Returns:
            List of reason tag strings
        """
        url = f"{self.base_url}{REASON_TAGS_PATH}"
        params: dict[str, Any] = {}
        if group_ids:
            params["groupIds"] = ",".join(str(gid) for gid in group_ids)

        try:
            resp = await self._get(url, self._headers(cookie), params=params)
            resp.raise_for_status()
            data = resp.json()
        except TRANSIENT_EXCEPTIONS as e:
            raise AlertApiError(f"query_reason_tags: connection failed - {e}") from e
        except httpx.HTTPStatusError as e:
            raise AlertApiError(f"query_reason_tags: HTTP {e.response.status_code}") from e

        self._check_response(data, "query_reason_tags")
        body_data = data.get("body")
        if not isinstance(body_data, (list, set)):
            return []
        return list(body_data)

    async def upload_oncall_file(
        self,
        file_bytes: bytes,
        filename: str,
        cookie: Optional[str] = None,
    ) -> tuple[str, str]:
        """Upload file for oncall ticket (e.g., screenshot paste).

        Args:
            file_bytes: File content as bytes
            filename: Original filename (extension determines MIME type)

        Returns:
            Tuple of (storage_key, download_url)

        Raises:
            AlertApiError: If upload fails
        """
        import mimetypes

        url = f"{self.base_url}{FILE_UPLOAD_PATH}"
        content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        files = {"file": (filename, file_bytes, content_type)}

        try:
            resp = await self._post_multipart(url, self._headers(cookie), files=files)
            resp.raise_for_status()
            data = resp.json()
        except TRANSIENT_EXCEPTIONS as e:
            raise AlertApiError(f"upload_oncall_file: connection failed - {e}") from e
        except httpx.HTTPStatusError as e:
            raise AlertApiError(f"upload_oncall_file: HTTP {e.response.status_code}") from e

        self._check_response(data, "upload_oncall_file")
        body_data = data.get("body") or {}
        key = body_data.get("key", "")
        download_url = body_data.get("url", "")
        if not key or not download_url:
            raise AlertApiError("upload_oncall_file: missing key or url in response")
        return key, download_url

    # -------------------------------------------------------------------------
    # Write Operations
    # -------------------------------------------------------------------------

    async def process_ticket(
        self,
        ticket_id: int,
        cookie: Optional[str] = None,
        ticket_status: Optional[str] = None,
        tags: Optional[list[str]] = None,
        reason: str = "",
        processing: str = "",
        desc: str = "",
        reach: str = "",
        handler: Optional[list[str]] = None,
        future_plans: str = "",
        responsible_user: Optional[list[str]] = None,
        enable_notify: bool = False,
        relation_ticket_id: Optional[int] = None,
        create_bug: bool = False,
        tapd_bug_title: str = "",
        overwrite_bug: bool = False,
        bug_tapd: Optional[dict[str, Any]] = None,
        story_tapds: Optional[list[dict[str, Any]]] = None,
        atticus_agent_name: Optional[str] = None,
        atticus_report_version: Optional[int] = None,
        atticus_trace_id: Optional[str] = None,
    ) -> tuple[bool, str]:
        """Process/update a ticket.

        Args:
            ticket_id: The ticket ID to process
            ticket_status: New status (e.g., RESOLVED)
            tags: List of tags
            reason: Reason description
            processing: Processing details
            desc: Description
            reach: Reach/impact
            handler: List of handler IDs
            future_plans: Future plans
            responsible_user: List of responsible user IDs
            enable_notify: Whether to send notifications
            relation_ticket_id: Related ticket ID
            create_bug: Whether to create TAPD bug
            tapd_bug_title: Bug title for TAPD
            overwrite_bug: Whether to overwrite existing bug
            bug_tapd: TAPD bug info {id, workspaceId, url}
            story_tapds: List of TAPD story info
            atticus_agent_name: Atticus agent name for tracking
            atticus_report_version: Atticus report version
            atticus_trace_id: Atticus trace ID

        Returns:
            Tuple of (success, message)
        """
        url = f"{self.base_url}{TICKET_PROCESS_PATH}"

        body: dict[str, Any] = {
            "ticketIds": [ticket_id],
            "tags": tags or [],
            "reason": reason,
            "processing": processing,
            "desc": desc,
            "reach": reach,
            "handler": handler or [],
            "futurePlans": future_plans,
            "responsibleUser": responsible_user or [],
            "enableNotify": enable_notify,
        }
        if ticket_status:
            body["ticketStatus"] = ticket_status
        if relation_ticket_id is not None:
            body["relationTicketId"] = relation_ticket_id
        if create_bug:
            body["createBug"] = create_bug
        if tapd_bug_title:
            body["tapdBugTitle"] = tapd_bug_title
        if overwrite_bug:
            body["overwriteBug"] = overwrite_bug
        if bug_tapd:
            body["bugTapd"] = bug_tapd
        if story_tapds:
            body["storyTapds"] = story_tapds
        if atticus_agent_name:
            body["atticusAgentName"] = atticus_agent_name
        if atticus_report_version is not None:
            body["atticusReportVersion"] = atticus_report_version
        if atticus_trace_id:
            body["atticusTraceId"] = atticus_trace_id

        try:
            resp = await self._post(url, self._headers(cookie), body)
            resp.raise_for_status()
            data = resp.json()
        except TRANSIENT_EXCEPTIONS as e:
            raise AlertApiError(f"process_ticket: connection failed - {e}") from e
        except httpx.HTTPStatusError as e:
            raise AlertApiError(f"process_ticket: HTTP {e.response.status_code}") from e

        self._check_response(data, "process_ticket")
        return True, "Ticket processed successfully"

    async def resolve_tickets(
        self,
        ticket_ids: list[int],
        cookie: Optional[str] = None,
    ) -> tuple[bool, str]:
        """Resolve one or more tickets.

        Returns:
            Tuple of (success, message)
        """
        url = f"{self.base_url}{TICKET_RESOLVE_PATH}"
        body = {"ticketIds": ticket_ids}

        try:
            resp = await self._post(url, self._headers(cookie), body)
            resp.raise_for_status()
            data = resp.json()
        except TRANSIENT_EXCEPTIONS as e:
            raise AlertApiError(f"resolve_tickets: connection failed - {e}") from e
        except httpx.HTTPStatusError as e:
            raise AlertApiError(f"resolve_tickets: HTTP {e.response.status_code}") from e

        self._check_response(data, "resolve_tickets")
        return True, f"Resolved {len(ticket_ids)} ticket(s)"

    async def hands_off_ticket(
        self,
        ticket_id: int,
        new_owner: str,
        cookie: Optional[str] = None,
    ) -> tuple[bool, str]:
        """Transfer ticket ownership.

        Returns:
            Tuple of (success, message)
        """
        url = f"{self.base_url}{TICKET_HANDSOFF_PATH}"
        body = {
            "ticketId": ticket_id,
            "newOwner": new_owner,
        }

        try:
            resp = await self._post(url, self._headers(cookie), body)
            resp.raise_for_status()
            data = resp.json()
        except TRANSIENT_EXCEPTIONS as e:
            raise AlertApiError(f"hands_off_ticket: connection failed - {e}") from e
        except httpx.HTTPStatusError as e:
            raise AlertApiError(f"hands_off_ticket: HTTP {e.response.status_code}") from e

        self._check_response(data, "hands_off_ticket")
        return True, f"Ticket transferred to {new_owner}"


# -----------------------------------------------------------------------------
# Client factory
# -----------------------------------------------------------------------------
_client_instance: Optional[AlertApiClient] = None


def get_alert_client() -> Optional[AlertApiClient]:
    """Get AlertApiClient singleton if configured, else None."""
    global _client_instance
    if _client_instance is not None:
        return _client_instance

    base_url = getattr(dynamic_settings, "alert_api_base_url", None) or ""

    if not base_url:
        logger.debug("alert_api_base_url not configured, AlertApiClient unavailable")
        return None

    _client_instance = AlertApiClient(base_url=base_url)
    return _client_instance
