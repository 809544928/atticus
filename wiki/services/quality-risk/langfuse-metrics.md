---
type: tech-doc
summary: Langfuse 可观测性数据流：trace 采集落 InfluxDB、dashboard 实时指标 REST 代理、质量看板 Influx 读侧的口径/降级/delta 语义
sources:
- src/atticus/services/langfuse_trace_collector.py
- src/atticus/services/langfuse_trace_collector.py#collect_window()
- src/atticus/services/langfuse_metrics_service.py
- src/atticus/services/langfuse_metrics_service.py#get_langfuse_metrics()
- src/atticus/services/langfuse_quality_read_service.py
links:
- executor/langfuse-trace-collect.md
- services/quality-risk/scan-pipeline.md
hash: 333e767e44fe89f61543f834bc0685797cdf0a34f66916e788e81158e40e3271
---
# Langfuse 指标采集与读取

## Scope

围绕 Langfuse 的可观测性数据流的两条独立链路：(1) trace 采集落 InfluxDB（`langfuse_trace_collector`），(2) dashboard 读侧——直接代理 Langfuse REST 的实时指标（`langfuse_metrics_service`）与从 Influx 读聚合的质量分析看板（`langfuse_quality_read_service`）。三者口径与降级策略各异。与扫描产候选的规则阶段（[[services/quality-risk/scan-pipeline.md]]）共享异常阈值定义。

## Trace 采集落 Influx（`collect_window`）

由 Yjob handler 控制频率、传入回看窗口。每窗口：

1. 先 `_fetch_failed_trace_ids`：扫 `level=ERROR` observation 收集其 traceId 作为「失败」信号（trace payload 本身无顶层 level 字段）。同样剔除 429/限流错误。
2. 分页拉 traces（`_PAGE_LIMIT=100`，封顶 `_MAX_TRACE_PAGES=50` 即 5000 trace/run），每条转一个 InfluxPoint 经 `metrics.langfuse_traces.emit` 写入（fire-and-forget 入队，不阻塞）。

每条 trace 计算 `is_failed`（在失败集内）、`is_high_cost`、`is_long_trace`，阈值复用 quality_risk 配置（`trace_cost_usd` / `trace_duration_s`），保证「异常」定义跨产品一致。该函数 **永不抛异常**，错误反映在 `CollectResult` 计数里。

### 已知口径限制

- `source` 从 `trace.tags` 匹配 `KNOWN_SOURCES` 推断（`BaseAgent._build_config` 在建 trace 时注入 `context["source"]` 到 tags），无源 tag 落 `unknown`。
- trace 级无 model 信息，写 `unknown`。
- `is_failed` 依赖「该 trace 下任一 ERROR observation」；早期崩溃（首个 observation 前）未发 ERROR 的失败会被漏计。

## 实时指标代理（`get_langfuse_metrics`）

dashboard 直连 Langfuse REST（Basic Auth = public/secret key），进程内 5min TTL 缓存（按 start/end 区间为 key）。并发拉两路：`/api/public/metrics`（trace 平均延迟，v1 Metrics API；404 静默降级）与 `/api/public/metrics/daily`（按日 token/cost/model 分布）。`_aggregate_daily_metrics` 汇总为总 trace/token/cost + 按 token 降序的 model_distribution。任一路失败返回 None，不拖垮整体。

## 质量看板读侧（`langfuse_quality_read_service`）

从 InfluxDB 读两个 measurement 的聚合，复用 `influx_adoption_service` 的同一 HTTP 数据源（读路径无需额外 auth）：

- `langfuse_traces`（采集链路写入）→ `get_kpis_with_prev`：失败率、延迟、成本。
- `atticus_agent_error`（`infra.metrics.agent_error` 发的代码侧失败）→ `get_agent_errors_with_prev`：总数 + 按 `error_class` / `source` 拆分。

**delta 语义**：failure_rate / latency / cost / error_total「越高越差」，delta>0 即回归；trace_count「越高越好」，UI 据此解读符号。所有值 JSON-safe（缺失/非法置 None），InfluxDB 不可用时返回空 payload 也能渲染——读侧从不抛异常。retention policy 从 `influx_write_config.rp` 解析，缺省 `one_month`。
