"""Alert API tools for ticket analysis.

This module provides the prepare_ticket_analysis tool that:
1. Fetches ticket details from alert-api
2. Filters events (only ACTIVE status)
3. Rewrites the query to a complete alert description
4. Reads SOP document from Feishu (including referenced docs)
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime
from typing import Any, Optional

import httpx
from langchain_core.tools import StructuredTool, tool
from tenacity import retry, stop_after_attempt, wait_exponential

from atticus.infra.config import dynamic_settings
from atticus.tools.feishu_mcp.blocks import TextPart, ImagePart
from atticus.tools.feishu_mcp.client import FeishuMCPClient

logger = logging.getLogger(__name__)

# Maximum number of referenced documents to read
MAX_REFERENCED_DOCS = 5

# Global Feishu client instance
_feishu_client: Optional[FeishuMCPClient] = None


def _get_feishu_client() -> FeishuMCPClient:
    """Get or create Feishu client singleton."""
    global _feishu_client
    if _feishu_client is None:
        _feishu_client = FeishuMCPClient()
    return _feishu_client


def _extract_node_token(url: str) -> Optional[str]:
    """Extract node_token from Feishu wiki URL.

    Args:
        url: Feishu wiki URL like https://fintopia.feishu.cn/wiki/SVaawBxjdiOkRsk1bMYcy8V4n2e

    Returns:
        The node_token (e.g., SVaawBxjdiOkRsk1bMYcy8V4n2e) or None if not a valid wiki URL
    """
    if "/wiki/" in url:
        return url.split("/wiki/")[-1].split("?")[0].split("#")[0]
    return None


def _extract_feishu_links(content: str) -> list[tuple[str, str]]:
    """Extract Feishu wiki links from document content.

    Supports multiple link formats:
    1. Full URLs: https://xxx.feishu.cn/wiki/SVaawBxjdiOkRsk1bMYcy8V4n2e
    2. Markdown links with node_token: [文档名](node_token=xxx)
    3. Mention doc format: [📄 文档名](node_token=xxx)

    Args:
        content: Document content string

    Returns:
        List of tuples (node_token, source_format) for unique referenced documents
    """
    found_tokens: dict[str, str] = {}  # node_token -> source format

    # Pattern 1: Full Feishu wiki URLs
    url_pattern = r'https?://[^\s]*\.feishu\.cn/wiki/([A-Za-z0-9]+)'
    for match in re.finditer(url_pattern, content):
        token = match.group(1)
        if token and token not in found_tokens:
            found_tokens[token] = match.group(0)
            logger.debug(f"Found wiki URL: {match.group(0)} -> {token}")

    # Pattern 2: Markdown links with node_token format: [text](node_token=xxx)
    # This is the format used by Feishu blocks parser for wiki links and mentions
    node_token_pattern = r'\[([^\]]*)\]\(node_token=([A-Za-z0-9]+)\)'
    for match in re.finditer(node_token_pattern, content):
        title = match.group(1)
        token = match.group(2)
        if token and token not in found_tokens:
            found_tokens[token] = f"[{title}](node_token={token})"
            logger.debug(f"Found node_token link: {title} -> {token}")

    # Pattern 3: Standalone node_token mentions: (node_token=xxx) without markdown link
    standalone_pattern = r'\(node_token=([A-Za-z0-9]+)\)'
    for match in re.finditer(standalone_pattern, content):
        token = match.group(1)
        if token and token not in found_tokens:
            found_tokens[token] = f"(node_token={token})"
            logger.debug(f"Found standalone node_token: {token}")

    logger.debug(f"Extracted {len(found_tokens)} unique Feishu document references from content")
    return list(found_tokens.items())


def _format_timestamp(ts_ms: Optional[int]) -> str:
    """Format millisecond timestamp to readable string."""
    if not ts_ms:
        return "N/A"
    try:
        dt = datetime.fromtimestamp(ts_ms / 1000)
        return dt.strftime("%Y-%m-%d %H:%M")
    except (ValueError, OSError):
        return "N/A"


def _format_first_event(event: Optional[dict]) -> Optional[dict]:
    """Format the latest alert event for output.

    Args:
        event: Alert event dict from alertEventVOList

    Returns:
        Formatted event dict with key fields
    """
    if not event:
        return None

    result = event.get("alertResult") or {}
    details = result.get("details") or []
    detail = details[0] if details else {}

    return {
        "alert_level": result.get("alertLevel"),
        "current_value": detail.get("current"),
        "threshold": detail.get("threshold"),
        "entity": detail.get("entity"),
        "detail_text": detail.get("detail"),
        "tags": (detail.get("tagThresholds") or {}).get("tags"),
        "warn_threshold": (detail.get("tagThresholds") or {}).get("warnMax"),
        "error_threshold": (detail.get("tagThresholds") or {}).get("errMax"),
    }


def _rewrite_query(ticket_detail: dict) -> str:
    """Rewrite ticketId to a complete alert description.

    Args:
        ticket_detail: Parsed ticket detail dict

    Returns:
        Rewritten query string with full alert context
    """
    latest = ticket_detail.get("latest_event") or {}

    start_time = _format_timestamp(ticket_detail.get("start_time"))
    end_time = _format_timestamp(ticket_detail.get("end_time"))

    # Build time range string
    if start_time != "N/A" and end_time != "N/A":
        # If same day, only show time for end
        if start_time[:10] == end_time[:10]:
            time_range = f"{start_time} - {end_time[11:]}"
        else:
            time_range = f"{start_time} - {end_time}"
    else:
        time_range = f"{start_time} - {end_time}"

    # Build threshold string
    threshold_parts = []
    if latest.get("warn_threshold"):
        threshold_parts.append(f"WARN > {latest['warn_threshold']}")
    if latest.get("error_threshold"):
        threshold_parts.append(f"ERROR > {latest['error_threshold']}")
    threshold_str = ", ".join(threshold_parts) if threshold_parts else str(latest.get("threshold", "N/A"))

    sop_url = ticket_detail.get("sop_url") or "无（需搜索匹配）"

    return f"""[告警分析] {ticket_detail.get('alert_name', 'Unknown Alert')}
