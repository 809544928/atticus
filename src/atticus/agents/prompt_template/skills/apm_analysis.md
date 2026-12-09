---
name: apm-analysis
description: >
  系统化使用 APM 工具链分析服务性能问题。先用 apm_overview 获取全景，
  再根据异常类型（延迟/错误率/SLA）选择对应的深挖路径，最终定位到 Pod 级别。
---

# APM 指标分析

利用 APM 工具链，从全局概览到 Pod 级细节，系统化地分析服务性能问题。

## 何时使用

- 需要排查服务的**延迟、错误率、SLA** 等性能指标异常；
- 需要从全局指标定位到**具体 Pod** 的资源/JVM 问题；
- 需要判断性能异常与**变更事件**之间的关联。

> 如果问题仅涉及日志内容分析（不涉及 APM 指标），本 skill 不适用。

---

## 核心规则（必须遵守）

1. **先全景后细节**
   始终先用 `apm_overview` 获取概览，不要跳过直接调用底层指标接口。

2. **让数据驱动深挖方向**
   综合分析 `apm_overview` 返回的 `key_metrics` 摘要（趋势/突刺/变化幅度）和 `anomalies` 字段决定下一步。如果摘要已能定性问题（如"upstream_error_qps 趋势 rising +120% 且有突刺，downstream_error_qps 稳定"），可直接跳到步骤 4（变更关联）或步骤 5（形成发现），无需进入步骤 2。但注意 `anomalies` 为空不等于没问题（详见路径 D）。

3. **并行调用无依赖的查询**
   例如 `apm_rank_pods(scope="runtime")` 和 `apm_rank_pods(scope="jvm")` 可以并行发起。

4. **每个结论都引用具体数值**
   "P99 延迟从 50ms 升至 320ms（14:32 开始）" 而非 "延迟变高了"。

---

## 步骤 1：获取全景概览

调用 `apm_overview`，一次性获取：
- `overview` — 时间窗口内的**均值概览**（QPS、延迟、错误率、GC、CPU、内存），反映整体水位
- `key_metrics` — 5 个核心指标的**统计摘要**（latency_p99_ms、qps、sla、upstream_error_qps、downstream_error_qps），每个包含 min/max/avg/latest、趋势方向（rising/falling/stable）、变化百分比、突刺检测。其中 `sla` 还包含 SLO 目标值和违规时间段（如有）
- `change_events` — 时间窗口内的变更事件
- `anomalies` — 自动异常检测结果（含 SLO breach 检测）

> overview 是窗口内的聚合均值，key_metrics 是各指标的完整统计摘要（含趋势和突刺）。两者互补：overview 看"整体水位"，key_metrics 看"动态变化"。sla 中的 `slo_violations` 列出了 SLA 跌破 SLO 目标的所有时间段（含起止时间、最低值、持续时长），可直接用于判断 SLA 达标情况。

```text
apm_overview(
    start_time_ms=..., end_time_ms=..., app_name=...
)
```

检查返回结果中的 `key_metrics` 摘要和 `anomalies` 数组，决定下一步。

> **下一步指引**：
> - key_metrics 摘要已能定性（趋势/突刺/上下游错误方向清晰）→ 直接进入步骤 4 或步骤 5
> - anomalies 非空但需要看原始时序细节（如精确拐点时间、QPS 与延迟的精确相关性）→ 进入步骤 2
> - anomalies 为空但用户报告了问题，且 key_metrics 摘要中 trend 均为 stable → 进入步骤 2 路径 D 查看原始数据
> - change_events 中有可疑变更且存在异常 → 进入步骤 4 做变更关联

---

## 步骤 2：查看原始时序细节（按需）

> 仅当步骤 1 的统计摘要不足以定性时才进入。调用 `apm_query_golden_metrics` 获取原始数据点，用于精确判断拐点时间、波形特征等细节。

### 路径 A：延迟异常（latency_high）

1. 查看时序拐点：
   ```text
   apm_query_golden_metrics(series=["latency_p99_ms", "qps"], ...)
   ```
   判断：延迟升高是**全量**变慢还是**长尾**恶化？是否伴随 QPS 变化？

2. 查看是否某些 Pod 延迟特别高：
   ```text
   apm_rank_pods(scope="runtime", order_by="cpuUsage", order="desc", ...)
   ```

### 路径 B：错误率异常（error_rate_high）

1. 先看步骤 1 的 key_metrics 中 `upstream_error_qps`（上游方向错误 QPS）和 `downstream_error_qps`（下游方向错误 QPS）的摘要，判断上下游方向。
2. 如需精确时序（如需要定位错误突增的确切时间点），再调用：
   ```text
   apm_query_golden_metrics(series=["upstream_error_qps", "downstream_error_qps"], ...)
   ```
3. 如果是本服务自身错误，建议配合日志分析 skill 查看具体错误内容。

### 路径 C：SLA 违规（sla_violation / slo_breach）

1. 先看 key_metrics 中 sla 的摘要：`slo_violations` 直接列出了 SLA 跌破 SLO 的时间段（含起止时间和最低值），用于判断违规严重程度和持续时长
2. 结合 `latency_p99_ms` 和 `upstream_error_qps` 的 trend/spikes 判断 SLA 下降是由延迟还是错误率驱动
3. 如需精确时序对比，再调用：
   ```text
   apm_query_golden_metrics(series=["sla", "latency_p99_ms", "upstream_error_qps"], ...)
   ```

### 路径 D：无明显异常

`anomalies` 为空**不代表没有问题**——自动检测仅做固定阈值比较（P99 > 500ms、错误率 > 1%、SLA < 99.9%），无法捕捉"虽然没超阈值但相比平时有显著变化"的情况。如果用户报告了问题：

