"""Quality-risk scheduled scan handler.

Runs one scan batch per invocation:
- Phase 1 (rules) → candidates
- Phase 2 (Analyst Agent) → unified Markdown report + triage audit log

See ``atticus.services.quality_risk_scan.run_quality_risk_scan`` for details.
"""

import logging
import threading

from atticus.executor.event_loop import run_on_main_loop
from atticus.infra.database import reset_thread_mongo

logger = logging.getLogger(__name__)

QUALITY_RISK_JOB_CLASS_NAME = "com.atticus.quality_risk.QualityRiskScanJob"

_running = False
_lock = threading.Lock()


def register(executor) -> None:
    """Register quality risk scan handler on executor."""
    from yjob_executor import JobContext

    @executor.handler(QUALITY_RISK_JOB_CLASS_NAME)
    def handle_quality_risk_scan(ctx: JobContext) -> None:
        global _running
        with _lock:
            if _running:
                logger.info("quality_risk_scan: already running, skip")
                return
            _running = True
        try:
            params = ctx.get_params(dict) if hasattr(ctx, "get_params") else {}
            params = params or {}
            lookback_hours = int(params.get("lookback_hours", 2))
            end_time_back_minutes = int(params.get("end_time_back_minutes", 60))
            logger.info(
                "quality_risk_scan: starting, lookback_hours=%d end_back_min=%d",
                lookback_hours,
                end_time_back_minutes,
            )
            reset_thread_mongo()
            run_on_main_loop(
                _run_scan(
                    lookback_hours,
                    end_time_back_minutes=end_time_back_minutes,
                )
            )
        except Exception:
            logger.exception("quality_risk_scan: failed")
        finally:
            with _lock:
                _running = False


async def _run_scan(
    lookback_hours: int = 1,
    end_time_back_minutes: int = 60,
) -> None:
    from atticus.services.quality_risk_scan import build_notify_summary_text, run_quality_risk_scan

    result = await run_quality_risk_scan(
        lookback_hours,
        end_time_back_minutes=end_time_back_minutes,
    )
    summary = build_notify_summary_text(result)
    stats = result.get("anomaly_stats") or {}
    logger.info(
        "quality_risk_scan: scan_id=%s status=%s candidates=%d anomalies=%d report_id=%s | %s",
        result.get("scan_id", "-"),
        result.get("status", "unknown"),
        int(result.get("candidates_total", 0) or 0),
        int(stats.get("total", 0) or 0),
        result.get("report_id", "") or "-",
        summary,
    )
