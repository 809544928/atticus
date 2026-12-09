**Workspace**: `langfuse-quality-metrics`
**Created**: 2026-04-21
**Input**: 用户描述: "在监控统计的质量分析下增加langfuse的统计展示，部分统计数据需要被计算并存储到influxDB，比如trace平均时长、traces失败率。"

---

## 目标

在 Atticus 侧建立**可直接消费的时序指标数据底座**：

1. **Langfuse trace 明细**（主线）：定时从 Langfuse 拉取最新 trace，**逐条**写入 InfluxDB，用 InfluxQL 现场聚合产出任意窗口的失败率 / 时长 / 成本等指标。**执行频率由 Yjob Admin 控制；每次拉取的回看窗口长度通过 Job 参数传入**（同现有 `quality_risk_handler` 的模式）。
2. **Atticus 业务指标补埋点**：代码触发时直接写入 InfluxDB，补 Langfuse 观测不到的部分：
   - `atticus_report_feedback`：用户反馈（采纳率口径），**统一覆盖两类反馈**：
     - `report_type=inspection` / `alert_report`：对报告的反馈（来自 `reports/feedback`）
     - `report_type=chat`：对单次 chat 回答的反馈（来自 `biz/feedback`）
   - `atticus_agent_error`：代码路径里的失败归因（超时 / 工具失败 / LLM 限流等）
3. **前端展示**：质量分析 tab 顶部 4 张 KPI 卡（失败率 / 平均时长 / 总成本 / trace 数），带环比。
4. **告警**：本次**不落地**告警规则，但保证 measurement 结构可被告警服务用 InfluxQL 直接查询消费。

**v1 不做**（v2 再考虑）：
- 按 source / model / agent 的拆分图表（数据上已支持，只是 UI 暂不做）
- 业务阶段耗时 `atticus_phase_latency` 与工具调用 `atticus_tool_call`（需要统一装饰器 / context 传播）
- Top N 单 trace 明细表
- 告警规则本身

## 推荐方案

### 整体架构

```
Langfuse API               业务代码触发
     │                         │
     ▼                         ▼
 采集 handler            metrics.emit(...)
 (Yjob cron 控周期,      (feedback / error)
  Job param 控窗口)
     │                         │
     └──────────┬──────────────┘
                ▼
          influx_writer
      (异步批量 + fallback)
                │
                ▼
       InfluxDB 1.x (3 measurement)
                │
       ┌────────┼────────┐
       ▼        ▼        ▼
    前端 KPI  告警服务  数据分析
```

### 3 个 measurement 设计

#### 1. `langfuse_traces`（Langfuse 主线，一条 trace 一个点）

```
timestamp:  trace.startTime (真实发生时间)
tags:
  source        chat_send | alert_analysis | inspection | sop_harness | ...
  agent_name    tech_support | ...
  model         gpt-4.1 | claude-opus-4.7 | ...
  env           prod | test
  status        success | failed
fields:
  trace_id          string
  latency_ms        float
  cost_usd          float
  input_tokens      int
  output_tokens     int
  observation_count int
  is_failed         0|1   ← SUM(is_failed)/COUNT(*) 可出失败率
  is_high_cost      0|1   ← cost > thresholds.trace_cost_usd
  is_long_trace     0|1   ← latency > thresholds.trace_duration_s
```

幂等：同一 `trace_id` 多次写入时，`measurement + tag set + timestamp` 相同会覆盖，重跑安全。

> trace_id 作为 field 而非 tag，避免 series 基数爆炸。

#### 2. `atticus_report_feedback`（业务埋点：采纳 / 有用反馈，**含 chat 和 report 两类**）

```
timestamp:  feedback 提交时间
tags:
  report_type   chat | inspection | alert_report | quality_risk
                 ↑ chat: 来自 /atticus/biz/feedback
                   其它: 来自 /atticus/reports/{report_id}/feedback
  feedback      useful | not_useful | none
  source        chat_send | inspection | ...   ← chat 场景用原始 source，report 场景冗余写入便于分渠道过滤
fields:
  count         1
  report_id     string   ← chat 场景为空
  ticket_id     string   ← chat 场景为空；report 场景从报告 doc 取
  trace_id      string   ← 两类都有，与 langfuse_traces 关联
  feedback_by   string
```

