"""Yjob 客户端封装：从 yjob_config（JSON）读取配置，提供 create_job / update_job / pause_job / resume_job / trigger。

当 yjob_config 未配置或解析失败时，各方法返回 None/False，调用方仅落库不调 yjob。
"""

import json
import logging
from typing import Any, Callable, Optional, TypeVar

from atticus.infra.config import dynamic_settings

logger = logging.getLogger(__name__)

T = TypeVar("T")

INSPECTION_JOB_CLASS_NAME = "com.atticus.inspection.InspectionJob"
INSPECTION_AUTO_ADOPTION_JOB_CLASS_NAME = "com.atticus.inspection.InspectionAutoAdoptionJob"
INSPECTION_BURST_JOB_CLASS_NAME = "com.atticus.inspection.InspectionBurstJob"
VERIFY_TICK_JOB_CLASS_NAME = "com.atticus.ticket.VerifyTickJob"
DEFAULT_OPERATOR = "atticus"


def get_yjob_config() -> Optional[dict[str, Any]]:
    """解析 dynamic_settings.yjob_config（JSON 字符串）为 dict。未配置或非法时返回 None。"""
    raw = getattr(dynamic_settings, "yjob_config", None)
    if not raw or not isinstance(raw, str):
        return None
    try:
        cfg = json.loads(raw)
        if not isinstance(cfg, dict):
            return None
        return cfg
    except Exception as e:
        logger.warning("Failed to parse yjob_config JSON: %s", e)
        return None


def get_inspection_service_tag_list() -> Optional[list[str]]:
    cfg = get_yjob_config()
    if not cfg:
        return None
    raw = cfg.get("inspection_service_tag_list")
    if raw is None:
        return None
    if isinstance(raw, list):
        out = [str(x).strip() for x in raw if str(x).strip()]
        return out or None
    logger.warning(
        "yjob_config.inspection_service_tag_list must be a JSON array, got %s", type(raw).__name__
    )
    return None


def get_yjob_job_url(job_name: str) -> Optional[str]:
    """根据 yjob_config 中的 admin_url 和 app_name 拼接 job 详情页 URL。"""
    cfg = get_yjob_config()
    if not cfg:
        return None
    admin_url = (cfg.get("admin_host") or "").strip().rstrip("/")
    app_id = (cfg.get("app_id") or "").strip()
    region = (cfg.get("region") or "").strip()
    if not admin_url or not app_id:
        return None
    return f"{admin_url}/schedule/task-list?appId={app_id}&name={job_name}&yjob-region={region}"


def _get_client():
    """构造 YJobClient 实例（同步）。无配置或导入失败时返回 None。"""
    cfg = get_yjob_config()
    if not cfg:
        return None
    url = (cfg.get("admin_server_host") or "").strip()
    token = (cfg.get("token") or "").strip()
    if not url:
        logger.debug("yjob_config missing admin_url or token")
        return None
    try:
        from yjob_client import YJobClient

        return YJobClient(url=url, token=token)
    except ImportError as e:
        logger.warning("yjob_client not available: %s", e)
        return None


def _with_yjob_client(operation_name: str, fn: Callable[[Any], T], *, default: T) -> T:
    """获取 client、执行 fn(client)，并在 finally 中关闭 client；异常时打日志并返回 default 或向上抛错。"""
    client = _get_client()
    if not client:
        return default
    try:
        return fn(client)
    except Exception as e:
        logger.exception("yjob %s failed: %s", operation_name, e)
        raise ValueError(f"Failed to {operation_name}: {e}") from e
    finally:
        try:
            client.close()
        except Exception:
            pass


def create_inspection_job(
    app_name: str,
    job_name: str,
    cron: str,
    task_id: str,
    operator: str = DEFAULT_OPERATOR,
    desc: str = "",
    enabled: bool = True,
) -> Optional[int]:
    def do(client: Any) -> Optional[int]:
        from yjob_client import (
            BeanJobConfig,
            DistType,
            JobPriority,
            RetryConfig,
            RetryPolicyType,
            ScheduleType,
        )

        params_json = json.dumps({"taskId": task_id})
        tag_list = get_inspection_service_tag_list()
        bean_config = BeanJobConfig(
            class_name=INSPECTION_JOB_CLASS_NAME,
            params=params_json,
            retry=RetryConfig(type=RetryPolicyType.NONE),
            service_tag_list=tag_list,
        )
        return client.create_job(
            app_name=app_name,
            name=job_name,
            operator=operator,
            desc=desc,
            priority=JobPriority.P0,
            schedule_type=ScheduleType.CRON,
            cron=cron,
            dist_type=DistType.NORMAL,
            bean_config=bean_config,
            stopped=not enabled,
        )

    return _with_yjob_client("create_job", do, default=None)


