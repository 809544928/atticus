---
name: log-analysis
description: >
  漏斗式日志分析：先统计（error_trend + error_classify 并行），
  再搜索（cluster → sample），最后追踪（trace_id / request_id）。
  从宏观趋势逐步聚焦到单条请求。
  支持 Istio sidecar access log 结构化分析（错误分布、延迟百分位、流量查询）。
---

# 日志分析

通过漏斗式方法使用日志工具链：统计 → 搜索 → 追踪，从宏观趋势逐步聚焦到具体错误。

## 何时使用

- 需要了解服务的**错误趋势、错误分布**或日志中的异常模式；
- 需要查找**具体的错误日志内容**或定位特定类型的异常；
- 拥有 `trace_id` 或 `request_id`，需要追踪单个请求的完整链路日志；
- APM 指标显示错误率升高，需要通过日志确认具体错误内容。

> 如果问题仅涉及性能指标（QPS/延迟/SLA）而不涉及日志内容，本 skill 不适用。

---

## 核心规则（必须遵守）

1. **阶段间串行、阶段内可并行**
   先完成统计阶段（步骤 1-2），再进入搜索阶段（步骤 3），最后追踪（步骤 4）。同一阶段内的多个调用可以并行发起（如 error_trend 和 error_classify 同时调用）。

2. **cluster 先于 sample**
   使用 `log_search` 时，先用 `mode="cluster"` 看 top pattern，再用 `mode="sample"` 获取原始日志。

3. **查询语法**
   推荐使用全文检索或布尔语法（如 `timeout AND connection`、`"connection refused"`）。SLS 也支持 `field:value` 过滤（如 `level:ERROR`、`pod:xxx`），可以在需要精确过滤时使用。

4. **用 `*` 做通配统计**
   `log_stats` 的 `query` 参数用 `*` 表示不过滤，适合第一次概览。

---

## 步骤 1：错误趋势概览

了解错误量随时间的变化，定位异常的起始时间点。

```text
log_stats(
    analysis_type="error_trend",
    app_name=..., start_time_ms=..., end_time_ms=...,
    query="*",
    bucket_seconds=60
)
```

返回结果中包含自动计算的 `summary` 字段：
- `total_errors` / `min` / `max` / `avg`：基础统计
- `peak_bucket`：错误最多的时间桶
- `trend`：趋势方向（`rising` / `falling` / `stable`），基于前 1/3 和后 1/3 桶的均值对比
- `spikes`：突变点列表，基于滑动窗口检测（某桶 count 超过前 3 个桶均值的 2 倍）

**直接读 `summary` 即可获得趋势结论，无需手动计算桶数据。**

如需与历史同时段对比，传入 `compare_periods` 参数：

```text
log_stats(
    analysis_type="error_trend",
    app_name=..., start_time_ms=..., end_time_ms=...,
    query="*",
    bucket_seconds=60,
    compare_periods=["yesterday"]
)
```

- `compare_periods` 支持 `"yesterday"`（昨天同时段）和 `"last_week"`（上周同时段），可同时传两个
- 对比结果在 `comparisons` 字段中，包含对比时段的 summary 和变化率（`diff`）
- 默认不对比，仅在需要判断"是否比平时恶化"时使用

> 如果时间跨度较大（>6h），适当增大 `bucket_seconds`（如 300）

---

## 步骤 2：错误分类

了解错误的组成结构。**可与步骤 1 并行调用。**

```text
log_stats(
    analysis_type="error_classify",
    app_name=..., start_time_ms=..., end_time_ms=...,
    query="*",
    group_by="content:errorCode",
    top_n=20
)
```

**`group_by` 选择指引**：
- `error_classify` 自动过滤 `level:ERROR`，因此 `group_by="level"` **几乎无用**（结果只有一行 `ERROR: N`）
- 推荐使用 `content:字段名` 从日志内容中提取分类维度（如 `content:errorCode`、`content:errorType`）
- 如果知道 logstore 有独立字段（如 Standard logstore 的 `error_code`），可以直接用字段名