> `report_type=chat` 是本 measurement 的**关键扩展**：把"用户是否觉得这次 chat 回答有用"纳入同一口径，前端可用 `GROUP BY "report_type"` 同时渲染"chat 采纳率 / 报告采纳率 / 整体采纳率"。

#### 3. `atticus_agent_error`（业务埋点：失败归因）

```
timestamp:  错误发生时间
tags:
  source        inspection | quality_risk | alert_analysis | ...
  error_class   timeout | tool_call_failed | llm_rate_limit | upstream_5xx | permission_denied | internal
fields:
  count         1
  agent_name    string
  trace_id      string
  task_id       string        ← 若有
  error_msg     string (≤200 chars, 脱敏)
```

`error_class` 的归一化放在 emit 入口做（见下方 `metrics/agent_error.py::classify_error`）。

### 典型查询示例

```sql
-- 任意窗口失败率
SELECT 100.0 * SUM("is_failed") / COUNT("is_failed") AS failure_rate
FROM "one_month"."langfuse_traces"
WHERE time >= '{start}' AND time < '{end}'

-- 按 source 拆分平均时长
SELECT MEAN("latency_ms") FROM "one_month"."langfuse_traces"
WHERE time >= now() - 1h
GROUP BY "source", time(5m)

-- P95 时长
SELECT PERCENTILE("latency_ms", 95) FROM "one_month"."langfuse_traces"
WHERE time >= now() - 1d

-- 单渠道采纳率（1.x 没有 FILTER_BY，拆两条查询在应用层除）
SELECT SUM("count") FROM "one_month"."atticus_report_feedback"
WHERE time >= now() - 7d AND "report_type"='alert_report' AND "feedback"='useful'
SELECT SUM("count") FROM "one_month"."atticus_report_feedback"
WHERE time >= now() - 7d AND "report_type"='alert_report'

-- 分渠道采纳率对比（一次查出，前端按 report_type 分组渲染）
SELECT SUM("count") FROM "one_month"."atticus_report_feedback"
WHERE time >= now() - 7d AND "feedback"='useful' GROUP BY "report_type"

-- 错误归因分布
SELECT SUM("count") FROM "one_month"."atticus_agent_error"
WHERE time >= now() - 1d GROUP BY "error_class"
```

## 改动点

### 一、基础设施（新增）

#### 1) 配置中心

`src/atticus/infra/config_definitions.py` — 在 `DASHBOARD_INFLUX_CONFIGS` 内追加**一个 JSON 配置**：

- `influx_write_config` — InfluxDB 1.x 写入连接信息（包含 secret），JSON 结构：
  ```json
  {
    "url": "http://influx.example.com:8086",
    "db": "atticus",
    "rp": "one_month",
    "username": "...",
    "password": "..."
  }
  ```
  - 为空或缺 `url` / `db` 时，writer 运行在 **no-op** 模式（emit 静默丢弃），保证本地/测试环境零依赖
  - 单配置项的好处：connection 是一组整体、要么一起改要么都不改；避免"只改 url 忘改 db"的半配错误

**Measurement 名称固化在代码**（不走配置）：

`src/atticus/infra/metrics/base.py` 里：
```python
MEASUREMENT_LANGFUSE_TRACES = "langfuse_traces"
MEASUREMENT_REPORT_FEEDBACK = "atticus_report_feedback"
MEASUREMENT_AGENT_ERROR = "atticus_agent_error"
```

> Measurement 名称一旦历史数据写入就不能改（改了查询会断），没必要暴露为配置。

> 读 Influx 仍复用 `influx_adoption_datasource_name`，**读写走不同路径**：读走 `DataSourceService.execute_query`，写走新的 `influx_writer`（直接 HTTP）。

#### 2) Influx 异步批量 writer（新）

新文件：`src/atticus/infra/influx_writer.py`

**核心原则（不可破）**：写 Influx 是**纯副作用**，任何异常 / 慢 / 服务不可用都**绝对不能**影响调用方主链路。emit 是"火后不管"（fire-and-forget）。

