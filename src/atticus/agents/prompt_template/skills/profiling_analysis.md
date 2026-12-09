---
name: profiling-analysis
description: >
  使用 CPU Profiling（Pyroscope）工具链分析服务的 CPU 热点函数。
  先用摘要接口快速定位 Top N 热点，按需深入调用栈或做差异对比。
---

# CPU Profiling 分析

利用 Pyroscope Profiling 工具链，定位 CPU 热点函数，分析函数调用链，对比不同时段或 Pod 之间的性能差异。

## 何时使用

- 服务 **CPU 使用率异常偏高**，需要定位是哪些函数消耗了 CPU；
- 发版前后需要做 **性能对比**，确认新版本是否引入了 CPU 热点；
- 不同 Pod 的 CPU 使用率差异大，需要对比 **Pod 间的热点差异**；
- 需要分析函数的 **完整调用栈层级关系**。

> 如果问题不涉及 CPU（如内存泄漏、GC 问题），请使用 APM 指标分析 skill 的 Pod 级排查能力。

---

## 核心规则（必须遵守）

1. **先摘要后详情**
   始终先用 `get_component_pyroscope_mcp_render`（摘要）获取 Top N 热点函数，
   仅在需要分析调用链时才用 `get_component_pyroscope_mcp_render_detail`（详情响应体积大）。

2. **时间参数为 Unix 秒**
   所有工具的 `from`/`until` 参数为 **Unix 秒时间戳**（10 位），不是毫秒（13 位）。
   时间范围不得超过 48 小时（172800 秒）。

3. **env 参数必填**
   可选值：`prod`（生产）、`test`（测试）。

4. **每个结论都引用具体数值**
   "`com.example.Service.process` 占 CPU 32.15%（selfTicks=1234）" 而非 "某函数 CPU 占用高"。

---

## 工具概览

| 工具 | 用途 | 响应大小 |
|------|------|---------|
| `get_component_pyroscope_mcp_render` | CPU 火焰图摘要：Top N 热点函数 + CPU 时序 | 小（推荐首选） |
| `get_component_pyroscope_mcp_render_detail` | 完整火焰图数据：含所有调用栈层级 | 大（数百 KB，按需使用） |
| `get_component_pyroscope_mcp_render_diff` | 两个时段/Pod 之间的 CPU 差异对比 | 小 |

---

## 步骤 1：获取 CPU 热点摘要

```text
get_component_pyroscope_mcp_render(
    app="服务名",
    env="prod",
    from=Unix秒时间戳,
    until=Unix秒时间戳,
    topN=10          # 可选，默认 10，最大 50
)
```

可选参数 `pod` — 指定后仅查该 Pod 的数据，不传则查所有 Pod 聚合。

返回包含：
- `topFunctions` — CPU 占比最高的 Top N 函数列表，每项含：
  - `name`：函数全限定名
  - `selfTicks`：自身采样数（不含子调用）
  - `percentage`：占总采样百分比（如 32.15 表示 32.15%）
- `totalSamples` — 总采样数
- `cpuConsumers` — CPU 采样时间序列 `[[timestamp, value], ...]`
- `cpuPercentiles` — Prometheus CPU 使用率百分比时间序列
- `metadata` — 采样率、单位等元信息

**分析要点**：
- 关注 `percentage` 最高的函数，判断是业务代码还是框架/GC 开销
- 对比 `cpuPercentiles` 时序，看 CPU 使用率是持续高还是有突刺
- 如果某个函数占比异常高（>30%），需要深入调用栈分析

> **下一步指引**：
> - 需要分析某函数的完整调用链 → 进入步骤 2
> - 需要对比发版前后或不同 Pod 的差异 → 进入步骤 3
> - 摘要已能定性问题 → 进入步骤 4 形成发现

---

## 步骤 2：深入调用栈（按需）

仅当需要分析函数间调用层级关系时使用：

```text
get_component_pyroscope_mcp_render_detail(
    app="服务名",
    env="prod",
    from=Unix秒时间戳,
    until=Unix秒时间戳
)
```

返回完整的 Pyroscope FlamebearerProfile，包含：
- `flamebearer.names` — 函数名列表
- `flamebearer.levels` — 调用栈层级数据（二维数组），每 4 个元素一组：
  `(offset, totalTicks, selfTicks, nameIndex)`
  - `totalTicks`：包含子调用的总采样数
  - `selfTicks`：该函数自身采样数
  - `nameIndex`：对应 `names` 数组中的索引
- `flamebearer.numTicks` — 总采样数
- `timeline` — 时间线数据

**分析要点**：
- 从 `selfTicks` 最高的函数入手，通过 levels 数据向上追溯调用方
- 区分 `totalTicks`（含子调用）和 `selfTicks`（仅自身）—— `selfTicks` 高说明函数本身耗 CPU，`totalTicks` 高但 `selfTicks` 低说明是子函数耗 CPU

---

## 步骤 3：差异对比（按需）

对比两个时段（如发版前后）或两个 Pod 之间的 CPU 热点变化：

```text
get_component_pyroscope_mcp_render_diff(
    app="服务名",
    env="prod",
    leftFrom=左侧起始秒,
    leftUntil=左侧结束秒,
    rightFrom=右侧起始秒,
    rightUntil=右侧结束秒,
    topN=10
)
```

可选参数 `leftPod` / `rightPod` — 分别指定两侧的 Pod 名称，用于 Pod 间对比。

返回包含：
- `topChanges` — 变化最大的 Top N 函数列表，每项含：
  - `name`：函数全限定名
  - `leftSelfTicks` / `rightSelfTicks`：左右两侧的自身采样数
  - `delta`：差值（right - left）
  - `deltaPercent`：变化百分比（如 50.0 表示增加 50%）
- `leftTicks` / `rightTicks` — 左右两侧总采样数

**典型对比场景**：
- **发版前后**：leftFrom/leftUntil = 发版前时段，rightFrom/rightUntil = 发版后时段
- **Pod 间差异**：相同时段，leftPod = 正常 Pod，rightPod = 异常 Pod

**分析要点**：
- 关注 `deltaPercent` 绝对值大的函数
- `delta > 0` 表示右侧（新版本/异常 Pod）该函数 CPU 消耗增加
- `delta < 0` 表示减少（可能是优化效果或路径变化）

---

## 步骤 4：形成发现

汇总分析结果，每条发现必须包含：
- 热点函数的全限定名和 CPU 占比百分比
- 是函数自身耗 CPU（selfTicks 高）还是调用链耗 CPU（totalTicks 高）
- 影响范围（全部 Pod / 特定 Pod）
- 与发版/变更的关联（如有做差异对比）
- 优化建议方向

---

## 注意事项

- 时间参数为 **Unix 秒时间戳**（10 位），与拓扑/APM 工具的毫秒时间戳不同。
- 时间范围上限为 **48 小时**（172800 秒）。
- `render_detail` 响应体积大（数百 KB），**不要**作为第一个调用——先用 `render` 摘要定位方向。
- `app` 必须是 AppCenter 中已注册的应用名称。
- 不传 `pod` 参数时查询所有 Pod 的聚合数据；传 `pod` 时仅查该 Pod。
