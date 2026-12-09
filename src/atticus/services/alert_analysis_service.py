"""告警分析页业务逻辑：本地 request_logs 查询、告警组上游代理与解析.

Uses AlertApiClient for all HTTP communication with yqg_alert backend.
"""

import json
import logging
from typing import Any, Optional

from atticus.infra.timezone import *
from atticus.models.alert_analysis_schemas import (
    AlertAnalysisItem,
    AlertConfigBody,
    AlertEmployeeItem,
    AlertGroupItem,
    AnalysisResultBody,
    AutoFillBody,
)
from atticus.models.common_schemas import BizCode, StatusInfo
from atticus.tools.alert_api.client import AlertApiError, get_alert_client

logger = logging.getLogger(__name__)


def extract_duration_ms(doc: Optional[dict[str, Any]]) -> Optional[int]:
    """从 request_logs 文档计算分析耗时（毫秒）。

    口径与巡检 (`inspection/routes._extract_duration_ms`) 保持一致：
    优先读已落库的 ``metadata.duration_ms``，存量数据回退 ``updated_at - timestamp``；
    分析中（无 ``answer``）或字段缺失/非法时返回 ``None``。
    """
    if not doc:
        return None
    raw = (doc.get("metadata") or {}).get("duration_ms")
    if isinstance(raw, (int, float)) and raw >= 0:
        return int(raw)
    if not doc.get("answer"):
        return None
    start = doc.get("timestamp")
    end = doc.get("updated_at")
    if not start or not end:
        return None
    try:
        diff = (end - start).total_seconds() * 1000
        return int(diff) if diff >= 0 else None
    except Exception:
        return None


def doc_to_result_body(doc: dict[str, Any]) -> AnalysisResultBody:
    """将 request_logs 文档转为 AnalysisResultBody（分析中时 answer 可能为 None）。"""
    return AnalysisResultBody(
        ticketId=doc.get("ticket_id") or "",
        query=doc.get("query") or "",
        answer=doc.get("answer") or "",
        reportId=doc.get("report_id"),
        traceId=doc.get("trace_id"),
        agentName=doc.get("agent_name"),
        updatedAt=doc.get("updated_at"),
        timestamp=doc.get("timestamp"),
        metadata=doc.get("metadata") or {},
        feedback=doc.get("feedback"),
        durationMs=extract_duration_ms(doc),
    )


def report_to_result_body(report: dict[str, Any]) -> AnalysisResultBody:
    """将 reports 集合文档转为 AnalysisResultBody。"""
    return AnalysisResultBody(
        ticketId=report.get("ticket_id") or "",
        query="",
        answer=report.get("content") or "",
        reportId=report.get("report_id"),
        traceId=report.get("trace_id"),
        agentName=report.get("agent_name"),
        updatedAt=report.get("updated_at"),
        timestamp=report.get("created_at"),
        metadata=report.get("metadata") or {},
        reportFeedback=report.get("report_feedback"),
    )


def _ms_to_datetime(ms: Any) -> Optional[datetime]:
    """将毫秒时间戳转为 datetime (UTC)."""
    if ms is None:
        return None
    try:
        if isinstance(ms, (int, float)):
            return datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc)
        return None
    except (ValueError, OSError):
        return None


# -----------------------------------------------------------------------------
# Read Operations (delegating to AlertApiClient)
# -----------------------------------------------------------------------------


async def fetch_alert_groups(
    cookie: Optional[str] = None,
) -> tuple[list[AlertGroupItem], Optional[StatusInfo]]:
    """请求 rhino alert-admin 告警组列表，解析 groupNameMap 为 [AlertGroupItem]。

    Returns:
        (items, None) 成功；( [], error_status ) 失败。
    """
    client = get_alert_client()
    if not client:
        return [], StatusInfo.error("Alert API not configured", BizCode.INTERNAL_ERROR)

    try:
        raw_items = await client.list_groups(cookie)
        items = [AlertGroupItem(id=item["id"], name=item["name"]) for item in raw_items]
        return items, None
    except AlertApiError as e:
        logger.warning("fetch_alert_groups failed: %s", e)
        return [], StatusInfo.error(str(e), BizCode.INTERNAL_ERROR)


