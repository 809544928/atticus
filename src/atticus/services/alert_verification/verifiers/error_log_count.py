"""58687: 服务每分钟ERROR日志数量较多

验真思路：
  原始告警通过 PromQL 对 errorlog 计数器做 increase，并按 workload/error_code
  分组后与阈值比较。验真阶段查询挂载服务自己的应用日志，统计 ERROR 日志总量做快速确定性判断。

验真步骤：
  1. 通过 alertConfigId 获取完整规则（阈值、region、nodeId、query）
  2. 使用固定回溯窗口 5 分钟（与本规则约定保持一致）
  3. 通过 nodeId 解析服务日志 logstore，在服务日志中查询 level:ERROR
  4. 统计窗口内 ERROR 日志总数，按回溯窗口与 PromQL 原始窗口比例折算阈值

三段式验真（宽松确认 / 严格否定 / 模糊交给 agent）：
  折算公式：scaled_warn = 规则 WARN 阈值 × (5min / PromQL 窗口)
  - CONFIRMED:     错误日志数 >= scaled_warn × CONFIRM_THRESHOLD_RATIO (0.7)
  - NOT_CONFIRMED: 错误日志数 <  scaled_warn × DENY_THRESHOLD_RATIO    (0.2)
  - ERROR（模糊）: 介于两者之间，交由 agent 做进一步分析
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
    extract_thresholds,
    fetch_alert_config,
    format_time_range_beijing,
    get_node_id_from_config,
    get_sls_client,
    resolve_region,
    resolve_region_from_config,
    resolve_service_logstore,
)

logger = logging.getLogger(__name__)

DEFAULT_WARN_THRESHOLD = 10.0
LOOKBACK_MS = 5 * 60 * 1000  # 固定 5 分钟（按业务约定）
DEFAULT_PROMQL_WINDOW_MS = 3 * 60 * 1000  # query 常见为 [3m]
CONFIRM_THRESHOLD_RATIO = 0.7
DENY_THRESHOLD_RATIO = 0.2


class ErrorLogCountVerifier(Verifier):
    """Verify whether ERROR log count exceeds configured threshold."""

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
        start_time_ms = trigger_time_ms - LOOKBACK_MS

        region = resolve_region_from_config(alert_config) or await resolve_region(app_name, metadata)
        if not region:
            return VerificationResult(
                status=VerificationStatus.ERROR,
                summary=f"无法解析服务 {app_name} 的 region",
            )

        node_id = get_node_id_from_config(alert_config, app_name)
        logstore = await resolve_service_logstore(node_id, region) or node_id
        sls = get_sls_client()

        configured, err_msg = sls.check_configured(region)
        if not configured:
            return VerificationResult(status=VerificationStatus.ERROR, summary=err_msg)

        warn_threshold, _ = extract_thresholds(
            alert_config, default_warn=DEFAULT_WARN_THRESHOLD, default_err=None
        )
        promql_window_ms = _extract_promql_window_ms(alert_config)
        scaled_warn = round(warn_threshold * (LOOKBACK_MS / max(promql_window_ms, 1)), 2)
        confirm_threshold = round(scaled_warn * CONFIRM_THRESHOLD_RATIO, 2)
        deny_threshold = round(scaled_warn * DENY_THRESHOLD_RATIO, 2)

        # 使用服务自身日志口径，只看 ERROR 日志总量。
        sql = (
            "level:ERROR "
            "| SELECT count(*) as cnt"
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
        total_errors = int(rows[0].get("cnt", 0)) if rows else 0
        sample_result = await sls.query_logs(
            "level:ERROR", start_time_ms, end_time_ms, limit=3, reverse=True,
            region=region, logstore=logstore,
        )
        sample_logs = []
        for item in (sample_result.get("logs") or [])[:3]:
            sample_logs.append({
                "time": item.get("__time__"),
                "level": item.get("level") or item.get("error_level"),
                "error_code": item.get("error_code"),
                "message": (item.get("message") or item.get("content") or "")[:200],
            })
        time_range = format_time_range_beijing(start_time_ms, end_time_ms)

        evidence: dict[str, Any] = {
            "查询时间窗口": time_range,
            "日志服务": node_id,
            "日志logstore": logstore,
            "错误日志总数": total_errors,
            "阈值原始窗口": f"{int(promql_window_ms / 60000)}m",
            "规则WARN阈值": warn_threshold,
            "折算WARN阈值(5m)": scaled_warn,
            "确认阈值(5m)": confirm_threshold,
            "否定阈值(5m)": deny_threshold,
        }
        if sample_logs:
            evidence["代表性ERROR日志"] = sample_logs

        if total_errors >= confirm_threshold:
            return VerificationResult(
                status=VerificationStatus.CONFIRMED,
                summary=f"确认错误日志数={total_errors}，达到确认阈值{confirm_threshold}",
                evidence=evidence,
            )
        if total_errors < deny_threshold:
            return VerificationResult(
                status=VerificationStatus.NOT_CONFIRMED,
                summary=f"错误日志数={total_errors}，低于否定阈值{deny_threshold}，未确认告警条件成立",
                evidence=evidence,
            )
        return VerificationResult(
            status=VerificationStatus.ERROR,
            summary="ERROR 日志验真结果处于确认与否定之间，跳过验真短路",
            evidence=evidence,
        )


def _extract_promql_window_ms(config: dict[str, Any] | None) -> int:
    """Extract window from query like ``increase(...[3m])``."""
    if not config:
        return DEFAULT_PROMQL_WINDOW_MS

    query_config = config.get("queryConfig")
    if not isinstance(query_config, dict):
        return DEFAULT_PROMQL_WINDOW_MS
    queries = query_config.get("queries") or []
    if not isinstance(queries, list) or not queries:
        return DEFAULT_PROMQL_WINDOW_MS

    first = queries[0] if isinstance(queries[0], dict) else {}
    q = str(first.get("query") or "")
    m = re.search(r"\[(\d+)m\]", q)
    if not m:
        return DEFAULT_PROMQL_WINDOW_MS
    return int(m.group(1)) * 60 * 1000
