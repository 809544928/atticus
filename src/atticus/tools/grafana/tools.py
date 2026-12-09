"""Grafana LangChain tools for dashboard data reading."""

from __future__ import annotations

import json
import logging
from typing import Optional

import httpx
from langchain_core.tools import tool

from atticus.tools.grafana.client import GrafanaClient, parse_dashboard_url

logger = logging.getLogger(__name__)

_client: Optional[GrafanaClient] = None


def get_client() -> GrafanaClient:
    global _client
    if _client is None:
        _client = GrafanaClient()
    return _client


def reset_client() -> None:
    """Reset the singleton so the next call creates a fresh client."""
    global _client
    _client = None


def _compact_json(obj: object) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)


@tool
async def grafana_list_panels(
    dashboard_url: str,
) -> str:
    """List all queryable panels in a Grafana dashboard.

    Use this FIRST to see what charts/panels are available before fetching data.
    Parses the dashboard URL to extract UID and time range automatically.

    Args:
        dashboard_url: Full Grafana dashboard URL, e.g.
            https://grafana.example.com/d/abc123/my-dashboard?orgId=1&from=now-3h&to=now

    Returns:
        Panel list with id, title, type, and datasource info.
    """
    try:
        url_info = parse_dashboard_url(dashboard_url)
    except ValueError as e:
        return f"URL 解析失败: {e}"

    client = get_client()
    client.ensure_base_url_from(dashboard_url)
    try:
        dashboard_json = await client.get_dashboard(url_info["uid"], org_id=url_info.get("org_id"))
    except httpx.HTTPStatusError as e:
        logger.error("Failed to fetch dashboard %s: %s", url_info["uid"], e)
        if e.response.status_code == 404:
            return (
                f"获取 Dashboard 失败 404 (uid={url_info['uid']})。"
                "可能原因：1) Token 无该仪表盘查看权限（Grafana 对无权限常返回 404）；"
                "2) 多组织实例下需在 URL 中带 orgId，且 Token 属于该组织。"
            )
        return f"获取 Dashboard 失败 (uid={url_info['uid']}): HTTP {e.response.status_code}"
    except Exception as e:
        logger.error("Failed to fetch dashboard %s: %s", url_info["uid"], e)
        return f"获取 Dashboard 失败 (uid={url_info['uid']}): {e}"

    all_panels = client.extract_panels(dashboard_json)
    queryable = client.filter_queryable_panels(all_panels)

    meta = dashboard_json.get("dashboard", {})
    title = meta.get("title", "")

    lines = [
        f"Dashboard: {title} (uid: {url_info['uid']})",
        f"Time range: {url_info['time_from']} → {url_info['time_to']}",
        f"Panels: {len(queryable)} queryable / {len(all_panels)} total",
        "",
    ]

    for p in queryable:
        ds = p.get("datasource") or {}
        ds_info = ds.get("type", "") if isinstance(ds, dict) else str(ds)
        target_count = len(p.get("targets", []))
        lines.append(
            f"  [{p.get('id')}] {p.get('title', '(untitled)')}  "
            f"type={p.get('type', '?')}  datasource={ds_info}  targets={target_count}"
        )

    lines.append("")
    lines.append(
        "Use grafana_query_panel(dashboard_url, panel_id=...) or "
        "grafana_query_panel(dashboard_url, panel_title=...) to fetch data."
    )

    return "\n".join(lines)