async def fetch_employee_list(
    cookie: Optional[str] = None,
) -> tuple[list[AlertEmployeeItem], Optional[StatusInfo]]:
    """请求员工列表用于通知人下拉。

    Returns:
        (items, None) 成功；( [], error_status ) 失败。
    """
    client = get_alert_client()
    if not client:
        return [], None  # Not an error - just not configured

    try:
        raw_items = await client.list_employees(cookie)
        items = [
            AlertEmployeeItem(
                id=item["id"],
                name=item["name"],
                department=item.get("department", ""),
                mail=item.get("mail", ""),
            )
            for item in raw_items
        ]
        return items, None
    except AlertApiError as e:
        logger.warning("fetch_employee_list failed: %s", e)
        return [], StatusInfo.error(str(e), BizCode.INTERNAL_ERROR)


async def fetch_alert_tickets(
    cookie: Optional[str] = None,
    group_id: str = "",
    start_time_ms: Optional[int] = None,
    end_time_ms: Optional[int] = None,
    page_no: int = 1,
    page_size: int = 10,
    ticket_ids: Optional[list[str]] = None,
    exclude_ticket_ids: Optional[list[str]] = None,
) -> tuple[list[AlertAnalysisItem], int, Optional[StatusInfo], Optional[str]]:
    """请求 rhino alert-admin 工单列表 (POST /alert-admin/v2/alert/query)。

    Returns:
        (items, total, None, group_id) 成功；( [], 0, error_status, None ) 失败。
    """
    client = get_alert_client()
    if not client:
        return [], 0, StatusInfo.error("Alert API not configured", BizCode.INTERNAL_ERROR), None

    try:
        raw_items, total, group_id_from_response = await client.query_tickets(
            cookie=cookie,
            group_id=group_id,
            start_time_ms=start_time_ms,
            end_time_ms=end_time_ms,
            page_no=page_no,
            page_size=page_size,
            ticket_ids=ticket_ids,
            exclude_ticket_ids=exclude_ticket_ids,
        )
    except AlertApiError as e:
        logger.warning("fetch_alert_tickets failed: %s", e)
        return [], 0, StatusInfo.error(str(e), BizCode.INTERNAL_ERROR), None

    # Transform raw dicts to AlertAnalysisItem objects
    items: list[AlertAnalysisItem] = []
    for row in raw_items:
        ticket_id = row.get("ticketId")
        if ticket_id is None:
            continue
        ts = _ms_to_datetime(row.get("startTime"))
        level = row.get("alertLevel")
        app_name = row.get("appName")
        config_name = row.get("configName")
        alert_config_id = row.get("alertConfigId")

        metadata: dict[str, Any] = {
            "alertLevel": level,
            "startTime": ts_to_str(row.get("startTime")),
            "activeTimes": row.get("activeTimes"),
            "alertStatus": row.get("alertStatus"),
            "groupKey": row.get("groupKey"),
            "configName": config_name,
            "lastResult": row.get("lastResult"),
            "lastQueryDetail": row.get("lastQueryDetail"),
            "appName": app_name,
            "owner": row.get("owner"),
        }
        items.append(
            AlertAnalysisItem(
                ticketId=str(ticket_id),
                alertConfigId=str(alert_config_id),
                query=str(config_name or ""),
                answer="",
                appName=str(app_name) if app_name else None,
                updatedAt=ts,
                timestamp=ts,
                alertLevel=str(level) if level else None,
                ticketProcessStatus=str(row.get("ticketProcessStatus"))
                if row.get("ticketProcessStatus")
                else None,
                metadata=metadata,
            )
        )

    return items, total, None, group_id_from_response


