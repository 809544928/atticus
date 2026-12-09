---
name: topology-analysis
description: >
  系统化使用服务拓扑工具链分析服务依赖与调用链路问题。从全景拓扑出发，逐层下钻到
  服务间接口、组件实体级别，定位上下游异常。
---

# 服务拓扑分析

用 `topology_*` 工具链（共 9 个）分析服务间调用关系与性能问题。

## 何时使用

- 排查**上下游服务**调用（QPS / 错误率 / 延迟）
- 排查**组件**调用（MySQL / Redis / MongoDB / Kafka）
- 分析单次 **Trace** 的完整链路
- 从**域名入口层**（WAF / DDoS）看用户侧感知
- 想知道某服务**有哪些已入库的指标**可供 PromQL / InfluxQL 查询

> 只看单服务自身（CPU/内存/JVM）→ 用 APM skill。
> 已知指标名要拿时序 → 直接用 `execute_datasource_query`。

## 使用规则

1. **先全景后细节**：先 `topology_subgraph` 理解拓扑，再下钻，不要跳过。
2. **无依赖并行**：同时查上游 + 下游、多个组件边可并行发请求。
3. **时间单位**：所有 `start_time_ms` / `end_time_ms` 均为 **Unix 毫秒时间戳**（13 位）。返回的时序点也都是 `{ts: <epoch_ms>, value: <number>}`。
4. **serviceId vs callerApp**：在 `iface_*` 工具里，`serviceId` = **被调用方**（暴露接口），`callerApp` = **调用方**（发起请求）。
5. **Kafka 组件必须带 `role`**（`producer` / `consumer`），否则后端报错。
6. **结论引用数值**："`A -> B` QPS=12.5 / P50=10.3ms"，不要写"调用正常"。
7. **拓扑过大用 scope 控制**：`topology_subgraph` 的 `scope` 默认只含 Service/Component；要看域名层加 `include_domain`，要全图加 `all`。`maxNodes` 默认 50，截断时返回里有 `truncated: true`。

## 工具速查

| 工具 | 用途 |
|------|------|
| `topology_subgraph` | 服务 1 跳上下游拓扑子图（起点） |
| `topology_trace` | 按 traceId 重建单次请求拓扑 |
| `topology_edge_drill_down` | 服务的上/下游邻居列表 + metrics |
| `topology_edge_iface_list` | 两服务间接口列表 + 每接口 metrics |
| `topology_edge_iface_metrics` | 单接口（或对聚合）QPS / 错误时序 |
| `topology_edge_comp_drill_down` | 服务对组件集群的总览 metrics |
| `topology_edge_comp_ent_list` | 服务访问的组件实体列表 + metrics |
| `topology_domain_metrics` | 域名 WAF / DDoS 指标（`kind=waf\|ddos`） |
| `topology_ds_metric_summary` | 列出服务已入库的指标清单 |

## 下钻路径

```mermaid
flowchart TD
    A[开始] -->|有 traceId| T[topology_trace]
    A -->|用户侧慢/入口异常| D[topology_domain_metrics]
    A -->|想知道服务有哪些指标| M[topology_ds_metric_summary]
    A -->|依赖/调用问题| S[topology_subgraph]

    S --> Q{异常在哪类边?}
    Q -->|Service-Service| E1[topology_edge_drill_down]
    Q -->|Service-Component| C1[topology_edge_comp_drill_down]

    E1 -->|定位异常对端| E2[topology_edge_iface_list]
    E2 -->|异常接口时序| E3[topology_edge_iface_metrics]

    C1 -->|实体级下钻| C2[topology_edge_comp_ent_list]
    C2 -->|单实体时序| PQ[execute_datasource_query + PromQL]
    M --> PQ
```

## 场景要点

### Trace 分析
- `region` 必传：`cn` / `indo` / `phi` / `mex` / `eu` / `sea`
- `env` 必传：`test` / `feat` / `prod`
- 先 `detail=false` 看拓扑概览，确认需深挖再 `detail=true` 拿原始 spans / Istio 日志

### 域名层排查（`topology_domain_metrics`）
- `kind=waf` 查 WAF，`kind=ddos` 查 DDoS
- `statistics` 支持 `QPS / AVG / P50 / P90 / P95 / P99`
- **单次只返回一种 statistics**，要 QPS + P99 组合就并行调两次
- `url="/"` 表示域名根路径；路径精确匹配（不包含 query string）

### 组件层下钻
- MySQL / Redis / MongoDB：直接 `componentKind=mysql|redis|mongodb`
- **Kafka**：`componentKind=kafka` 且必须传 `role=producer|consumer`
- 实体粒度：MySQL=`db:table` / Redis=`keyPrefix` / Mongo=`db:collection` / Kafka=`topic`
- `comp_drill_down` **只返回 QPS（无 latency）**；时间范围内无数据时返回 `{note: "No data..."}`，不要把这判为故障

### 单实体时序
`topology_edge_comp_ent_list` 只给实体**聚合** metrics。要某实体的**时序**曲线：
1. `topology_ds_metric_summary` 找到可用指标
2. 组合 label 写 PromQL / InfluxQL
3. `execute_datasource_query` 执行

## 输出发现

每条结论必须包含：
- 调用链路（`A → B → C`）及 QPS / 延迟 / 错误率数值
- 异常时间范围
- 影响范围（全局 / 特定接口 / 特定实体 / 特定域名路径）
- 可能原因与下一步排查建议
