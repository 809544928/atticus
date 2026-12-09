---
type: tech-doc
summary: 质量风控两阶段扫描：规则阶段流式检测 Langfuse 异常并去重排序产候选，LLM 阶段 Analyst triage+出报告；含自反馈环规避与持久化契约
sources:
- src/atticus/services/quality_risk_service.py
- src/atticus/services/quality_risk_service.py#collect_candidates()
- src/atticus/services/quality_risk_service.py#_TraceAggregator
- src/atticus/services/quality_risk_scan.py
- src/atticus/services/quality_risk_scan.py#run_quality_risk_scan()
- src/atticus/services/quality_risk_scan.py#_run_analyst_for_scan()
links:
- services/quality-risk/langfuse-metrics.md
hash: 4042a077c70add0906e449e0675c7f098bf9e6da657e361c50cb766383dcd1a1
---
# 质量风控扫描管线

## Scope

质量风控（quality_risk）的两阶段扫描：规则阶段从 Langfuse 流式拉 trace/observation/session 检测异常并产候选，LLM 阶段交由 `LangfuseAnalystAgent` 做三阶段 triage + 深挖 + 出报告。覆盖异常判定规则、去重/排序/截断口径、自反馈环规避与持久化契约。不覆盖 dashboard 读侧（见 [[services/quality-risk/langfuse-metrics.md]]）。

## 两阶段流程

1. **规则阶段** `collect_candidates(start, end)` → `ScanResult`：单趟流式扫 Langfuse public API，inline triage（丢自产 trace、同 trace 多违规合并、按 session 聚合成本、黑名单、severity 截断），输出排序后的 `CaseSummary` 列表。
2. **LLM 阶段** `_run_analyst_for_scan`：一次 Analyst run 消费候选，内部 triage（`record_triage_result` 工具）、tRPC 深挖、`write_report` 出统一报告（`ticket_id == scan_id`）。

`run_quality_risk_scan(lookback_hours, end_time_back_minutes=60)` 是顶层入口：一个扫描窗口 ⇒ 一个 scan 批次 ⇒ 一份报告（或 `no_candidates`）。窗口以上海时区算后转 UTC 送 Langfuse。

## 异常类型与判定阈值

阈值从配置中心 `quality_risk_thresholds` 读，缺省见下表。`severity_score = value / threshold`（比值），`severity ≥ 2×threshold` 升 `CRITICAL`，否则 `WARNING`。

| RiskType | 数据源 | 默认阈值 | 备注 |
| --- | --- | --- | --- |
| LONG_TRACE | trace.latency | 1800s | |
| HIGH_COST_TRACE | trace.totalCost | 7 USD | |
| LONG_TOOL_CALL | SPAN observation.latency | 60s | |
| LONG_GENERATION | GENERATION observation.latency | 120s | 模型思考过久 |
| TRACE_FAILED | level=ERROR observation | — | 硬 CRITICAL（severity=2.0），整 trace 计一次 |
| HIGH_COST_SESSION | tRPC sessions.metrics totalCost | 14 USD | 独立 session 扫描 |

`max_candidates` 默认 20。

## 扫描结构与去重

`_TraceAggregator.trace_cases` 以 trace_id 为键聚合：trace 流（latency/cost）先建 case，observation 流（SPAN/GENERATION/ERROR）按 trace_id merge 进同一 case——`risk_types` 并集去重、数值型 key_metrics 取 max、severity 取 max。session 异常走 `_scan_sessions` 独立 tRPC 通路（sessions.all 取 ID 分页 → sessions.metrics 批量 50 取成本）后并入。

各扫描分页都受 `_MAX_SCAN_PAGES`（10）封顶；任一页 HTTP/异常即中断该扫描但不中断整批（降级）。

## 噪声与自反馈环规避

- **自产 trace 排除**：带 `quality_risk` tag 的 trace（Analyst 自己的 run）在 trace 扫描里直接丢；observation 扫描因 API 不暴露 tag，先 `_fetch_self_trace_ids` 预取这批 trace_id 作 `exclude_trace_ids`。这是防止扫描产生反馈环的关键。
- **429/限流错误剔除**：statusMessage 含 `429`/`rate limit`/`too many tokens` 的 ERROR observation 不计 TRACE_FAILED——这些是 provider 侧瞬时限流（已被自动 fallback 兜底），无诊断价值且会在配额耗尽时刷屏。
- **session 环境过滤**：排除 `langfuse-prompt-experiment` / `langfuse-llm-as-a-judge` / `langfuse-evaluation` / `sdk-experiment` 环境。

## 排序、黑名单与截断

候选先过 `agent_name_blacklist` / `user_id_blacklist`，再排序：CRITICAL 优先，同级按 severity_score 降序。超过 `max_candidates` 截断，记 `dropped_by_cap`。

## 持久化契约

一个 scan 写一条 `request_logs`（`source=quality_risk`、`ticket_id=scan_id`，metadata 带 scan 统计/候选/解析后 triage）+ 一份 `reports`（`report_type=quality_risk`、同 `ticket_id`，由 agent 的 `write_report` 写）。成功与否以「是否存在已保存报告」判定 `COMPLETED`/`FAILED`。triage 从 LangGraph 最终消息里找 `record_triage_result` 工具调用解析；agent 从未调用它本身即协议违规（记 None 并告警）。报告 metadata 被镜像写一份，使前端无需 cross-join request_logs 即可渲染批次视图。