##### 数据流
```
业务代码 (chat/feedback/error/collect_window)
     │
     │  emit(point)   ← 仅 put_nowait，不 await 网络
     ▼
 asyncio.Queue(maxsize=2000)
     │
     │  (后台 flush_loop 独立 task)
     ▼
 批量打包 line protocol ──► httpx.AsyncClient.post  ──► InfluxDB
                                  ↓ 任何异常
                                logger.warning + 丢弃该批
```

##### 关键设计
- **非阻塞 emit**：`def emit(point) -> None`（**非 async**，调用方零 await 开销）
  - 内部 `self._queue.put_nowait(point)`，`asyncio.QueueFull` 时 **丢弃最老** 一条再 put，**永不阻塞**
  - 全程 try/except 兜底；writer 未 `start()`（本地开发 / 配置缺失）时直接 return，不抛
- **配置驱动可关闭**：`influx_write_url` 为空时，writer 不启动后台 task，`emit` 走空操作分支（等同 no-op，业务完全无感）
- **后台批量 flush**：独立 `asyncio.Task`，每 5s 或队列积累 ≥100 条触发一次 flush；单批上限 500 条（再多的留到下一批，不让单次请求拖得太久）
- **HTTP 容错**：
  - `httpx.AsyncClient(timeout=3.0)`（写入超时 3 秒，不拖垮 flush loop）
  - 失败重试 1 次，仍失败 `logger.warning("influx write dropped N points: %s")` 并**丢弃**该批
  - **不做磁盘 fallback**、**不做指数退避重试**——这是指标数据，宁可丢也不能反压
- **flush loop 自愈**：外层 `while not self._closed: try: ... except Exception: logger.exception(); await asyncio.sleep(5)`——即使逻辑里出现预期外异常，loop 自己能恢复，不会永久停摆
- **队列满 + 服务长时不可用的降级**：
  - 队列 2000 条上限，满后丢弃最老记录并 `logger.warning`（每 30s 限流一次，避免日志风暴）
  - 内部计数器 `_dropped_count` / `_flushed_count` / `_failed_count`，便于通过 `/healthz` 或日志观察水位

##### 生命周期
在 `src/atticus/main.py::lifespan` 中（参考 L117-L123 executor 的位置）：
```python
from atticus.infra.influx_writer import get_influx_writer
await get_influx_writer().start()
# ... yield ...
await get_influx_writer().stop(timeout=5.0)  # 最多等 5s 把剩余队列 flush 完；超时就强退出
```

- `start()` 幂等；未配置 `influx_write_url` 时直接 return（不报错），保证**本地开发 / 测试环境零依赖**
- `stop()` 限时：最多 5 秒，即使 Influx 卡死也不拖慢进程退出

##### emit 的调用约束（给业务代码的契约）
业务代码调 `metrics.<module>.emit(...)`（不直接调 writer）：
- 上层 emit 也是**非 async 或"纯粹 await 轻操作"**：只做 Point 构造 + `writer.emit(point)`，不做 I/O
- **禁止**在 emit 里查 Mongo / 调外部接口拿附加字段；附加字段只能从调用方现场上下文拿
- 上层 emit 内部同样 try/except：任何异常只 `logger.warning` 不 raise

**不引入 `influxdb-client` 依赖**，只用 `httpx`。

#### 3) 统一 metrics 模块（新）

新目录：`src/atticus/infra/metrics/`
- `__init__.py`
- `base.py` — `InfluxPoint` dataclass + 公共时间戳 / 脱敏工具
- `langfuse_traces.py` — 给主线采集 handler 用的 Point 构造
- `report_feedback.py` — 给 feedback 接口用的 `emit(...)` 函数
- `agent_error.py` — 给错误返回路径用的 `emit(...)` + `classify_error(exc) -> error_class`

**业务代码只调 `metrics.<module>.emit(...)`，不直接碰 writer**，保持接入面简单。

### 二、Langfuse 主线（新增）

#### 4) Langfuse trace 采集服务（新）

新文件：`src/atticus/services/langfuse_trace_collector.py`