服务: {ticket_detail.get('app_name', 'N/A')}
级别: {ticket_detail.get('alert_level', 'N/A')}
时间范围: {time_range}
当前状态: {ticket_detail.get('current_status', 'N/A')}
指标详情:
  - 实体: {latest.get('entity', 'N/A')}
  - 当前值: {latest.get('current_value', 'N/A')}
  - 阈值: {threshold_str}
告警历史: 共 {ticket_detail.get('alert_event_count', 0)} 次告警事件
SOP文档: {sop_url}

请按 SOP 进行分析处理"""


async def fetch_ticket_detail(ticket_id: str) -> Optional[dict]:
    """Fetch and parse ticket detail from alert-api (for routing or other callers).

    Returns:
        Parsed ticket detail dict, or None if fetch/parse failed.
    """
    try:
        raw_data = await _fetch_ticket_detail_from_api(ticket_id)
        return _parse_ticket_response(raw_data, ticket_id)
    except Exception as e:
        logger.warning("fetch_ticket_detail failed for ticket_id=%s", ticket_id, exc_info=True)
        return None


@retry(stop=stop_after_attempt(3), wait=wait_exponential(min=1, max=10))
async def _fetch_ticket_detail_from_api(ticket_id: str) -> dict:
    """Fetch ticket detail from alert-api with retry.

    Args:
        ticket_id: The ticket ID to fetch

    Returns:
        Raw API response dict

    Raises:
        httpx.HTTPError: If all retries fail
    """
    base_url = dynamic_settings.alert_api_base_url
    url = f"{base_url}/mcp/ticket/detail"
    params = {"ticketId": ticket_id}

    async with httpx.AsyncClient(timeout=30.0) as client:
        response = await client.get(url, params=params)
        response.raise_for_status()
        return response.json()


def _parse_ticket_response(data: dict, ticket_id: str) -> dict:
    """Parse alert-api response into structured ticket detail.

    Args:
        data: Raw API response
        ticket_id: Original ticket ID

    Returns:
        Structured ticket detail dict
    """
    ticket = data.get("ticket") or {}
    config = data.get("alertConfig") or {}
    events = ticket.get("alertEventVOList") or []

    # Filter: only keep ACTIVE status events
    alert_events = [e for e in events if e.get("alertStatus") == "ACTIVE"]
    first_event = alert_events[0] if alert_events else None

    # agent_name: from Rhino config "bizName" when present, used downstream
    agent_name_raw = config.get("bizName")
    agent_name = (agent_name_raw or "").strip() or None

    return {
        "ticket_id": str(ticket.get("ticketId", ticket_id)),
        "alert_type": config.get("alertType"),
        "group_id": config.get("groupId"),
        "group_name": config.get("groupName"),
        "alert_name": config.get("name"),
        "app_name": config.get("nodeId"),  # nodeId is the app_name
        "sop_url": config.get("sopLink"),  # May be None
        "agent_name": agent_name,
        "start_time": ticket.get("startTime"),
        "end_time": ticket.get("endTime"),
        "current_status": ticket.get("alertStatus"),
        "alert_level": ticket.get("alertLevel"),
        "first_event": _format_first_event(first_event),
        "alert_event_count": len(alert_events),
        "total_event_count": len(events),
    }


async def _read_sop_with_references(
        sop_url: str,
        feishu_client: FeishuMCPClient,
) -> tuple[Optional[str], Optional[str], list[dict]]:
    """Read SOP document and its referenced documents.

    Args:
        sop_url: Feishu wiki URL of the SOP
        feishu_client: Feishu API client

    Returns:
        Tuple of (sop_content, sop_node_token, referenced_docs)
    """
    sop_node_token = _extract_node_token(sop_url)
    if not sop_node_token:
        logger.warning(f"Invalid SOP URL format: {sop_url}")
        return None, None, []

    # Read SOP content (text only, no images needed for SOP extraction)
    try:
        parts = await feishu_client.get_wiki_content(
            sop_node_token,
            use_blocks_api=True,
            download_images=False,
        )
    except Exception as e:
        logger.error(f"Failed to read SOP document {sop_node_token}: {e}")
        return None, sop_node_token, []

    if not parts:
        return None, sop_node_token, []

    sop_content = "\n\n".join(p.text for p in parts if isinstance(p, TextPart))

    # Extract and read referenced documents (max 5)
    # _extract_feishu_links returns list of (node_token, source_format)
    referenced_links = _extract_feishu_links(sop_content)[:MAX_REFERENCED_DOCS]
    referenced_docs = []

    logger.info(f"Found {len(referenced_links)} document references in SOP")

    for ref_token, source_format in referenced_links:
        if not ref_token or ref_token == sop_node_token:
            continue  # Skip invalid or self-reference

        try:
            logger.debug(f"Reading referenced doc: {ref_token} (from {source_format})")
            ref_parts = await feishu_client.get_wiki_content(
                ref_token,
                use_blocks_api=True,
                download_images=False,
            )
            ref_text = "\n\n".join(p.text for p in ref_parts if isinstance(p, TextPart)) if ref_parts else None
            referenced_docs.append({
                "source": source_format,
                "node_token": ref_token,
                "content": ref_text,
                "error": None,
            })
            logger.debug(f"Successfully read referenced doc: {ref_token}")
        except Exception as e:
            # Skip failed ones, record error
            logger.warning(f"Failed to read referenced doc {ref_token}: {e}")
            referenced_docs.append({
                "source": source_format,
                "node_token": ref_token,
                "content": None,
                "error": str(e),
            })

    logger.info(f"Read {len([d for d in referenced_docs if d['content']])} of {len(referenced_docs)} referenced docs")
    return sop_content, sop_node_token, referenced_docs


def get_alert_api_tools() -> list[StructuredTool]:
    """Get alert API tools for Plan Agent.

    Returns:
        List containing prepare_ticket_analysis tool
    """

    @tool
    async def prepare_ticket_analysis(ticket_id: str) -> str:
        """Prepare all information needed for ticket analysis in one call.

        This tool:
        1. Fetches ticket details from alert-api
        2. Filters events (only ACTIVE status)
        3. Rewrites the query to a complete alert description
        4. Reads SOP document from Feishu (if available)
        5. Reads referenced documents in SOP (up to 5, one level only)

        Args:
            ticket_id: The ticket ID to analyze

        Returns:
            JSON string containing:
            - ticket_id: Original ticket ID
            - app_name: Application name (nodeId)
            - rewritten_query: Complete alert description
            - ticket_detail: Full ticket information
            - sop_content: SOP document content (null if not found)
            - sop_node_token: SOP document node token
            - referenced_docs: List of referenced documents with content
            - has_sop: Whether SOP was found and read successfully
        """
        try:
            # Step 1: Fetch ticket detail from alert-api (with retry)
            raw_data = await _fetch_ticket_detail_from_api(ticket_id)

            # Step 2: Parse response
            ticket_detail = _parse_ticket_response(raw_data, ticket_id)

            # Step 3: Rewrite query
            rewritten_query = _rewrite_query(ticket_detail)

            # Step 4 & 5: Read SOP and referenced documents
            sop_content = None
            sop_node_token = None
            referenced_docs = []

            sop_url = ticket_detail.get("sop_url")
            if sop_url:
                feishu_client = _get_feishu_client()
                sop_content, sop_node_token, referenced_docs = await _read_sop_with_references(
                    sop_url, feishu_client
                )

            result = {
                "ok": True,
                "ticket_id": ticket_detail.get("ticket_id"),
                "app_name": ticket_detail.get("app_name"),
                "rewritten_query": rewritten_query,
                "ticket_detail": ticket_detail,
                "sop_content": sop_content,
                "sop_node_token": sop_node_token,
                "referenced_docs": referenced_docs,
                "has_sop": sop_content is not None,
            }

            return json.dumps(result, ensure_ascii=False, default=str)

        except httpx.HTTPError as e:
            logger.error(f"Failed to fetch ticket {ticket_id} after retries: {e}")
            return json.dumps({
                "ok": False,
                "error": f"Failed to fetch ticket from alert-api: {str(e)}",
                "ticket_id": ticket_id,
            }, ensure_ascii=False)
        except Exception as e:
            logger.error(f"Unexpected error in prepare_ticket_analysis: {e}")
            return json.dumps({
                "ok": False,
                "error": f"Unexpected error: {str(e)}",
                "ticket_id": ticket_id,
            }, ensure_ascii=False)

    return [prepare_ticket_analysis]
