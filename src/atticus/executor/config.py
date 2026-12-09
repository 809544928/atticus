import logging
import os
from atticus.infra.yjob_client import get_yjob_config

logger = logging.getLogger(__name__)

_executor = None


def _get_executor_config() -> dict:
    """环境变量优先，未设置时从 yjob_config 回填。"""
    cfg = get_yjob_config() or {}
    return {
        "app_name": (os.environ.get("YJOB_APP_NAME") or cfg.get("app_name") or "atticus").strip(),
        "scheduler_url": (os.environ.get("YJOB_SCHEDULER_URL") or cfg.get("scheduler_url") or "").strip(),
        "port": int(os.environ.get("YJOB_PORT") or cfg.get("executor_port") or "80"),
        "service_name": (os.environ.get("YJOB_SERVICE_NAME") or cfg.get("service_name") or "").strip(),
        "namespace": (os.environ.get("YJOB_NAMESPACE") or cfg.get("namespace") or "").strip(),
        "cluster_name": (os.environ.get("YJOB_CLUSTER_NAME") or cfg.get("cluster_name") or "").strip(),
    }


def get_executor():
    """在配置有效时创建并返回 YJobExecutor，否则返回 None。仅创建一次。"""
    global _executor
    if _executor is not None:
        return _executor
    try:
        from yjob_executor import YJobExecutor
    except ImportError:
        logger.debug("yjob_executor not installed, executor disabled")
        return None
    # YJobExecutor reads ENV_TAG to decide dev_mode; sync from ENV so that
    # config.ini-based environment (e.g. "dev") is respected automatically.
    if not os.environ.get("ENV_TAG"):
        env_val = os.environ.get("ENV", "")
        if env_val:
            os.environ["ENV_TAG"] = env_val

    cfg = _get_executor_config()
    if not cfg["scheduler_url"]:
        logger.debug("yjob scheduler_url not set, executor disabled")
        return None
    _executor = YJobExecutor(
        app_name=cfg["app_name"],
        scheduler_url=cfg["scheduler_url"],
        port=cfg["port"],
    )
    from atticus.executor.handlers import register_all
    register_all(_executor)
    return _executor