- `async def collect_window(start: datetime, end: datetime) -> int`
  - 调 `LangfuseClient.list_traces(from_timestamp, to_timestamp)` 分页（`limit=100`，参考 `quality_risk_scan.py::_fetch_self_trace_ids` L163-L197 的分页模式）
  - 调 `LangfuseClient.list_observations(level="ERROR", from_start_time, to_start_time)` 分页（参考 `quality_risk_scan.py::_scan_error_observations` L672-L719），按 `traceId` 去重收集到 `failed_trace_ids: set[str]`
  - 对每条 trace：
    - 从 `quality_risk_service.get_thresholds()` 拿 `trace_cost_usd` / `trace_duration_s` 作为 high_cost / long_trace 标记依据
    - 组装 `InfluxPoint`，timestamp 用 trace 的 `startTime`
    - 调 `metrics.langfuse_traces.emit(point)`
  - 返回本次写入条数（日志 + 观测用）

> `is_failed` 判定：`trace.id in failed_trace_ids` 或 `trace.level == 'ERROR'`（以 Langfuse public trace 返回的 level 字段为准）。

#### 5) Yjob handler（新）

新文件：`src/atticus/executor/handlers/langfuse_trace_collect_handler.py`

仿照 `src/atticus/executor/handlers/quality_risk_handler.py::register` (L24-L57)，**参数化回看窗口**：
- `LANGFUSE_TRACE_COLLECT_JOB_CLASS_NAME = "com.atticus.langfuse.LangfuseTraceCollectJob"`
- `register(executor)` + `@executor.handler(...)` 装饰器
- 用 `threading.Lock` + `_running` 守护单实例执行（同 `quality_risk_handler` L20-L35）
- **参数读取**（同 `quality_risk_handler` L37-L40 的 `ctx.get_params(dict)` 模式）：
  ```python
  params = ctx.get_params(dict) if hasattr(ctx, "get_params") else {}
  params = params or {}
  lookback_minutes = int(params.get("lookback_minutes", 10))
  end_back_seconds = int(params.get("end_back_seconds", 60))  # 默认给 Langfuse 留 1 分钟落地缓冲
  ```
- **窗口计算**：
  ```python
  end = datetime.now(UTC) - timedelta(seconds=end_back_seconds)
  start = end - timedelta(minutes=lookback_minutes)
  ```
- `is_langfuse_enabled()` 为 false 时直接 return
- 调 `langfuse_trace_collector.collect_window(start, end)`
- 日志输出覆盖 `lookback_minutes`、窗口起止、写入条数，便于 Yjob Admin 侧排查

注册入口：`src/atticus/executor/handlers/__init__.py::register_all` (L18-L23) 中追加 `register_langfuse_trace_collect(executor)`。

> **责任划分**：
> - **Yjob Admin 侧**（用户/Java 同学维护，本仓库不涉及）：注册 Bean + 配置 cron 周期（例如 `0 */5 * * * ?`）+ 配置 `params` JSON（例如 `{"lookback_minutes": 10}`）。
> - **Atticus 侧**：只保证 `JOB_CLASS_NAME` 常量稳定、参数名契约不变、单次执行幂等。
>
> **参数与 cron 的约束关系**：`lookback_minutes` 应 **≥ cron 周期**，留一点重叠保证 trace 不丢（同一 trace 重复写入时，`measurement + tag + timestamp` 相同自动覆盖，天然幂等）。推荐默认：cron 5 分钟一次 + `lookback_minutes=10`。

### 三、业务埋点（侵入现有代码，改动极小）

#### 6) Feedback 埋点（覆盖 **chat** 与 **report** 两类反馈，统一 measurement）

统一入口：`metrics/report_feedback.py::emit(...)`，签名（**非 async，零 I/O**）：
```python
def emit(
    *,
    report_type: str,         # chat | inspection | alert_report | quality_risk
    feedback: str,            # useful | not_useful | none
    source: str,              # chat_send | inspection | alert_analysis | ...
    trace_id: Optional[str],
    report_id: Optional[str] = None,
    ticket_id: Optional[str] = None,
    feedback_by: Optional[str] = None,
) -> None: ...
```
> emit 内部 try/except 兜底，`writer.emit(point)` → `queue.put_nowait` → 立即返回；任何异常只 `logger.warning` 不向上抛。