> **`content:field` 的提取限制**：只能匹配 `field=value` 格式（如 `errorCode=TIMEOUT`），JSON 格式的 `"errorCode": "TIMEOUT"` 无法提取。如果服务使用 JSON 结构化日志，建议直接用步骤 3 的 `log_search(mode="cluster")` 做模式聚类。

> **注意 `unmatched` 字段**：当 content:field 提取失败率高时，返回中会包含 `unmatched_patterns`（未匹配日志的聚类模式）和 `unmatched_samples`（原始样本）。这些字段非常重要——Java 异常堆栈等非 key=value 格式的错误通常出现在这里，不要忽略。

---

## 步骤 3：搜索错误日志

根据统计阶段的发现，有针对性地搜索日志内容。

**先看聚类（全貌）**：
```text
log_search(
    mode="cluster",
    query="level:ERROR",
    app_name=..., start_time_ms=..., end_time_ms=...,
    top_n=10
)
```

cluster 模式返回 top pattern **及其样本日志**，既能看到模式分布，又能看到具体内容。

**再看样本（细节）**：
```text
log_search(
    mode="sample",
    query="具体的错误关键词",
    app_name=..., start_time_ms=..., end_time_ms=...,
    limit=20
)
```

从 cluster 结果中提取关键词（如异常类名、错误消息片段），用于 sample 查询。
sample 返回的原始日志包含完整的堆栈信息和上下文。

---

## 步骤 4：请求链路追踪（可选）

当从日志样本中获取到 `trace_id` 或 `request_id` 时，追踪该请求的完整日志链路。

```text
log_trace(
    trace_id="从日志样本中提取的 trace_id",
    app_name=..., start_time_ms=..., end_time_ms=...,
    anchor_time_ms=该条日志的时间戳,
    context_before=10,
    context_after=10
)
```

- `anchor_time_ms` 设为该条日志的时间戳，可以获取前后时间窗口的上下文日志
- 如果有 `request_id` 而非 `trace_id`，使用 `request_id` 参数（两者都传时只用 `trace_id`）
- context 查询的上下文仍限定在同一 trace/request 范围内，不是该时间点的所有日志

---

## 步骤 5：形成发现

汇总分析结果：
- 错误趋势：何时开始、是否持续、量级变化
- 主要错误类型：top N 的错误模式及占比
- 代表性错误内容：具体的异常类、错误消息、堆栈关键行
- 请求链路（如有）：单个请求在各阶段的表现

---

## 从 APM 异常切入日志分析

当 APM 指标分析发现错误率或异常后，按以下方式衔接日志分析：

1. **时间窗口**：以 APM 异常的起止时间为基准，**向前扩展 5 分钟**作为日志查询的 `start_time_ms`，`end_time_ms` 保持不变。APM 指标按时间桶聚合（通常 1～5 分钟），实际 trace/日志的时间戳可能落在桶边界之前，精确匹配桶边界会漏掉触发事件。如果首次查询未找到相关日志，再向前扩展至 10 分钟
2. **Pod 过滤**：如果 APM 定位到了异常 Pod，在日志 query 中加入 Pod 名做全文过滤（如 `pod-xxx-abc AND ERROR`）。不同 logstore 中 Pod 名所在的字段可能不同（`hostname`、`pod_name` 等），全文检索是最通用的方式
3. **错误类型对应**：
   - APM 错误率异常 → `log_stats(analysis_type="error_trend")` 确认错误量趋势
   - APM 延迟异常 → `log_search(query="timeout OR slow")` 查找超时相关日志
   - APM 下游错误 → `log_search(query="downstream OR connection refused")` 查找依赖故障日志

---

## Istio Sidecar 日志查询（`istio_access_log` 工具）

当排查以下场景时，使用 **`istio_access_log`** 工具查询 Istio sidecar access log：

