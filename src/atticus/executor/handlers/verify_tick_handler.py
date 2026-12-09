"""工单 POST CHECK 调度 handler（VerifyTickJob）。

每分钟被 YJob 调起：扫到期 pending_verify 工单 → 逐单跑 verify Agent → 写事件 + 推进 verify_state。
agent 执行见 ticket_agent_service.run_verify_once；状态推进见 ticket_service.process_verify_result。
本地无 YJob 时由 main.py 启动 asyncio 定时任务驱动（参见 main.py 中的 _spawn_periodic）。
"""

import logging

from atticus.executor.event_loop import run_on_main_loop
from atticus.infra.database import reset_thread_mongo
from atticus.infra.ticket_store import TicketStore
from atticus.infra.timezone import now_utc
from atticus.infra.yjob_client import VERIFY_TICK_JOB_CLASS_NAME

logger = logging.getLogger(__name__)


async def run_due_verifications() -> int:
    """扫到期 pending_verify 工单逐单跑一次 POST CHECK，返回处理条数。"""
    from atticus.services.ticket_agent_service import run_verify_once

    due = await TicketStore().find_due_for_verify(now_utc())
    if not due:
        return 0
    logger.info("verify_tick: %d ticket(s) due for POST CHECK", len(due))
    processed = 0
    for doc in due:
        ticket_id = doc.get("ticket_id")
        if not ticket_id:
            continue
        try:
            await run_verify_once(ticket_id)
            processed += 1
        except Exception:
            logger.warning("verify_tick: run_verify_once failed, %s", ticket_id, exc_info=True)
    return processed


def register(executor) -> None:
    """在 executor 上注册 VerifyTickJob handler。"""
    from yjob_executor import JobContext

    @executor.handler(VERIFY_TICK_JOB_CLASS_NAME)
    def handle_verify_tick(ctx: JobContext) -> None:  # noqa: ANN001
        logger.info("running verify_tick job, yjob task_id=%s", getattr(ctx, "task_id", None))
        reset_thread_mongo()
        run_on_main_loop(run_due_verifications())