##### 6.1 Report 反馈（报告类）

文件：`src/atticus/api/reports/routes.py::report_feedback` (L111-L135)

在 `store.feedback_report(...)` 成功后加一行：
```python
from atticus.infra.metrics import report_feedback as _fb_metric
_fb_metric.emit(
    report_type=updated.get("report_type") or "inspection",
    feedback=body.feedback,
    source=updated.get("source") or "inspection",
    trace_id=updated.get("trace_id"),
    report_id=report_id,
    ticket_id=updated.get("ticket_id"),
    feedback_by=body.feedbackBy,
)
```

> `report_type` / `ticket_id` / `trace_id` 需要从 `ReportStore.feedback_report` 的返回值或二次查询拿到；建议把 `feedback_report` 返回签名从 `bool` 改为 `Optional[dict]` 返回更新后的 doc，避免再查一次数据库。

**同时覆盖**：`src/atticus/api/inspection/routes.py::L695` 的 `feedback_report` 旁路调用，追加同一行 emit。

##### 6.2 Chat 反馈（对话类）

文件：`src/atticus/api/biz/biz.py::submit_feedback` (L58-L69)

现在 `RequestLogStore().update_feedback(trace_id, feedback)` 只返回 `bool`，拿不到 `source` / `user_id`。**同步改签名**：
- `RequestLogStore.update_feedback` 从 `bool` 改成 `Optional[dict]` 返回更新后的 request_log doc（参考 `feedback_report` 同类改法）
- 如果写 Mongo 失败仍返回 `None`

然后在 `submit_feedback` 里 `updated is not None` 分支追加：
```python
from atticus.infra.metrics import report_feedback as _fb_metric
_fb_metric.emit(
    report_type="chat",
    feedback=req.feedback or "useful",
    source=updated.get("source") or "chat_send",
    trace_id=req.traceId,
    feedback_by=updated.get("user_id"),
)
```

> Chat 反馈写入 Mongo 的 `feedback` 在历史数据里有空 / "useful" / "none" 三种值；emit 时按同一规则归一化：空 → `none`，其它按原样写。

##### 6.3 前端调用点（用于联调定位，不改动）

chat 反馈按钮已有调用方：参考 `frontend` 里对 `/atticus/biz/feedback` 的调用；本次**仅后端埋点**，前端无需改动。

#### 7) Agent error 埋点

统一 emit 入口放在 `metrics/agent_error.py`，业务代码 3 处插入：

- `src/atticus/executor/handlers/inspection_handler.py::L258-L272`（`except Exception as e`） — source=`inspection`，task_id 从上下文取
- `src/atticus/services/quality_risk_scan.py::L371-L375` — source=`quality_risk`
- `src/atticus/executor/handlers/trace_recovery_handler.py::L240-L250` 与 `L301-L305` — source=`inspection_retry` / `alert_analysis_retry`

每处 `except Exception as e:` 的 `error_answer = f"[Error] {e}"` 之后追加（**非 async 调用，零 await**）：
```python
from atticus.infra.metrics import agent_error as _err_metric
_err_metric.emit(
    source="inspection",           # 各处按实际写
    exc=e,
    agent_name=<...>,
    trace_id=trace_id,
    task_id=task_id,               # 若有
)
```
> emit 内部是纯内存 `put_nowait` + try/except 兜底；失败静默，不会向上抛异常，原 `except` 块的行为完全不变。

`classify_error(exc)` 的归一化逻辑（v1 简单实现即可，后续迭代）：
- `asyncio.TimeoutError` / `httpx.TimeoutException` → `timeout`
- 错误消息含 `429` / `rate` → `llm_rate_limit`
- `httpx.HTTPStatusError` 且 `status_code >= 500` → `upstream_5xx`
- 错误消息含 `permission` / `403` → `permission_denied`
- `ToolException` 或消息含 `tool` → `tool_call_failed`
- 其它 → `internal`

### 四、前端 KPI（新增路由 + 4 张卡）

#### 8) 后端读服务（新）

新文件：`src/atticus/services/langfuse_quality_read_service.py`

