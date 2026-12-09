"""Report tools for agents.

Provides ``write_report`` – a tool that lets the discussion Agent
create / regenerate / append-to a report.  Each invocation writes a
**new version** to the ``reports`` collection and soft-deletes stale
discuss records (excluding the current session).

The tool reads ``ticket_id``, ``source``, ``session_id`` etc.
from the request context propagated via LangGraph's configurable.
"""

import logging
from typing import Optional

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from atticus.infra.request_context import get_effective_atticus_context, get_request_context

logger = logging.getLogger(__name__)

_SOURCE_TO_REPORT_TYPE: dict[str, str] = {
    "alert_analysis": "alert_report",
    "alert_reanalyze": "alert_report",
    "alert_discuss": "alert_report",
    "inspection": "inspection",
    "inspection_discuss": "inspection",
    "quality_risk": "quality_risk",
    "quality_risk_discuss": "quality_risk",
    "ticket_analysis": "ticket_analysis",
    "ticket_verify": "ticket_verify",
}


class WriteReportInput(BaseModel):
    """Input schema for write_report tool."""

    content: str = Field(description="完整的最终报告内容（Markdown 格式）。")


async def write_report(content: str) -> str:
    """Write a new version of the report to the reports collection.

    Also soft-deletes stale discuss records for the same ticket
    (excluding the current session) so that subsequent visitors
    inherit the updated report's checkpoint.
    """
    try:
        ctx = get_request_context()
        atticus_ctx = get_effective_atticus_context()

        trace_id = (ctx.trace_id if ctx else None) or atticus_ctx.get("trace_id", "")
        session_id = (ctx.session_id if ctx else None) or atticus_ctx.get("session_id", "")
        user_id: Optional[str] = (ctx.user_id if ctx else None) or atticus_ctx.get("user_id")
        agent_name: str = (ctx.agent_name if ctx else None) or atticus_ctx.get("agent_name", "")
        ticket_id: str = atticus_ctx.get("ticket_id", "")
        source: str = atticus_ctx.get("source", "")
        task_id: str = atticus_ctx.get("task_id", "")
        run_mode: Optional[str] = atticus_ctx.get("run_mode") or None

        # dry-run (sop-harness verify): agent runs normally and returns the full
        # report, but nothing is persisted — no reports collection write.
        if atticus_ctx.get("dry_run"):
            logger.info("write_report: dry_run=True, skipping persistence")
            return "✅ [dry-run] 报告已生成（未落库）— 报告内容已在上方输出"

        if not ticket_id:
            logger.warning("write_report: no ticket_id in context, skipping")
            return "⚠️ 无法保存报告（缺少 ticket_id）— 报告内容已在上方输出"

        report_type = _SOURCE_TO_REPORT_TYPE.get(source, "")
        if not report_type:
            logger.warning("write_report: unknown source=%s, cannot determine report_type", source)
            return "⚠️ 无法保存报告（未知来源）— 报告内容已在上方输出"

        from atticus.infra.report_store import ReportStore

        store = ReportStore()
        report_id, is_new = await store.create_report(
            ticket_id=ticket_id,
            trace_id=trace_id,
            report_type=report_type,
            content=content,
            session_id=session_id,
            agent_name=agent_name,
            task_id=task_id or None,
            created_by=user_id,
            run_mode=run_mode,
        )

        if report_id:
            logger.info(
                "write_report: saved report_id=%s, ticket=%s, type=%s, is_new=%s",
                report_id,
                ticket_id,
                report_type,
                is_new,
            )

            if is_new:
                try:
                    discuss_source_map = {
                        "alert_report": "alert_discuss",
                        "inspection": "inspection_discuss",
                        "quality_risk": "quality_risk_discuss",
                    }
                    discuss_source = discuss_source_map.get(report_type, "")
                    if discuss_source:
                        versions = await store.list_versions(ticket_id, report_type=[report_type])
                        version_num = len(versions)
                        from atticus.infra.chat_history_store import ChatHistoryStore

                        await ChatHistoryStore().notify_discuss_of_version_update(
                            ticket_id=ticket_id,
                            source=discuss_source,
                            created_by=user_id,
                            report_content=content,
                            version=version_num,
                            exclude_session_id=session_id,
                        )
                except Exception as notify_err:
                    logger.warning("write_report: discuss notification failed: %s", notify_err)

            return f"✅ 报告已保存（report_id: {report_id}）"
        else:
            return "⚠️ 报告存储失败 — 报告内容已在上方输出"

    except Exception as e:
        logger.error("write_report failed: %s", e, exc_info=True)
        return f"⚠️ 报告存储异常: {e} — 报告内容已在上方输出"


def get_report_tools() -> list[StructuredTool]:
    """Return report tools for agent tool assembly."""
    return [
        StructuredTool.from_function(
            name="write_report",
            description=(
                "保存分析报告到报告库。\n\n"
                "**必须调用的场景：**\n"
                "- 告警分析完成后（首次分析或重新分析），必须调用此工具保存完整报告\n"
                "- 用户明确要求「重新生成报告」「重写报告」「修改报告」「补充报告」\n\n"
                "**禁止调用的场景：**\n"
                "- 用户只是提问、讨论、要求解释报告内容\n\n"
                "调用时传入完整的最终报告（Markdown），工具会自动写入新版本。"
            ),
            func=lambda **kwargs: None,
            coroutine=write_report,
            args_schema=WriteReportInput,
        ),
    ]