async def fetch_ticket_detail(
    cookie: Optional[str] = None,
    ticket_id: str = "",
) -> tuple[Optional[AlertAnalysisItem], Optional[StatusInfo]]:
    """获取单个工单详情，包含规则配置信息。"""
    items, total, error, _ = await fetch_alert_tickets(
        cookie=cookie,
        page_no=1,
        page_size=999,
        ticket_ids=[ticket_id],
    )
    if error:
        return None, error
    if not items:
        return None, StatusInfo.error("Ticket not found", BizCode.PARAM_ERROR)

    item = items[0]
    # 进一步请求查询规则详情，获取更完整的 query 和 metadata
    alert_config, config_error = await fetch_alert_config(
        alert_config_id=item.alertConfigId,
        cookie=cookie,
    )
    if config_error:
        logger.warning(
            "Failed to fetch alert config for ticket %s: %s", ticket_id, config_error.detail
        )
    else:
        if alert_config and alert_config.desc and alert_config.desc.strip():
            item.metadata["processSuggestion"] = alert_config.desc

        if alert_config and alert_config.alertConfig and alert_config.alertConfig.sopLink:
            item.metadata["sopLink"] = alert_config.alertConfig.sopLink

        if alert_config and alert_config.businessType:
            at = str(alert_config.businessType).strip()
            if at:
                item.metadata["alertType"] = at

        if alert_config and alert_config.description:
            desc = str(alert_config.description).strip()
            if desc:
                item.metadata["aiDescription"] = desc

        if alert_config:
            item.metadata["configId"] = alert_config.id
            item.metadata["configName"] = alert_config.name
            item.metadata["groupId"] = str(alert_config.groupId)
            item.metadata["serviceName"] = alert_config.nodeId if alert_config.nodeId else ""
    return item, None


async def fetch_alert_config(
    alert_config_id: str,
    cookie: Optional[str] = None,
) -> tuple[Optional[AlertConfigBody], Optional[StatusInfo]]:
    """请求 rhino alert-admin 规则详情 (GET /alert-admin/alertConfig)，返回结构化 body。"""
    client = get_alert_client()
    if not client:
        return None, StatusInfo.error("Alert API not configured", BizCode.INTERNAL_ERROR)

    try:
        body_data = await client.get_alert_config(alert_config_id, cookie)
    except AlertApiError as e:
        logger.warning("fetch_alert_config failed: %s", e)
        return None, StatusInfo.error(str(e), BizCode.INTERNAL_ERROR)

    if not body_data:
        return None, StatusInfo.error("Config not found", BizCode.PARAM_ERROR)

    try:
        body = AlertConfigBody.model_validate(body_data)
    except Exception as e:
        logger.warning("Alert config body parse error: %s", e)
        return None, StatusInfo.error("Invalid response format", BizCode.INTERNAL_ERROR)

    return body, None


# -----------------------------------------------------------------------------
# Write Operations (delegating to AlertApiClient)
# -----------------------------------------------------------------------------


async def process_ticket(
    cookie: Optional[str],
    ticket_id: str,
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
) -> tuple[bool, Optional[str], Optional[StatusInfo]]:
    """Proxy ticket process request to yqg_alert.

    Returns:
        (success, message, error_status) - error_status is None on success
    """
    client = get_alert_client()
    if not client:
        return False, None, StatusInfo.error("Alert API not configured", BizCode.INTERNAL_ERROR)

    try:
        success, message = await client.process_ticket(
            ticket_id=int(ticket_id),
            cookie=cookie,
            ticket_status=ticket_status,
            tags=tags,
            reason=reason,
            processing=processing,
            desc=desc,
            reach=reach,
            handler=handler,
            future_plans=future_plans,
            responsible_user=responsible_user,
            enable_notify=enable_notify,
            relation_ticket_id=relation_ticket_id,
            create_bug=create_bug,
            tapd_bug_title=tapd_bug_title,
            overwrite_bug=overwrite_bug,
            bug_tapd=bug_tapd,
            story_tapds=story_tapds,
            atticus_agent_name=atticus_agent_name,
            atticus_report_version=atticus_report_version,
            atticus_trace_id=atticus_trace_id,
        )
        return success, message, None
    except AlertApiError as e:
        logger.warning("process_ticket failed: %s", e)
        return False, None, StatusInfo.error(str(e), BizCode.INTERNAL_ERROR)


