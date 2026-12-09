"""Yjob executor 各 job 的 handler 注册。"""

from atticus.executor.handlers.alert_feedback_reminder_handler import (
    register as register_alert_feedback_reminder,
)
from atticus.executor.handlers.inspection_adoption_reminder_handler import (
    register as register_adoption_reminder,
)
from atticus.executor.handlers.inspection_auto_adoption_handler import (
    register as register_auto_adoption,
)
from atticus.executor.handlers.inspection_burst_handler import (
    register as register_inspection_burst,
)
from atticus.executor.handlers.inspection_handler import register as register_inspection
from atticus.executor.handlers.langfuse_trace_cleanup_handler import (
    register as register_langfuse_trace_cleanup,
)
from atticus.executor.handlers.langfuse_trace_collect_handler import (
    register as register_langfuse_trace_collect,
)
from atticus.executor.handlers.lifesaver_record_sync_handler import (
    register as register_lifesaver_record_sync,
)
from atticus.executor.handlers.mongo_execution_handler import register as register_mongo_execution
from atticus.executor.handlers.quality_risk_handler import register as register_quality_risk
from atticus.executor.handlers.trace_recovery_handler import register as register_trace_recovery
from atticus.executor.handlers.verify_tick_handler import register as register_verify_tick

__all__ = [
    "register_alert_feedback_reminder",
    "register_inspection",
    "register_inspection_burst",
    "register_adoption_reminder",
    "register_auto_adoption",
    "register_mongo_execution",
    "register_trace_recovery",
    "register_quality_risk",
    "register_langfuse_trace_collect",
    "register_langfuse_trace_cleanup",
    "register_verify_tick",
    "register_lifesaver_record_sync",
]


def register_all(executor) -> None:
    register_alert_feedback_reminder(executor)
    register_inspection(executor)
    register_inspection_burst(executor)
    register_adoption_reminder(executor)
    register_auto_adoption(executor)
    register_mongo_execution(executor)
    register_trace_recovery(executor)
    register_quality_risk(executor)
    register_langfuse_trace_collect(executor)
    register_langfuse_trace_cleanup(executor)
    register_verify_tick(executor)
    register_lifesaver_record_sync(executor)
