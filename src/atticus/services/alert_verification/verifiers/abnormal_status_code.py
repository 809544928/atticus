"""59450: P0服务异常状态码（非2xx/3xx）QPS较大

验真思路：
  原始告警通过 PromQL 从 vmcluster-ops 查询 Istio 指标，判断非 2xx/3xx 状态码的
  QPS 是否超过阈值。我们用 SLS 中的 Istio access log 做等价验证——数据源不同，
  但衡量的是同一件事。

验真步骤：
  1. 通过 alertConfigId 获取完整规则配置（阈值、region、nodeId、cronExpression）
  2. 推算回溯窗口（5m），以告警触发时间为终点向前回溯
  3. 将 nodeId 解析为 Istio _app_（k8s deployment name）
  4. SLS 查询：(response_code < 200 OR response_code >= 400) 精确过滤非 2xx/3xx
  5. 计算各状态码 QPS，取最高值与规则 warnMax/errMax（经 extract_thresholds）做三段式比较

三段式验真（宽松确认 / 严格否定 / 模糊交给 agent）：
  - CONFIRMED:     max_qps >= warn_threshold × CONFIRM_THRESHOLD_RATIO (0.7)
  - NOT_CONFIRMED: max_qps <  warn_threshold × DENY_THRESHOLD_RATIO    (0.2)
  - ERROR（模糊）: 介于两者之间，交由 agent 做进一步分析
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
    resolve_region_from_config,
    resolve_istio_app_name,
    resolve_istio_logstore,
    extract_thresholds,
    resolve_region,
)

logger = logging.getLogger(__name__)

DEFAULT_WARN_THRESHOLD = 50.0
DEFAULT_ERR_THRESHOLD = 100.0
DEFAULT_LOOKBACK_MS = 5 * 60 * 1000  # 5 minutes

CONFIRM_THRESHOLD_RATIO = 0.7
DENY_THRESHOLD_RATIO = 0.2


class AbnormalStatusCodeVerifier(Verifier):
    """Verify whether non-2xx/3xx HTTP QPS actually exceeds the threshold."""

    async def verify(
            self,
            *,
            app_name: str,
            trigger_time_ms: int,
            metadata: dict[str, Any],
    ) -> VerificationResult:
        config_id = str(metadata.get("configId") or metadata.get("alertConfigId") or "").strip()
        alert_config = await fetch_alert_config(config_id) if config_id else None

        end_time_ms = trigger_time_ms
        start_time_ms = trigger_time_ms - DEFAULT_LOOKBACK_MS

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

        warn_threshold, err_threshold = extract_thresholds(
            alert_config, default_warn=DEFAULT_WARN_THRESHOLD, default_err=DEFAULT_ERR_THRESHOLD
        )
        err_threshold = err_threshold if err_threshold is not None else DEFAULT_ERR_THRESHOLD

        # Use numeric range in the search clause to exclude 2xx/3xx at the
        # index level — accurate, no SQL sampling skew, single query.
        sql = (
            f'_app_: "{istio_app}" AND upstream_cluster: inbound AND (response_code < 200 OR response_code >= 400) '
            f"| SELECT response_code, count(*) as cnt "
            f"GROUP BY response_code ORDER BY cnt DESC LIMIT 20"
        )

        result = await sls.execute_sql(
            sql, start_time_ms, end_time_ms, region=region, logstore=logstore,
        )
        if not result.get("ok"):
            return VerificationResult(
                status=VerificationStatus.ERROR,
                summary=f"SLS 查询失败: {result.get('error', 'unknown')}",
            )

        duration_s = max((end_time_ms - start_time_ms) / 1000, 1)
        per_code_qps: dict[str, float] = {}
        total_errors = 0

        for r in result.get("rows") or []:
            code = str(r.get("response_code", "")).strip()
            cnt = int(r.get("cnt", 0))
            if cnt <= 0 or not code:
                continue
            code_qps = round(cnt / duration_s, 2)
            per_code_qps[code] = code_qps
            total_errors += cnt

        max_code = max(per_code_qps, key=per_code_qps.get,
                       default=None) if per_code_qps else None  # type: ignore[arg-type]
        max_qps = per_code_qps.get(max_code, 0.0) if max_code else 0.0

        time_range = format_time_range_beijing(start_time_ms, end_time_ms)

        confirm_line = round(warn_threshold * CONFIRM_THRESHOLD_RATIO, 2)
        deny_line = round(warn_threshold * DENY_THRESHOLD_RATIO, 2)

        evidence: dict[str, Any] = {
            "查询时间窗口": time_range,
            "异常状态码总数": total_errors,
            "WARN阈值": warn_threshold,
            "ERROR阈值": err_threshold,
            "确认线(WARN×0.7)": confirm_line,
            "否定线(WARN×0.2)": deny_line,
        }
        if per_code_qps:
            evidence["各状态码QPS"] = per_code_qps

        if max_code and max_qps >= confirm_line:
            return VerificationResult(
                status=VerificationStatus.CONFIRMED,
                summary=(
                    f"确认 http_code={max_code} QPS={max_qps}，"
                    f"达到确认线{confirm_line}（WARN阈值{warn_threshold}×0.7）"
                ),
                evidence=evidence,
            )
        elif not max_code or max_qps < deny_line:
            return VerificationResult(
                status=VerificationStatus.NOT_CONFIRMED,
                summary=(
                    f"各异常状态码QPS均低于否定线{deny_line}（WARN阈值{warn_threshold}×0.2）"
                    f"（最高: {max_code}={max_qps}），Istio access log 未确认告警条件成立"
                    if max_code
                    else f"未发现异常状态码请求，Istio access log 未确认告警条件成立"
                ),
                evidence=evidence,
            )
        else:
            return VerificationResult(
                status=VerificationStatus.ERROR,
                summary=(
                    f"http_code={max_code} QPS={max_qps} 处于模糊区间"
                    f"（否定线{deny_line} ~ 确认线{confirm_line}），交由 agent 分析"
                ),
                evidence=evidence,
            )

