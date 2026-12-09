"""巡检 Auto-Adoption job handler：周期扫描未反馈的正式巡检报告。

- 同版本默认点赞
- 劣化检测：连续 n 次超基线 ×1.5 → 关闭默认反馈 + 企微通知（可配置）
"""

import logging
from typing import Any

from atticus.executor.event_loop import run_on_main_loop
from atticus.infra.database import reset_thread_mongo
from atticus.infra.yjob_client import INSPECTION_AUTO_ADOPTION_JOB_CLASS_NAME

logger = logging.getLogger(__name__)


def register(executor) -> None:
    """Register the auto-adoption handler on the yjob executor."""
    from yjob_executor import JobContext

    @executor.handler(INSPECTION_AUTO_ADOPTION_JOB_CLASS_NAME)
    def handle_auto_adoption(ctx: JobContext) -> None:
        params = ctx.get_params(dict)
        logger.info("auto_adoption: job triggered, params=%s", params)
        reset_thread_mongo()
        run_on_main_loop(_run(params or {}))


async def _run(params: dict[str, Any]) -> None:
    from atticus.services.inspection_auto_adoption import (
        parse_job_params,
        run_auto_adoption,
    )

    kwargs = parse_job_params(params)
    try:
        result = await run_auto_adoption(**kwargs)
        logger.info("auto_adoption: completed, result=%s", result)
    except Exception:
        logger.exception("auto_adoption: failed")
