"""MCP server composition and entry. Creates FastMCP, registers domain tools, runs."""

from __future__ import annotations

from mcp.server.fastmcp import FastMCP

from atticus.mcp_server.apm import register as register_apm
from atticus.mcp_server.feishu import register as register_feishu
from atticus.mcp_server.gitlab import register as register_gitlab
from atticus.mcp_server.logs import register as register_logs
from atticus.mcp_server.phabricator import register as register_phabricator


def create_mcp() -> FastMCP:
    """Create FastMCP instance and register all domain tools."""
    mcp = FastMCP(
        "Atticus",
        instructions=(
            "Atticus 工具集：飞书 Wiki、APM、日志、GitLab、Phabricator。"
            "飞书：列出目录、预览/批量预览、读取全文、按关键词搜索。"
            "APM：黄金指标、变更事件、Pod 排行、JVM/运行时指标、一键诊断。"
            "日志：log_stats(error_trend/error_classify/pattern_detect)、log_search(cluster/sample)、log_trace(trace_id/request_id)。"
            "GitLab：gitlab_get_file、gitlab_list_dir、gitlab_search_code、MR/commit 查询、gitlab_clone_and_grep 兜底。"
            "Phabricator：phabricator_get_revision、phabricator_get_diff、phabricator_get_raw_diff、phabricator_get_comments。"
        ),
        json_response=True,
    )
    register_feishu(mcp)
    register_apm(mcp)
    register_logs(mcp)
    register_gitlab(mcp)
    register_phabricator(mcp)
    return mcp


def main() -> None:
    """Entry point: run MCP server with stdio transport (for Cursor)."""
    create_mcp().run()