async def resolve_tickets(
    cookie: Optional[str],
    ticket_ids: list[str],
) -> tuple[bool, Optional[str], Optional[StatusInfo]]:
    """Proxy ticket resolve request to yqg_alert.

    Returns:
        (success, message, error_status)
    """
    client = get_alert_client()
    if not client:
        return False, None, StatusInfo.error("Alert API not configured", BizCode.INTERNAL_ERROR)

    try:
        success, message = await client.resolve_tickets([int(tid) for tid in ticket_ids], cookie)
        return success, message, None
    except AlertApiError as e:
        logger.warning("resolve_tickets failed: %s", e)
        return False, None, StatusInfo.error(str(e), BizCode.INTERNAL_ERROR)


async def hands_off_ticket(
    cookie: Optional[str],
    ticket_id: str,
    new_owner: str,
) -> tuple[bool, Optional[str], Optional[StatusInfo]]:
    """Proxy ticket handsOff request to yqg_alert.

    Returns:
        (success, message, error_status)
    """
    client = get_alert_client()
    if not client:
        return False, None, StatusInfo.error("Alert API not configured", BizCode.INTERNAL_ERROR)

    try:
        success, message = await client.hands_off_ticket(int(ticket_id), new_owner, cookie)
        return success, message, None
    except AlertApiError as e:
        logger.warning("hands_off_ticket failed: %s", e)
        return False, None, StatusInfo.error(str(e), BizCode.INTERNAL_ERROR)


# -----------------------------------------------------------------------------
# Alert event details extraction
# -----------------------------------------------------------------------------


def _format_timestamp_ms(ts_ms: int | None) -> str:
    if not ts_ms:
        return ""
    try:
        from datetime import datetime, timezone
        dt = datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc)
        return dt.strftime("%Y-%m-%d %H:%M UTC")
    except (ValueError, OSError):
        return ""


def extract_alert_details_summary(ticket_detail_body: dict[str, Any]) -> str:
    """从 /alert-admin/v2/ticket/queryDetail 的 body 中提取最近 ACTIVE 事件的 details 摘要。

    返回格式化的纯文本，可直接注入分析 prompt。空字符串表示无可用数据。
    """
    events = ticket_detail_body.get("alertEventList") or []
    active_events = [
        e for e in events
        if (e.get("alertStatus") or "") == "ACTIVE"
    ]
    if not active_events:
        return ""

    latest = max(active_events, key=lambda e: e.get("timeCreated") or 0)
    result = latest.get("alertResult") or {}
    details = result.get("details") or []
    if not details:
        return ""

    alert_level = result.get("alertLevel") or latest.get("alertLevel") or ""
    execute_time = _format_timestamp_ms(result.get("executeTime"))

    lines: list[str] = []
    lines.append("【最近告警事件详情】")
    if alert_level:
        lines.append(f"告警级别: {alert_level}")
    if execute_time:
        lines.append(f"触发时间: {execute_time}")

    capped = details[:3]
    lines.append(f"\n告警触发的实体及指标（共 {len(details)} 个{'，仅展示前 3 个' if len(details) > 3 else ''}）:")
    for d in capped:
        entity = d.get("entity") or d.get("group") or "N/A"
        detail_text = d.get("detail") or ""
        current = d.get("current")
        threshold_parts: list[str] = []
        tag_thresholds = d.get("tagThresholds") or {}
        if tag_thresholds.get("errMax") is not None:
            threshold_parts.append(f"ERROR > {tag_thresholds['errMax']}")
        if tag_thresholds.get("warnMax") is not None:
            threshold_parts.append(f"WARN > {tag_thresholds['warnMax']}")
        if not threshold_parts and d.get("threshold") is not None:
            threshold_parts.append(str(d["threshold"]))
        threshold_str = ", ".join(threshold_parts) if threshold_parts else "N/A"

        parts = [f"  - 实体: {entity}"]
        if detail_text:
            parts.append(f"    指标描述: {detail_text}")
        value_str = f"当前值: {current}" if current is not None else ""
        if value_str or threshold_str != "N/A":
            parts.append(f"    {value_str}{' / ' if value_str else ''}阈值: {threshold_str}")
        lines.append("\n".join(parts))

    lines.append(
        "\n请结合上述告警事件的实际触发实体和指标数据进行分析，"
        "告警规则配置的服务名仅为规则挂载点，不一定是实际出问题的对象。"
    )
    return "\n".join(lines)


