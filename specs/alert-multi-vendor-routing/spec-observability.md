# Spec — 多厂商路由 数据展示页（可观测层）

**Workspace**: `alert-multi-vendor-routing`
**Created**: 2026-06-26
**依据**: 同目录 `sketch.md`；路由实现（Diff 1）已合入
**交付**: 本文件为可观测层 spec。底层路由决策行为**不改动**，纯增量观测/展示。

---

## 1. 背景与目标

多厂商路由（`infra/model_router.py` + `infra/llm.py` 全量记账）上线后，需要一个
**只读看板**回答以下问题：

- 每个模型 / capacity group 当前是否健康、是否被冻结、剩余冻结时间。
- 一段时间窗内，各模型的调用量、成功率、429 率、失败率、平均时延趋势。
- 哪个 capacity group 频繁触发 429（容量瓶颈定位）。

目标是**复用现有基础设施**（Redis 实时状态 + InfluxDB 历史指标 + 现有 dashboard 页），
以最小代价提供运营/排障视图，且任何读取失败都不影响主链路、不报错（fail-safe 返回空）。

### 非目标

- 不引入新的存储/采集通道（沿用 `atticus_model_routing` measurement 与 `influxdb-rhino` 数据源）。
- 不做告警/阈值订阅，不做导出。
- 不改动路由决策、记账、冻结逻辑。

---

## 2. 可复用的现有基础设施

本 spec 完全建立在已落地的路由实现之上，**展示层不新增采集通道**：

- `infra/metrics/model_routing.py` 的 `emit(*, model, capacity_group, outcome, latency_ms=None, health=None)`，
  写入 measurement `atticus_model_routing`（`base.py:MEASUREMENT_MODEL_ROUTING`）。
  - tag = `model` / `capacity_group` / `outcome`
  - field = `count`（恒 1）/ `latency_ms` / `health`
  - `outcome` 枚举为 **3 种**：`success` / `failure` / `reject`（429）。
- `infra/model_router.snapshot(models)`：实时读 Redis，返回 `{models[], groups[], params}`，never raise。
- `api/ops/model_routing_routes.py` 的 `GET /atticus/ops/model-routing`：已暴露 snapshot（`CurrentUser` 鉴权）。

展示层只读这两类数据（Redis 实时 + InfluxDB 历史），不写、不参与任何决策。

---

## 3. 数据来源与读路径

### 3.1 实时状态（Redis）— 已就绪

`GET /atticus/ops/model-routing?models=<csv 可选>` → `model_router.snapshot(...)`，返回：

```jsonc
{
  "models": [
    { "model": "...", "capacity_group": "...", "success": 0, "failure": 0,
      "reject": 0, "health": 1.0, "healthy": true, "qps": 0.0 }
  ],
  "groups": [
    { "capacity_group": "...", "frozen": false, "freeze_remaining_s": 0,
      "qps": 0.0, "reject": 0 }
  ],
  "params": { ... RoutingParams ... }
}
```

本 spec 不改动该接口；前端「实时状态」区块直接消费它。

### 3.2 历史趋势（InfluxDB）— 需新增 read service

参照 `langfuse_quality_read_service` 套路，通过 `DataSourceService.execute_query`
查询 `atticus_model_routing`，数据源名取 `dynamic_settings.influx_adoption_datasource_name`
（缺省 `influxdb-rhino`），retention policy 取 `influx_write_config.rp`（缺省 `one_month`）。

---

## 4. 交付物

### 4.1 后端 read service（新增）

**文件**: `src/atticus/services/model_routing_read_service.py`

两个只读聚合函数，均 `async`、never raise、InfluxDB 不可用时返回空骨架：

- `get_routing_summary(start, end) -> {"models": [...], "groups": [...]}`
  - 按 `model` / `capacity_group` / `outcome` 分组求和 `count`。
  - 每个 model / group 条目字段：
    ```jsonc
    { "model"|"capacity_group": "...", "total": N,
      "success": N, "failure": N, "reject": N,
      "success_rate": 0-100, "reject_rate": 0-100 }
    ```
  - 不含平均时延（口径混合 429/失败、且与路由决策无关，质量分析 tab 已有 trace 级时延）。
- `get_routing_timeseries(start, end) -> {"interval_s": N, "series": [...]}`
  - 时间分桶（bucket 宽度自适应窗口，保持 ~30–300 个点），每桶聚合 calls / rpm / success_rate / reject_rate。
  - `rpm`（每分钟调用量）= `calls * 60 / interval_s`，当桶宽 1 分钟时 rpm == calls。
  - 按 `model` 分组返回多条 series，供前端叠加。

数值全部 JSON-safe（NaN→null，int/float 安全转换）。

### 4.2 后端接口（在现有 ops 路由组扩展）

**文件**: `src/atticus/api/ops/model_routing_routes.py`（已存在，追加两个 GET）

- `GET /atticus/ops/model-routing/summary?start=&end=` → `get_routing_summary`
- `GET /atticus/ops/model-routing/timeseries?start=&end=` → `get_routing_timeseries`

约定：

- 鉴权复用 `CurrentUser`（与现有 `/model-routing` 一致）。
- `start`/`end` 为 ISO8601；缺省窗口（如最近 6h）由后端兜底。
- 统一响应外壳 `{ "status": StatusInfo.success(), "body": ... }`。

### 4.3 前端（并入现有 dashboard 页）

**文件**: `frontend/src/resources/dashboard.ts`、`frontend/src/pages/dashboard/index.tsx`

- 新增 `ModelRoutingResource`（封装上面 3 个接口的请求）。
- dashboard 页新增「多厂商路由」(`model_routing`) tab：
  - **实时状态卡片区**：models 表（model / group / health / healthy / qps / 三类计数）、
    groups 表（group / frozen / freeze_remaining_s / qps / reject）。冻结/不健康行高亮。
  - **趋势图区**（echarts）：RPM（每分钟调用量）、429 率，时间窗可切换。
- **权限**：复用监控统计页的 `quality_risk_viewers` 权限（并入监控统计页，非独立页）。

---

## 5. 验收标准

- [ ] `GET /atticus/ops/model-routing/summary` 返回窗口内各 model/group 的 total/success/failure/reject/success_rate/reject_rate。
- [ ] `GET /atticus/ops/model-routing/timeseries` 返回自适应分桶的时序（含 rpm），点数在合理范围。
- [ ] InfluxDB 不可用时两接口返回空骨架且 HTTP 200，不抛错、不影响 `/model-routing` 实时接口。
- [ ] 前端「多厂商路由」tab 能渲染实时状态 + RPM/429率趋势图；冻结/不健康状态视觉可辨。
- [ ] 走一条池配置的告警分析后，summary/timeseries 能看到对应 model/group 的 success 计数与 RPM。
- [ ] `make verify-quick` 通过（既有无关失败用例除外）。

---

## 6. 风险与约束

- **观测层不得反向影响决策**：read service / 接口全部 fail-safe，任何失败只丢观测。
- **指标基数控制**：tag 仅 `model` / `capacity_group` / `outcome`（有限枚举），避免高基数。
- **时间窗与分桶**：默认窗口 + 自适应 bucket，避免大窗口拉爆查询/前端。

---

## 7. 实现顺序建议

```
read service (4.1)  ──▶  ops 接口 (4.2)  ──▶  前端 tab (4.3)  ──▶  端到端回归 + verify-quick
        （snapshot 实时接口 4.3-实时区块 可与之并行，已就绪）
```
