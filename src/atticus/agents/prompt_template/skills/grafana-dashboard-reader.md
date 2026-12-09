---
name: grafana-dashboard-reader
description: 使用 grafana_* 工具读取并分析 Grafana 仪表盘数据。当用户提供 Grafana 仪表盘 URL 并希望查看指标、排查问题或了解服务健康状态时使用。
---

# Grafana 仪表盘数据读取

指导如何从 Grafana 仪表盘中高效提取数据，避免一次性拉取过多内容撑爆上下文。

## 可用工具

| 工具 | 用途 | 输出大小 |
|------|------|----------|
| `grafana_list_panels` | 列出仪表盘中所有面板 | 小 |
| `grafana_query_panel` | 按 ID 或标题查询单个面板 | 中 |
| `grafana_dashboard_summary` | 获取所有面板的统计摘要 | 大 |

## 策略：按需读取

一个仪表盘可能有 20～50+ 个面板。**不要盲目全读。** 按下面决策树执行：

**明确知道要看哪几项指标？**
→ 先 `grafana_list_panels` → 找到对应面板 → 再 `grafana_query_panel`

**需要整体健康概览？**
→ 用 `grafana_dashboard_summary`（只返回统计值，不含原始点）

**在排查具体问题（如延迟高）？**
→ `grafana_list_panels` → 选 2～3 个相关面板 → 分别 `grafana_query_panel`

## 操作流程

### 第一步：始终先用 `grafana_list_panels`

```
grafana_list_panels(dashboard_url="<完整 URL>")
```

会返回面板 ID、标题、类型和数据源信息。扫一眼列表，**先确定和当前任务相关的面板**。常见面板标题含义：

- QPS / 请求量 → 流量
- Latency / P99 / P95 → 响应时间
- Error Rate / 5xx → 错误相关
- CPU / Memory / GC → 资源使用
- SLA / 可用性 → 整体健康

### 第二步：只查询需要的面板

按面板 ID（推荐，精确匹配）：
```
grafana_query_panel(dashboard_url="<URL>", panel_id=4)
```

按面板标题（子串匹配，不区分大小写）：
```
grafana_query_panel(dashboard_url="<URL>", panel_title="latency")
```

返回结果里包含每条时序的统计摘要：`min`、`max`、`avg`、`p50`、`p99`。

只有在需要分析时序形状（趋势、尖峰、相关性）时再设 `include_points=True`，否则会明显增大输出。

### 第三步：解读结果

每条 series 包含：
- `name` — 指标名及标签（如 `http_requests_total{status="200"}`）
- `summary` — `{min, max, avg, p50, p99}`
- `point_count` — 数据点数量（已降采样，最多 120 点）
- `points` — `[[时间戳_ms, 数值], ...]`（仅当 `include_points=True` 时返回）

## 何时用 `grafana_dashboard_summary`

适合用的情况：
- 需要对**所有**面板做一次快速健康检查
- 用户问「整体正常吗」「给我个概览」
- 想先发现异常，再决定看哪个面板

不适合用的情况：
- 仪表盘有 30+ 个面板（返回会很大）
- 只关心 1～2 个具体指标

## URL 格式

Grafana 仪表盘 URL 形如：
```
https://grafana.example.com/d/{uid}/{slug}?orgId=1&from=now-3h&to=now
```

工具会自动解析：
- 路径中的 Dashboard UID
- 查询参数中的 `from` / `to` 时间范围
- 用于 API 调用的 base URL（无需单独配置 `grafana_base_url`）

## 常见诊断模式

### 服务健康检查
1. `grafana_list_panels` → 找到 QPS、错误率、延迟、CPU 等面板
2. 对错误率面板 `grafana_query_panel` → 看 `avg` 或 `max` 是否偏高
3. 对延迟 P99 面板 `grafana_query_panel` → 看是否超过 SLA
4. 仅在错误或延迟异常时再深入 CPU/内存

### 尖峰排查
1. `grafana_list_panels` → 确定发生尖峰的指标对应面板
2. `grafana_query_panel(include_points=True)` → 拿到时序形状
3. 结合尖峰附近时间戳与事件做关联分析

### 容量评估
1. `grafana_dashboard_summary` → 拿到所有资源类面板的统计
2. 重点关注 `p99` 接近上限的面板（如 CPU > 80%、内存 > 85%）