- `async def get_kpis(start: datetime, end: datetime) -> dict`
  - 通过 `DataSourceService.execute_query` 发 InfluxQL，读 `influx_adoption_datasource_name` 配的同一个实例
  - 单条查询一次拿全所有 KPI 字段：
    ```sql
    SELECT COUNT("is_failed") AS trace_count,
           SUM("is_failed") AS failed_count,
           MEAN("latency_ms") AS avg_latency_ms,
           PERCENTILE("latency_ms", 95) AS p95_latency_ms,
           MEAN("cost_usd") AS avg_cost_usd
    FROM "one_month"."langfuse_traces"
    WHERE time >= '{start}' AND time < '{end}'
    ```
  - 应用层算 `failure_rate`

- `async def get_kpis_with_prev(start: datetime, end: datetime) -> dict`
  - 调 `get_kpis(start, end)` + `get_kpis(start - delta, start)`
  - 返回 `{ current: {...}, previous: {...}, delta_pct: {...} }`

#### 9) API 路由

`src/atticus/api/quality_risk/routes.py` 追加：
- `GET /atticus/quality-risk/langfuse-kpis?range_preset=1d`
- 复用已有 `_parse_time_range`（从 `api/dashboard/routes.py` 抽公共方法或本地实现）
- 返回 `get_kpis_with_prev` 的结果

#### 10) 前端接入

`frontend/src/resources/dashboard.ts::QualityRiskResource` (L18-L28) 追加：
```ts
getLangfuseKpis: customGet('langfuse-kpis'),
```

`frontend/src/pages/dashboard/index.tsx::renderQualityRiskTab` (L2518+)：
- 新增 ref：`qualityLangfuseKpis` + `qualityLangfuseKpisLoading`
- 新增 async 方法 `fetchQualityLangfuseKpis()`；在 `activeTab === 'quality_risk'` 的触发点（L883-L885 和 L897）追加调用
- UI 位置：**L2840 的 `<div>` 内、L2842 的"筛选+阈值" `Card` 之前**，插入一行 `Row` + 4 个 `Col`
- 复用同文件 **L1312-L1319** 的 `renderMetricCard`（Overview tab 已在用）

4 张卡：

| 卡片 | 主值 | 副行 | 环比颜色 |
|---|---|---|---|
| Trace 失败率 | `failure_rate`（%，保留 2 位） | `failed_count / trace_count` | 上升=红 |
| 平均时长 | `avg_latency_ms`（自动换算 s/min） | P95: `p95_latency_ms` | 上升=红 |
| Trace 平均成本 | `avg_cost_usd`（$/trace） | — | 上升=红 |
| Trace 数 | `trace_count` | — | 下降=红 |

## 链路隔离 SLA（硬红线）

写 Influx 的动作**必须**满足以下约束，任一条违反都算实现 Bug：

| # | 约束 | 实现位置 | 如何避免违反 |
|---|---|---|---|
| 1 | `emit()` 调用耗时 **< 1ms**（无任何网络 I/O） | `metrics/*.py::emit` + `influx_writer.emit` | emit 签名是**非 async**；内部只做 Point 构造 + `put_nowait`，禁止 `await httpx` / 查 Mongo |
| 2 | `emit()` 不 raise | 同上 | 每个 `emit` 最外层 `try/except Exception: logger.warning(...)`，即使 queue 未初始化也静默 |
| 3 | Influx **未配置** 时业务无感 | `get_influx_writer()` | `influx_write_config` 为空或 JSON 缺 `url`/`db` 时 `start()` 跳过后台 task，`emit` 走空操作分支 |
| 4 | Influx **挂掉** 时业务无感 | `influx_writer._flush_loop` | httpx 设 3s 超时；失败 `logger.warning` 后丢弃该批；loop 外层 try/except 保证下一批继续尝试 |
| 5 | 高并发下不 OOM | `asyncio.Queue(maxsize=2000)` | 队列满时丢弃最老点（不向调用方反压）；丢弃日志 30s 限流 |
| 6 | 进程退出不卡死 | `stop(timeout=5.0)` | `asyncio.wait_for` 限时；超时就直接取消 flush task，剩余点丢弃 |
| 7 | 后台 flush task 崩溃自愈 | `_flush_loop` 外层 while | 捕获所有异常 → logger.exception → sleep(5) → 继续循环 |
| 8 | 业务埋点失败**绝不**阻断正常返回 | `api/reports/routes.py` 等 | emit 放在**成功分支末尾**（即使 emit 内部静默失败，接口照常返回 200） |