def create_inspection_burst_job(
    app_name: str,
    job_name: str,
    cron: str,
    task_id: str,
    operator: str = DEFAULT_OPERATOR,
    desc: str = "",
) -> Optional[int]:
    def do(client: Any) -> Optional[int]:
        from yjob_client import (
            BeanJobConfig,
            DistType,
            JobPriority,
            RetryConfig,
            RetryPolicyType,
            ScheduleType,
        )

        params_json = json.dumps({"taskId": task_id})
        tag_list = get_inspection_service_tag_list()
        bean_config = BeanJobConfig(
            class_name=INSPECTION_BURST_JOB_CLASS_NAME,
            params=params_json,
            retry=RetryConfig(type=RetryPolicyType.NONE),
            service_tag_list=tag_list,
        )
        return client.create_job(
            app_name=app_name,
            name=job_name,
            operator=operator,
            desc=desc,
            priority=JobPriority.P0,
            schedule_type=ScheduleType.CRON,
            cron=cron,
            dist_type=DistType.NORMAL,
            bean_config=bean_config,
            stopped=True,
        )

    return _with_yjob_client("create_job", do, default=None)


def create_verify_tick_job(
    app_name: str,
    job_name: str,
    cron: str = "0 */1 * * * ?",
    operator: str = DEFAULT_OPERATOR,
    desc: str = "",
    enabled: bool = True,
) -> Optional[int]:
    """创建工单 POST CHECK 全局 cron job（每分钟扫到期工单）。无 yjob 配置时返回 None。"""

    def do(client: Any) -> Optional[int]:
        from yjob_client import (
            BeanJobConfig,
            DistType,
            JobPriority,
            RetryConfig,
            RetryPolicyType,
            ScheduleType,
        )

        tag_list = get_inspection_service_tag_list()
        bean_config = BeanJobConfig(
            class_name=VERIFY_TICK_JOB_CLASS_NAME,
            params=json.dumps({}),
            retry=RetryConfig(type=RetryPolicyType.NONE),
            service_tag_list=tag_list,
        )
        return client.create_job(
            app_name=app_name,
            name=job_name,
            operator=operator,
            desc=desc,
            priority=JobPriority.P0,
            schedule_type=ScheduleType.CRON,
            cron=cron,
            dist_type=DistType.NORMAL,
            bean_config=bean_config,
            stopped=not enabled,
        )

    return _with_yjob_client("create_job", do, default=None)


def update_inspection_burst_job(
    job_id: int,
    app_name: str,
    job_name: str,
    cron: str,
    operator: str = DEFAULT_OPERATOR,
    desc: str = "",
    stopped: bool | None = None,
) -> bool:
    def do(client: Any) -> bool:
        kwargs: dict[str, Any] = dict(
            job_id=job_id,
            app_name=app_name,
            name=job_name,
            operator=operator,
            desc=desc,
            cron=cron,
        )
        if stopped is not None:
            kwargs["stopped"] = stopped
        client.update_job(**kwargs)
        return True

    return _with_yjob_client("update_job", do, default=False)


def update_inspection_job(
    job_id: int,
    app_name: str,
    job_name: str,
    cron: str,
    operator: str = DEFAULT_OPERATOR,
    desc: str = "",
    enabled: bool = True,
) -> bool:
    """更新 yjob 上已有任务（名称、cron、描述等）。"""

    def do(client: Any) -> bool:
        client.update_job(
            job_id=job_id,
            app_name=app_name,
            name=job_name,
            operator=operator,
            desc=desc,
            cron=cron,
            stopped=not enabled,
        )
        return True

    return _with_yjob_client("update_job", do, default=False)


def pause_inspection_job(job_id: int, operator: str = DEFAULT_OPERATOR) -> bool:
    """暂停 yjob 任务。"""

    def do(client: Any) -> bool:
        client.pause_job(job_id=job_id, operator=operator)
        return True

    return _with_yjob_client("pause_job", do, default=False)


def resume_inspection_job(job_id: int, operator: str = DEFAULT_OPERATOR) -> bool:
    """恢复 yjob 任务。"""

    def do(client: Any) -> bool:
        client.resume_job(job_id=job_id, operator=operator)
        return True

    return _with_yjob_client("resume_job", do, default=False)


def delete_inspection_job(job_id: int, operator: str = DEFAULT_OPERATOR) -> bool:
    def do(client: Any) -> bool:
        client.delete_job(job_id=job_id, operator=operator)
        return True

    return _with_yjob_client("delete_job", do, default=False)


def trigger_inspection_job(
    app_name: str,
    job_id: int,
    operator: str = DEFAULT_OPERATOR,
) -> bool:
    """手动触发一次 yjob 任务。"""

    def do(client: Any) -> bool:
        client.trigger(app_name=app_name, job_id=job_id, operator=operator)
        return True

    return _with_yjob_client("trigger", do, default=False)
