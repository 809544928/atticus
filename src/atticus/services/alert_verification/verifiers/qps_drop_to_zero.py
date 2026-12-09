"""通用服务 QPS 跌为 0 / 骤跌为 0 验真。

验真思路：
  只验证「当前是否真的没流量」，不再查前置基线窗口。
  前置基线的判断（之前是否有流量、是否骤跌）留给 agent 做更全面的分析。

验真步骤：
  1. 通过 alertConfigId 获取完整规则（region、nodeId）
  2. 将 nodeId 解析为 Istio _app_
  3. 查询当前 1 分钟入站请求数

三段式验真（宽松确认 / 严格否定 / 模糊交给 agent）：
  - CONFIRMED:     当前 1 分钟请求数 <= CONFIRM_MAX_REQUESTS (1)，确实没流量
  - NOT_CONFIRMED: 当前 1 分钟请求数 >= DENY_MIN_REQUESTS (10)，明确有流量未跌零
  - ERROR（模糊）: 介于两者之间（2~9 个请求），交由 agent 分析
"""

from __future__ import annotations

import logging
from typing import Any

from atticus.services.alert_verification.base import (
    VerificationResult,
    VerificationStatus,
    Verifier,
)
from atticus.services.alert_verification.helpers import (
    fetch_alert_config,
    format_time_range_beijing,
    get_node_id_from_config,
    get_sls_client,
    resolve_istio_app_name,
    resolve_istio_logstore,
    resolve_region,
    resolve_region_from_config,
)

logger = logging.getLogger(__name__)

CURRENT_WINDOW_MS = 60 * 1000
CONFIRM_MAX_REQUESTS = 1
DENY_MIN_REQUESTS = 10


class QpsDropToZeroVerifier(Verifier):
    async def verify(
        self,
        *,
        app_name: str,
        trigger_time_ms: int,
        metadata: dict[str, Any],
    ) -> VerificationResult:
        config_id = str(metadata.get("configId") or metadata.get("alertConfigId") or "").strip()
        alert_config = await fetch_alert_config(config_id) if config_id else None

        region = resolve_region_from_config(alert_config) or await resolve_region(app_name, metadata)
        if not region:
            return VerificationResult(
                status=VerificationStatus.ERROR,
                summary=f"无法解析服务 {app_name} 的 region",
            )

        node_id = get_node_id_from_config(alert_config, app_name)
        istio_app = await resolve_istio_app_name(node_id)
        logstore = resolve_istio_logstore()
        sls = get_sls_client()

        configured, err_msg = sls.check_configured(region)
        if not configured:
            return VerificationResult(status=VerificationStatus.ERROR, summary=err_msg)

        start_time_ms = trigger_time_ms - CURRENT_WINDOW_MS
        current_count, count_error = await _count_requests(
            sls,
            istio_app=istio_app,
            start_time_ms=start_time_ms,
            end_time_ms=trigger_time_ms,
            region=region,
            logstore=logstore,
        )
        if count_error is not None:
            return VerificationResult(
                status=VerificationStatus.ERROR,
                summary=f"入站请求数查询失败，无法验真: {count_error}",
                evidence={
                    "查询时间窗口": format_time_range_beijing(start_time_ms, trigger_time_ms),
                    "说明": "查询异常与真实零流量已区分，请交由 agent 或人工排查",
                },
            )
        current_qps = round(current_count / 60, 2)

        evidence: dict[str, Any] = {
            "查询时间窗口": format_time_range_beijing(start_time_ms, trigger_time_ms),
            "当前1分钟入站请求数": current_count,
            "当前QPS": current_qps,
            "确认上限(请求数)": CONFIRM_MAX_REQUESTS,
            "否定下限(请求数)": DENY_MIN_REQUESTS,
        }

        if current_count <= CONFIRM_MAX_REQUESTS:
            return VerificationResult(
                status=VerificationStatus.CONFIRMED,
                summary=f"确认当前1分钟入站请求数={current_count}（QPS={current_qps}），QPS已跌至近零",
                evidence=evidence,
            )
        if current_count >= DENY_MIN_REQUESTS:
            return VerificationResult(
                status=VerificationStatus.NOT_CONFIRMED,
                summary=f"当前1分钟入站请求数={current_count}（QPS={current_qps}），QPS未跌零",
                evidence=evidence,
            )
        return VerificationResult(
            status=VerificationStatus.ERROR,
            summary=f"当前1分钟入站请求数={current_count}（QPS={current_qps}），处于模糊区间，交由 agent 分析",
            evidence=evidence,
        )


async def _count_requests(
    sls: Any,
    *,
    istio_app: str,
    start_time_ms: int,
    end_time_ms: int,
    region: str,
    logstore: str,
) -> tuple[int, str | None]:
    """Returns (count, error_message). error_message is set when SLS query fails."""
    result = await sls.execute_sql(
        f'_app_: "{istio_app}" AND upstream_cluster: inbound | SELECT count(*) as cnt',
        start_time_ms,
        end_time_ms,
        region=region,
        logstore=logstore,
    )
    if not result.get("ok"):
        return 0, str(result.get("error") or "unknown")
    rows = result.get("rows") or []
    cnt = int(rows[0].get("cnt", 0) or 0) if rows else 0
    return cnt, None