# -----------------------------------------------------------------------------
# Report utilities (not related to Alert API)
# -----------------------------------------------------------------------------


async def load_report_content(
    trace_id: str = "",
    ticket_id: str = "",
) -> Optional[str]:
    """按 traceId → ticketId 优先级加载报告正文，找不到返回 None。"""
    from atticus.infra.report_store import ReportStore

    store = ReportStore()
    report = None

    if trace_id:
        report = await store.get_report_by_trace(trace_id, report_type=["alert_report"])
    if not report and ticket_id:
        report = await store.get_latest_report(ticket_id, report_type=["alert_report"])

    if report and report.get("content"):
        return report["content"]
    return None


_AUTO_FILL_SYSTEM_PROMPT_TEMPLATE = (
    "你是告警分析报告摘要助手。根据用户提供的告警分析报告，提取以下字段并严格以 JSON 格式返回：\n"
    '{"description": "问题描述（简洁概括告警问题）",'
    ' "reasonLabel": "报警原因标签（从可选项中选最匹配的一个）",'
    ' "reason": "报警原因（详细原因分析）",'
    ' "impact": "影响范围",'
    ' "process": "处理过程",'
    ' "improvement": "改进计划"}'
    "{labels_hint}\n"
    "只返回合法 JSON，不要包含 markdown 代码块或其他文字。\n"
    "\n"
    "【内容安全约束】所有字段值（除 reasonLabel）面向人类阅读，请使用自然语言描述，"
    "且必须遵守以下规则，避免下游 WAF 拦截：\n"
    "1. 不要原样照抄 SQL / NoSQL / Mongo / Lucene / PromQL 等任何查询语句；"
    "如需说明，用中文概括其作用（例如：'对订单表按用户聚合统计'），不要包含 select / insert / update / delete / drop / union / where / from 等 SQL 关键字组合。\n"
    "2. 不要包含完整的 URL / 域名 / 接口路径；如需提及接口或链接，仅描述其用途"
    "（例如：'调用风控查询接口'），不要写出 http(s):// 开头的地址或形如 /api/xxx 的路径。\n"
    "3. 不要包含代码片段、命令行、堆栈、cookie / token / 鉴权头、IP 地址、邮箱等明文。\n"
    "4. 不要包含 HTML 标签、<script>、JavaScript 代码、转义字符（如 &#x; \\u00xx 之类）。\n"
    "5. 文案保持中文叙述，避免大段英文标识符；必要的服务名 / 指标名可以保留，但要去掉参数和取值。"
)