**何时查 Istio**：
- 服务间调用出现 **503/502/504** 等网关类错误（非业务逻辑错误）
- 拓扑分析显示 trace source 为 `istio`
- 出现 **upstream connect error**、**connection reset**、**no healthy upstream** 等网络层错误
- 怀疑 **服务网格（mesh）层**问题：mTLS 握手失败、熔断触发、限流生效、路由规则异常
- 服务发现/负载均衡异常：请求持续打到不健康的 Pod
- 需要按 HTTP 状态码、请求路径、调用方维度做精确聚合分析

**关键区别**：Istio access log 是**结构化的访问日志**，与应用日志完全不同。每条记录包含 `response_code`、`duration`、`path`、`downstream_cluster`（调用方）、`upstream_cluster`、`trace_id` 等字段，适合做精确的 SQL 聚合分析而非全文检索。

**`region` 自动解析**：工具会通过 `app_name` 查询 AppCenter 自动获取目标服务所在的 region（与应用日志工具使用相同的 region）。通常不需要手动传 `region`。

### 分析模式

**1. 错误概览**（推荐首先使用）：
```text
istio_access_log(
    analysis_type="error_overview",
    app_name="java-yqg-risk-internal-api-offline",
    start_time_ms=..., end_time_ms=...
)
```
返回：总请求量、错误率、按 response_code 分布、按 path 分布、按 downstream_cluster（调用方）分布。

**2. 延迟分析**：
```text
istio_access_log(
    analysis_type="latency_analysis",
    app_name="java-yqg-risk-internal-api-offline",
    start_time_ms=..., end_time_ms=...
)
```
返回：按 path 和 downstream_cluster 维度的 p50/p90/p99/max 延迟。

**3. 流量查询**（原始日志）：
```text
istio_access_log(
    analysis_type="traffic_query",
    app_name="java-yqg-risk-internal-api-offline",
    response_code=503,
    start_time_ms=..., end_time_ms=...,
    limit=20
)
```
返回：匹配条件的原始 access log 条目（包含 trace_id 可关联追踪）。

**可选过滤参数**：
- `response_code`：按**单个精确** HTTP 状态码过滤，如 `503`、`502`、`500`（不支持 `5*` 之类的通配符）。想看整体 5xx 分布时不用传，直接用 `error_overview` 即可；确定要下钻某个码时再用它配合 `traffic_query`
- `path`：按请求路径过滤
- `downstream_cluster`：按调用方服务过滤（格式：`service-name.namespace`）

> **典型工作流**：先用 `error_overview` 看错误全貌（自动按 response_code 聚合分布）→ 发现某个 path、downstream 或状态码错误集中 → 用 `traffic_query` 加 `response_code` / `path` 过滤查看具体日志 → 提取 `trace_id` 结合应用日志 `log_trace` 做端到端追踪。

---

## 注意事项

- `log_stats` 和 `log_search` 是独立的工具，stats 做统计聚合，search 做内容检索，不要混淆。
- `log_search(mode="cluster")` 和 `log_stats(analysis_type="pattern_detect")` 都做日志聚类。区别：cluster 返回模式 + 样本日志，pattern_detect 只返回模式。**一般优先用 cluster**（信息更完整），pattern_detect 适用于只需要快速看 top 模式、不需要样本的场景。
- sample 模式最多返回 **50 条**日志（即使传更大的 limit 也会被截断），cluster 和 pattern_detect 基于最多 **1000 条**日志采样做聚类。如果日志量远超此数，结果是基于采样的。
- `log_trace` 最多返回 **200 条**日志。如果链路很长，建议缩小时间范围或结合 `anchor_time_ms` 查看关键片段。
- 如果时间范围很长（>24h），搜索结果可能非常大；优先缩小 query 范围或使用 cluster 模式。
- `log_trace` 适合追踪单个请求，不适合大范围分析；仅在确定了可疑 trace_id 后使用。
