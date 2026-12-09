---
type: tech-doc
summary: 告警分析前的规则化预验真：verifier 注册表匹配协议、CUSTOMIZE 硬跳过、三态结果注入 prompt 与阈值提取约定
sources:
- src/atticus/services/alert_verification/core.py
- src/atticus/services/alert_verification/core.py#pre_verify_alert()
- src/atticus/services/alert_verification/registry.py
- src/atticus/services/alert_verification/registry.py#match_verifier()
- src/atticus/services/alert_verification/base.py#VerificationResult
- src/atticus/services/alert_verification/helpers.py#extract_thresholds()
links: []
hash: 16724f63a78a4e9d6f5597a9d85c2f84ec426277670342617f4385b80cb53dfb
---
# 告警预验真

## Scope

告警分析前的「验真」阶段：在把告警交给 agent 分析前，用规则化 verifier 复查告警条件当前是否仍成立，把结论作为文本块注入分析 prompt。不覆盖告警分析报告生成本身，也不覆盖工单代理（`alert_analysis_service.py` 对 yqg_alert 的读写 proxy）。

## 入口与匹配协议（`pre_verify_alert`）

1. metadata 缺 `configId` / `alertConfigId` → 跳过（返回 None，调用方按常规流程继续）。
2. `match_verifier(config_name, business_type, metadata)` 找匹配的 verifier；无匹配返回 None。
3. 命中则调 `verifier.verify(app_name, trigger_time_ms, metadata)`，记 `elapsed_ms`。verifier 内部异常被吞，统一返回 `VerificationStatus.ERROR` 的结果（验真失败不阻断分析）。

## Verifier 注册表与匹配规则（`registry.py`）

`VERIFIER_REGISTRY` 是有序 predicate → verifier 列表，`match_verifier` 顺序匹配、命中第一条即返回：

| Verifier | 匹配条件 |
| --- | --- |
| AbnormalStatusCode | config_name 含「异常状态码」且含「非2xx」/「非2」 |
| ErrorLogCount | config_name 含「ERROR日志」且含「数量较多」 |
| AvailabilityLowSuccessRate | `business_type=APM_SLA` 且（templateRule type=SLA/subType=AVAILABILITY，或 config_name 含「服务请求成功率较低」） |
| QpsDropToZero | `business_type=APM_UP_DOWN_STREAM` 且（config_name 含「QPS跌为0/骤跌为0」，或 script 含 `qps_now == 0` 与 min 阈值标识） |

**硬跳过**：`business_type` 规整大写后属 `_SKIP_BUSINESS_TYPES`（`CUSTOMIZE`）的告警一律不验真——自定义规则逻辑无法通用复查。predicate 抛异常仅告警并继续尝试下一条。

## 结果语义（`VerificationResult`）

- 三态：`CONFIRMED`（条件仍成立，icon ✅）/ `NOT_CONFIRMED`（⚠️）/ `ERROR`。`confirmed` 仅当 status 为 CONFIRMED。
- `to_prompt_block()` 把结果格式化为「【验真结果】...」文本块注入 agent query；`ERROR` 返回空串（不污染 prompt）。每个 verifier 自行决定回看窗口（依据规则的 cronExpression/timeWindow 等特征）。

## 阈值提取约定（`helpers.py`）

verifier 复查时从 alertConfig 的所有 threshold group 里取「最易触发」的阈值：

- **超上限类规则**（`extract_thresholds`）：跨 group 取 warnMax/errMax 的 **min**（最小 max 最易触发）。
- **低于下限类规则**（如成功率，`extract_min_thresholds`）：取 warnMin/errMin 的 **max**。

logstore/region/app_name 解析经 AppCenter、Rhino logstore API，并带 TTL=600s 的进程内 logstore 缓存。`fetch_alert_config`（helpers 版）走免 cookie 的 `{alert_api_base_url}/alertConfig`，区别于前端用的 `/alert-admin/alertConfig` 代理。