async def auto_fill_from_report(report_content: str, reason_labels: list[str]) -> AutoFillBody:
    """用 fast model 从报告内容中提取表单字段，返回结构化结果。

    通过 FastTaskAgent 上报 Langfuse；本调用通常无上游 agent trace，
    会作为独立 trace 出现在 Langfuse 上（tag: alert / auto_fill）。
    """
    from atticus.agents.internal import FastTaskAgent

    labels_hint = ""
    if reason_labels:
        labels_hint = (
            f"\n可选的报警原因标签（只能从中选一个，无合适则留空）：{', '.join(reason_labels)}"
        )

    # Use str.replace instead of str.format because reason_labels come from
    # an external API and may contain literal ``{`` / ``}`` characters that
    # would otherwise blow up ``.format()`` with KeyError.
    system_prompt = _AUTO_FILL_SYSTEM_PROMPT_TEMPLATE.replace("{labels_hint}", labels_hint)

    raw = await FastTaskAgent().run(
        query=report_content,
        system_prompt=system_prompt,
        tags=["alert", "auto_fill"],
    )
    raw = (raw or "").strip()
    if not raw:
        # FastTaskAgent.run swallows LLM errors and returns ""; surface that
        # as an exception so the caller (routes) can return an error response
        # instead of silently serving an empty auto-fill body.
        raise RuntimeError("auto-fill LLM returned empty response")

    if raw.startswith("```"):
        lines = raw.split("\n")
        lines = [l for l in lines if not l.strip().startswith("```")]
        raw = "\n".join(lines).strip()

    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        logger.warning("auto-fill LLM response is not valid JSON: %s", raw[:200])
        return AutoFillBody()

    return AutoFillBody(
        description=data.get("description", ""),
        reasonLabel=data.get("reasonLabel", ""),
        reason=data.get("reason", ""),
        impact=data.get("impact", ""),
        process=data.get("process", ""),
        improvement=data.get("improvement", ""),
    )


async def fetch_ticket_detail_raw(
    ticket_id: int,
    cookie: Optional[str] = None,
) -> tuple[Optional[dict[str, Any]], Optional[StatusInfo]]:
    """Proxy GET /alert-admin/v2/ticket/queryDetail and return the raw body dict."""
    client = get_alert_client()
    if not client:
        return None, StatusInfo.error("Alert API not configured", BizCode.INTERNAL_ERROR)
    try:
        body = await client.get_ticket_detail(ticket_id, cookie)
    except AlertApiError as e:
        logger.warning("fetch_ticket_detail_raw failed: %s", e)
        return None, StatusInfo.error(str(e), BizCode.INTERNAL_ERROR)
    return body, None


async def fetch_reason_tags(
    group_ids: Optional[list[int]] = None,
    cookie: Optional[str] = None,
) -> tuple[list[str], Optional[StatusInfo]]:
    """Proxy GET /alert-admin/v2/template/queryReasonTags."""
    client = get_alert_client()
    if not client:
        return [], StatusInfo.error("Alert API not configured", BizCode.INTERNAL_ERROR)
    try:
        tags = await client.query_reason_tags(group_ids, cookie)
    except AlertApiError as e:
        logger.warning("fetch_reason_tags failed: %s", e)
        return [], StatusInfo.error(str(e), BizCode.INTERNAL_ERROR)
    return tags, None


async def upload_oncall_file(
    file_bytes: bytes,
    filename: str,
    cookie: Optional[str] = None,
) -> tuple[Optional[tuple[str, str]], Optional[StatusInfo]]:
    """Proxy POST /alert-admin/file/uploadOnCallFile.

    Returns (key, download_url) on success.
    """
    client = get_alert_client()
    if not client:
        return None, StatusInfo.error("Alert API not configured", BizCode.INTERNAL_ERROR)
    try:
        key, download_url = await client.upload_oncall_file(file_bytes, filename, cookie)
    except AlertApiError as e:
        logger.warning("upload_oncall_file failed: %s", e)
        return None, StatusInfo.error(str(e), BizCode.INTERNAL_ERROR)
    return (key, download_url), None
