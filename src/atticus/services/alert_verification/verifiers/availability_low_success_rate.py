"""通用服务请求成功率低验真（SLA / AVAILABILITY）。

验真思路：
  这类规则本质上是在固定时间窗口内判断服务请求成功率是否低于阈值。
  验真阶段使用 Istio access log 直接统计总请求数与成功请求数，计算成功率，
  再与规则中的 warnMin / errMin 对比。

验真步骤：
  1. 通过 alertConfigId 获取完整规则配置（阈值、region、nodeId、timeWindow）
  2. 以告警触发时间为终点，按 templateRule.timeWindow 回溯查询窗口
  3. 将 nodeId 解析为 Istio 日志中的 _app_
  4. 在 Istio logstore 统计成功请求数（2xx/3xx）和总请求数，计算成功率

三段式验真（宽松确认 / 严格否定 / 模糊交给 agent）：
  - CONFIRMED:     成功率 <= warnMin + CONFIRM_RATE_BUFFER (1.0)
                   例如 warnMin=95 → 成功率 ≤ 96% 即确认
  - NOT_CONFIRMED: 成功率 >= warnMin + DENY_RATE_BUFFER   (3.0)
                   例如 warnMin=95 → 成功率 ≥ 98% 才否定
  - ERROR（模糊）: 介于两者之间（96% ~ 98%），交由 agent 做进一步分析

  注：若存在 errMin，errMin + CONFIRM_RATE_BUFFER 优先用于 CONFIRMED 判断。
"""

from __future__ import annotations

import logging
import re
from typing import Any

from atticus.services.alert_verification.base import (
    VerificationResult,
    VerificationStatus,
    Verifier,
)
from atticus.services.alert_verification.helpers import (
    extract_min_thresholds,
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

DEFAULT_WARN_MIN = 95.0
DEFAULT_TIME_WINDOW_MS = 3 * 60 * 1000
CONFIRM_RATE_BUFFER = 1.0
DENY_RATE_BUFFER = 3.0


class AvailabilityLowSuccessRateVerifier(Verifier):
    """Verify whether service success rate is below configured min threshold."""

    async def verify(
        self,
        *,
        app_name: str,
        trigger_time_ms: int,
        metadata: dict[str, Any],
    ) -> VerificationResult:
        config_id = str(metadata.get("configId") or metadata.get("alertConfigId") or "").strip()
        alert_config = await fetch_alert_config(config_id) if config_id else None

        time_window_ms = _extract_time_window_ms(alert_config)
        end_time_ms = trigger_time_ms
        start_time_ms = trigger_time_ms - time_window_ms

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

        warn_min, err_min = extract_min_thresholds(
            alert_config, default_warn=DEFAULT_WARN_MIN, default_err=None
        )

        sql = (
            f'_app_: "{istio_app}" AND upstream_cluster: inbound | SELECT '
            "sum(case when response_code >= 200 AND response_code < 400 then 1 else 0 end) as success_cnt, "
            "count(*) as total_cnt"
        )
        result = await sls.execute_sql(
            sql, start_time_ms, end_time_ms, region=region, logstore=logstore,
        )
        if not result.get("ok"):
            return VerificationResult(
                status=VerificationStatus.ERROR,
                summary=f"SLS 查询失败: {result.get('error', 'unknown')}",
            )

        rows = result.get("rows") or []
        row = rows[0] if rows else {}
        success_cnt = int(row.get("success_cnt", 0) or 0)
        total_cnt = int(row.get("total_cnt", 0) or 0)
        success_rate = round((success_cnt / total_cnt) * 100, 2) if total_cnt > 0 else 100.0

        evidence: dict[str, Any] = {
            "查询时间窗口": format_time_range_beijing(start_time_ms, end_time_ms),
            "总请求数": total_cnt,
            "成功请求数": success_cnt,
            "成功率": f"{success_rate}%",
            "WARN阈值下限": warn_min,
            "WARN确认上限": min(100.0, round(warn_min + CONFIRM_RATE_BUFFER, 2)),
            "WARN否定下限": min(100.0, round(warn_min + DENY_RATE_BUFFER, 2)),
        }
        if err_min is not None:
            evidence["ERROR阈值下限"] = err_min
            evidence["ERROR确认上限"] = min(100.0, round(err_min + CONFIRM_RATE_BUFFER, 2))

        warn_confirm_max = min(100.0, round(warn_min + CONFIRM_RATE_BUFFER, 2))
        warn_deny_min = min(100.0, round(warn_min + DENY_RATE_BUFFER, 2))
        err_confirm_max = min(100.0, round(err_min + CONFIRM_RATE_BUFFER, 2)) if err_min is not None else None

        if err_confirm_max is not None and success_rate <= err_confirm_max:
            return VerificationResult(
                status=VerificationStatus.CONFIRMED,
                summary=f"确认成功率={success_rate}%，达到ERROR确认上限{err_confirm_max}",
                evidence=evidence,
            )
        if success_rate <= warn_confirm_max:
            return VerificationResult(
                status=VerificationStatus.CONFIRMED,
                summary=f"确认成功率={success_rate}%，达到WARN确认上限{warn_confirm_max}",
                evidence=evidence,
            )
        if success_rate >= warn_deny_min:
            return VerificationResult(
                status=VerificationStatus.NOT_CONFIRMED,
                summary=f"成功率={success_rate}%，高于WARN否定下限{warn_deny_min}，未确认告警条件成立",
                evidence=evidence,
            )
        return VerificationResult(
            status=VerificationStatus.ERROR,
            summary="成功率验真结果处于确认与否定之间，跳过验真短路",
            evidence=evidence,
        )


def _extract_time_window_ms(config: dict[str, Any] | None) -> int:
    """Extract timeWindow like ``2m`` / ``3m`` from templateRule."""
    if not config:
        return DEFAULT_TIME_WINDOW_MS

    query_config = config.get("queryConfig")
    if not isinstance(query_config, dict):
        return DEFAULT_TIME_WINDOW_MS

    template_rule = query_config.get("templateRule")
    if not isinstance(template_rule, dict):
        return DEFAULT_TIME_WINDOW_MS

    raw = str(template_rule.get("timeWindow") or "").strip()
    match = re.fullmatch(r"(\d+)m", raw)
    if not match:
        return DEFAULT_TIME_WINDOW_MS
    return int(match.group(1)) * 60 * 1000