@tool
async def grafana_query_panel(
    dashboard_url: str,
    panel_id: Optional[int] = None,
    panel_title: Optional[str] = None,
    include_points: bool = False,
) -> str:
    """Query time-series data for a specific panel in a Grafana dashboard.

    Specify panel by ID or title (from grafana_list_panels output).
    Returns summary statistics (min/max/avg/p50/p99) for each series.
    Set include_points=True to also get the raw data points (larger output).

    Args:
        dashboard_url: Full Grafana dashboard URL (same as grafana_list_panels).
        panel_id: Panel ID (integer, from grafana_list_panels output).
        panel_title: Panel title (substring match, case-insensitive). Use if panel_id unknown.
        include_points: If True, include raw time-series points in output. Default False.

    Returns:
        JSON with series names, summary stats, and optionally raw points.
    """
    if panel_id is None and not panel_title:
        return "请指定 panel_id 或 panel_title 来选择面板。先用 grafana_list_panels 查看可用面板。"

    try:
        url_info = parse_dashboard_url(dashboard_url)
    except ValueError as e:
        return f"URL 解析失败: {e}"

    client = get_client()
    client.ensure_base_url_from(dashboard_url)
    try:
        dashboard_json = await client.get_dashboard(url_info["uid"], org_id=url_info.get("org_id"))
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 404:
            return (
                "获取 Dashboard 失败 404。可能原因：Token 无该仪表盘查看权限，或为多组织实例时 URL 需带 orgId 且 Token 属于该组织。"
            )
        return f"获取 Dashboard 失败: HTTP {e.response.status_code}"
    except Exception as e:
        return f"获取 Dashboard 失败: {e}"

    all_panels = client.extract_panels(dashboard_json)
    queryable = client.filter_queryable_panels(all_panels)

    target_panel = None
    if panel_id is not None:
        target_panel = next((p for p in queryable if p.get("id") == panel_id), None)
        if not target_panel:
            return f"未找到 panel_id={panel_id}。可用 ID: {[p.get('id') for p in queryable]}"
    elif panel_title:
        needle = panel_title.lower()
        target_panel = next(
            (p for p in queryable if needle in (p.get("title", "")).lower()),
            None,
        )
        if not target_panel:
            titles = [p.get("title", "") for p in queryable]
            return f"未找到标题包含 '{panel_title}' 的面板。可用面板: {titles}"

    result = await client.query_panel_data(
        target_panel,
        url_info["time_from"],
        url_info["time_to"],
        dashboard_json=dashboard_json,
        org_id=url_info.get("org_id"),
        url_variables=url_info.get("variables"),
    )

    if not include_points:
        for s in result.get("series", []):
            s.pop("points", None)

    return _compact_json(result)


@tool
async def grafana_dashboard_summary(
    dashboard_url: str,
    max_panels: int = 20,
) -> str:
    """Fetch summary statistics for ALL panels in a Grafana dashboard at once.

    Returns min/max/avg/p50/p99 for every series in every panel.
    No raw data points — just the statistical overview.
    Use this for a quick health check across the entire dashboard.

    Args:
        dashboard_url: Full Grafana dashboard URL.
        max_panels: Max panels to query (default 20, to limit response size).

    Returns:
        JSON summary of all panels with per-series statistics.
    """
    try:
        url_info = parse_dashboard_url(dashboard_url)
    except ValueError as e:
        return f"URL 解析失败: {e}"

    client = get_client()
    client.ensure_base_url_from(dashboard_url)
    try:
        dashboard_json = await client.get_dashboard(url_info["uid"], org_id=url_info.get("org_id"))
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 404:
            return (
                "获取 Dashboard 失败 404。可能原因：Token 无该仪表盘查看权限，或为多组织实例时 URL 需带 orgId 且 Token 属于该组织。"
            )
        return f"获取 Dashboard 失败: HTTP {e.response.status_code}"
    except Exception as e:
        return f"获取 Dashboard 失败: {e}"

    all_panels = client.extract_panels(dashboard_json)
    queryable = client.filter_queryable_panels(all_panels)

    if len(queryable) > max_panels:
        queryable = queryable[:max_panels]

    meta = dashboard_json.get("dashboard", {})
    summary: dict[str, object] = {
        "dashboard_title": meta.get("title", ""),
        "uid": url_info["uid"],
        "time_range": {"from": url_info["time_from"], "to": url_info["time_to"]},
        "panel_count": len(queryable),
        "panels": [],
    }

    for panel in queryable:
        try:
            result = await client.query_panel_data(
                panel,
                url_info["time_from"],
                url_info["time_to"],
                dashboard_json=dashboard_json,
                org_id=url_info.get("org_id"),
                url_variables=url_info.get("variables"),
            )
        except Exception as e:
            logger.warning("Panel %s query failed: %s", panel.get("id"), e)
            result = {
                "panel_id": panel.get("id"),
                "title": panel.get("title", ""),
                "error": str(e),
            }

        for s in result.get("series", []):
            s.pop("points", None)

        summary["panels"].append(result)

    return _compact_json(summary)


grafana_tools = [
    grafana_list_panels,
    grafana_query_panel,
    grafana_dashboard_summary,
]