1. 先检查 key_metrics 摘要中的 `trend` 和 `spikes` 字段——虽然 anomalies 为空（没超硬阈值），但摘要可能显示趋势变化（如 trend=rising, change_pct=+80%）
2. 如果摘要确实全部 stable 且无 spikes，可调整阈值参数重新诊断，或用 `apm_query_golden_metrics` 获取原始时序做更细粒度的人工判断
3. 参考 `change_pct` 判断是否存在渐进式变化（百分比大但未触发 anomaly 阈值的情况）

---

## 步骤 3：Pod 级排查

当全局指标存在异常，需要定位到具体 Pod 时：

> **工具选择规则**：Java/JVM 服务 → `apm_rank_pods(scope="runtime")` 和 `apm_rank_pods(scope="jvm")` **并行调用**；Go/Python 等非 JVM 服务 → 只调 `apm_rank_pods(scope="runtime")`。

1. **运行时排序**（CPU/内存/重启）：
   ```text
   apm_rank_pods(scope="runtime", order_by="cpuUsage", order="desc", top_n=5, ...)
   ```
   关注 `cpuUsage`、`memUsage`、`restartCount` 异常高的 Pod。

2. **JVM 排序**（仅 Java 服务）：
   ```text
   apm_rank_pods(scope="jvm", order_by="gcCount", order="desc", top_n=5, ...)
   ```
   关注 `gcCount`、`gcCost`、`heapUsage` 异常高的 Pod。

**解读排名结果**（适用于 runtime 和 JVM 两种排序）：
- 返回中的 `compare` 字段是与上一个等长时段的对比值（正值表示上升，负值表示下降）。runtime 的 compare 包含 `cpu`、`mem`、`restart`、`unhealthy`；JVM 的 compare 包含 `gc_count`、`gc_cost`、`heap_usage`、`nonheap_used`
- 异常判断参考基准：CPU > 80%、内存 > 85%、restartCount > 0、gcCost 占比 > 10% 视为需要关注
- 如果某个 Pod 指标明显高于其他 Pod（如 2 倍以上），优先深挖该 Pod

3. **深挖异常 Pod**：对排名靠前的异常 Pod，获取详细时序。注意两个工具管辖不同指标，**统一使用 `metrics`（数组）参数，不要用 `metric`（单值）**：

   `apm_query_runtime_metrics` 可用指标：`cpu`、`mem`、`podNet`、`podIn`、`podOut`、`podCnt`、`cpuThrottled`、`file`
   ```text
   apm_query_runtime_metrics(pod="异常Pod名", metrics=["cpu", "mem"], ...)
   ```

   `apm_query_jvm_metrics` 可用指标：`heap`、`memPool`、`gcCount`、`gcCost`、`threads`、`classes`
   ```text
   apm_query_jvm_metrics(pod="异常Pod名", metrics=["heap", "gcCount", "threads"], ...)
   ```

   > 如果需要同时查 CPU 和 GC，必须分别调两个工具——cpu/mem 在 runtime，gcCount/gcCost 在 jvm。

---

## 步骤 4：关联变更事件

`apm_overview` 已经返回了变更事件。检查 `change_events` 中是否存在与异常时间窗口吻合的变更（不限类型——代码部署、配置变更、手动操作等都可能是触发因素）：
- 按时间**倒序**分析，优先关注最近的变更（工具返回的顺序不保证排序）
- 检查变更时间是否与指标异常起始时间吻合
- 关注 `operator`（谁操作的）、`platform`（变更来源，如 CICD/应用中心/数据库工单）和变更描述
- 代码发布事件重点关注：`deploy_result`（发布结果）、`change_detail.deployType`（部署策略）、`change_detail.isRollback`（是否回滚）、`change_detail.releaseOrders`（上线单详情，含发布分支和镜像）

- 如需更多变更细节（如变更前后对比数据、受影响的 Pod 列表、SQL 内容等），可单独调用 `apm_query_change_events` 扩大查询范围（注意传 `page_size=50` 以获取足够多的事件），或使用「变更关联分析」skill 做系统化分析

---

## 步骤 5：形成发现

汇总分析结果，每条发现必须包含：
- 具体的指标名称和数值
- 异常的起止时间
- 影响范围（全局 or 特定 Pod）
- 可能的原因（变更关联 / 资源瓶颈 / 依赖故障）

---

## 注意事项

- `apm_overview` 默认阈值：P99 > 500ms、错误率 > 1%、SLA < 99.9%。如果业务有自定义 SOP 阈值，传入覆盖。
- `apm_query_golden_metrics` 调用时**必须显式指定 `series` 参数**，只传当前需要的指标，不要依赖默认值（默认会拉全部 8 个，既慢又浪费）。如果确实需要全面评估，可以传全部 series，但应有明确理由。各 series 含义：
  - `latency_p99_ms` — P99 延迟（毫秒）
  - `qps` — 每秒请求量
  - `sla` — 服务成功率
  - `upstream_error_qps` — 本服务返回给调用方的错误 QPS（即调用方看到的错误）
  - `downstream_error_qps` — 本服务调用下游时收到的错误 QPS
  - `gc` — GC 次数（仅 JVM 服务）
  - `cpu` — CPU 使用率
  - `mem` — 内存使用率
- Pod 级查询需要先知道 Pod 名称，必须通过 rank 接口获取，不要猜测 Pod 名。
- JVM 相关工具仅对 Java/JVM 类服务有意义，对 Go/Python 等服务跳过 JVM 步骤。
- **时间桶偏移**：APM 指标按时间桶聚合（通常 1～5 分钟），实际 trace/日志的时间戳可能比所属桶的起始时间早几分钟。从 APM 异常时间点切入日志、trace 或 ClickHouse 查询时，应**向前扩展 5 分钟**，避免因桶边界对齐导致漏查。