### Code review 检查清单

合代码前对照以下条目逐项核对（任一未通过需返工）：

- [ ] 所有 `metrics.*.emit(...)` 调用**都没有 `await`** 前缀
- [ ] `influx_writer.emit` / `metrics/*.emit` 内部有 `try/except Exception` 外壳
- [ ] `asyncio.Queue` 显式设 `maxsize`（不是默认无上限）
- [ ] `httpx.AsyncClient` 显式设 `timeout`（不是默认无超时）
- [ ] `main.py::lifespan` 里 `stop()` 有限时参数
- [ ] 本地未配 Influx 时，跑 `pytest` 不报 connection error
- [ ] 业务接口在 Influx 挂掉时响应时间 **不变**（压测验证，见下一节）



### 基础设施（重点验证链路隔离 SLA）
- **非阻塞性**：`emit` 并发调用 10000 次，P99 耗时 < 1ms（`timeit` 或 `time.perf_counter()` 度量）
- **Influx 未配置**：不配 `influx_write_config`（或配空字符串 / 配只有 `url` 没 `db` 的残缺 JSON）启动服务，`emit` 正常调用，不报错、不产生 httpx 请求、`_queue` 保持空
- **Influx 挂掉（故障注入）**：
  - 手段 1：配 `{"url":"http://127.0.0.1:1","db":"atticus"}` → `emit` 依旧瞬时返回；业务接口 `curl /atticus/biz/feedback` P95 响应时间**与正常时差异 < 5ms**
  - 手段 2：配一个 sleep 10s 的 mock server → flush 超时 3s 后进入 warning 日志，队列继续接收新点不阻塞
- **队列反压**：人为调小 `maxsize=10`，快速 `emit` 1000 次，断言：
  - 所有 emit 调用都成功返回（未抛）
  - 日志出现 `influx queue full, dropping oldest N points` 的 warning
  - 后台 flush 仍在跑，最终消费了一批（即 `_flushed_count > 0`）
- **flush loop 崩溃自愈**：mock `httpx.post` 在第 1 次抛非网络异常（如 `ValueError`），后续恢复正常 → 第二批能正常写入，loop 未退出
- **进程退出**：
  - Influx 正常：`stop()` 在 5s 内完成，队列清空
  - Influx 挂掉：`stop(timeout=5.0)` 最长等 5s 后强制退出，**不阻塞主进程关机**

### Langfuse 主线
- 手动用不同 `params` 触发 handler（临时本地 mock `ctx.get_params`），断言：
  - `params={}` 时用默认 `lookback_minutes=10`、`end_back_seconds=60`，日志打印真实窗口
  - `params={"lookback_minutes": 30}` 时窗口被正确放大到 30 分钟
  - 日志中 `collect_window [start, end) wrote N points took Xms`
- `SHOW MEASUREMENTS` 能看到 `langfuse_traces`
- `SELECT COUNT(*) FROM "langfuse_traces" WHERE time > now() - 1h` 返回 > 0
- Langfuse 关闭时 handler 直接 return，无任何 HTTP 调用
- 同一窗口重复运行两次，结果幂等（trace_id 相同的行被覆盖）
- 与 Yjob 侧联调：Yjob Admin 下发 `{"lookback_minutes":10}` 能在 Atticus 日志里看到一致的 window 值

### 业务埋点
- **Report 反馈**：点一下任意巡检 / 告警报告的"有用"按钮，立刻 `SELECT * FROM "atticus_report_feedback" WHERE "report_type" != 'chat' ORDER BY time DESC LIMIT 1` 能看到这条，`ticket_id` / `trace_id` / `report_id` 都有值
- **Chat 反馈**：在对话里点一条消息的"有用"，立刻 `SELECT * FROM "atticus_report_feedback" WHERE "report_type"='chat' ORDER BY time DESC LIMIT 1` 能看到这条，`trace_id` 有值，`report_id` / `ticket_id` 为空
- 一次查询同时拿到两类：`SELECT COUNT("count") FROM "atticus_report_feedback" WHERE time > now() - 1h GROUP BY "report_type"` 应有 `chat` 和 `inspection` 两行
- 跑一个会失败的 inspection 任务，`SELECT * FROM "atticus_agent_error" WHERE time > now() - 5m` 能看到且 `error_class` 已归类

### 前端
- 质量分析 tab 顶部 4 张卡正确展示，切换 `1d / 7d / 30d` 会重新拉接口
- 无数据窗口下 `failure_rate` 为 0 不是 NaN
- 环比：当前 > 上期，失败率/成本/时长 显示 ↑ 红；trace 数显示 ↑ 绿

### 告警（本次不落地，仅交付口径）
告警服务可直接对 `langfuse_traces` 发 InfluxQL：
- 失败率：`SELECT 100.0*SUM("is_failed")/COUNT("is_failed") FROM "one_month"."langfuse_traces" WHERE time > now() - 15m`
- 时长：`SELECT MEAN("latency_ms") FROM "one_month"."langfuse_traces" WHERE time > now() - 15m`

## 风险与假设

- **假设 1**：InfluxDB 读写是同一个 1.x 实例（与 `influx_adoption_service.py` 一致），RP 沿用 `one_month`。若实际是独立实例需改配置。
- **假设 2**：Java/Yjob Admin 侧会新增 `com.atticus.langfuse.LangfuseTraceCollectJob` Bean 并配置 cron（推荐 5 分钟）和 params（推荐 `{"lookback_minutes":10}`）；本仓库只负责 Python handler 注册 + 参数契约。
- **假设 3**：按用户说明，Langfuse trace 量级 **< 1w/天**（~7 条/分钟），即使 cron 设为 1 分钟一次也无压力。
- **假设 4**：`lookback_minutes >= cron 周期`（用户/Yjob Admin 侧保证）。若 Yjob 配成 `5m cron + lookback=1m` 会漏数据，但靠下一次窗口重叠也能兜回（前提是再调大 `lookback_minutes`）。
- **风险 1**：`is_failed` 判定依赖 `list_observations(level=ERROR)`，trace 整体超时但无 ERROR observation 会漏计；v1 接受此口径偏差。
- **风险 2**：`ReportStore.feedback_report` 和 `RequestLogStore.update_feedback` 都返回 `bool`，需改为 `Optional[dict]` 返回更新后的 doc（report_feedback 要拿 `trace_id` / `ticket_id` / `report_type`，chat feedback 要拿 `source` / `user_id`）；**两处都是侵入式改动**，需同步更新调用方类型标注，并确保 `ok is not None` 判定兼容原 `if ok:` 语义。
- **风险 3**：`get_executor()` 在 `scheduler_url` 未配置时返回 `None`（`executor/config.py::L41-L43`），本地开发环境 handler 不会触发——开发期手动调 `collect_window` 验证。
- **风险 4**：业务埋点失败**绝对不能影响主流程**——`metrics.*.emit` 内部必须 `try/except` 兜底，任何异常只打 log 不抛出。
- **风险 5**：error_class 归一化在 v1 是简单字符串匹配，精度有限；v2 可补更细致的分类（如结合 exception 类型继承树）。

## 实施顺序建议

为避免一次性改动过大，按依赖关系分 3 阶段实施（仍是一份 PR 或按顺序合并）：

1. **基础设施**：配置项 → `influx_writer` → `metrics/` 目录骨架 → `main.py` lifecycle
2. **Langfuse 主线**：`langfuse_trace_collector` → handler → 注册 → 读服务 → 路由 → 前端
3. **业务埋点**：
   - `metrics/report_feedback.py` + 侵入 `api/reports/routes.py`、`api/inspection/routes.py` 的 report 反馈路径 + `api/biz/biz.py::submit_feedback` 的 chat 反馈路径（报告类和对话类合入同一 measurement）
   - 配套改 `ReportStore.feedback_report` 和 `RequestLogStore.update_feedback` 的返回签名
   - `metrics/agent_error.py` + 侵入 3 处 `except Exception`

每阶段独立可验证，不互相阻塞。
