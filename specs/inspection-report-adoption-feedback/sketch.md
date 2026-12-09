**Workspace**: `inspection-report-adoption-feedback`
**Created**: 2026-04-09
**Input**: 用户描述: "为自动巡检报告增加采纳反馈机制，并在监控统计的巡检统计下增加相关指标，注意区分采纳的报告版本"

**产品约定**:

- **反馈统一为 `report_feedback`**：在 `reports` 文档上记录 `report_feedback`（`"useful"` / `"not_useful"` / 无），`report_feedback == "useful"` 等价于「采纳」。不再使用独立的 `adopted` 字段。
- `request_logs.feedback` 是对单次对话/执行的反馈，与报告反馈独立。
- 反馈标记在 `**reports`** 文档上，因为讨论产出的新报告有独立 `trace_id`，与 `request_logs` 不是 1:1 映射。

---

## 背景

- 巡检执行（`source=inspection`）写一条 `request_logs`（`trace_id=A`）+ 一条 `reports`（`trace_id=A, ticket_id=A`）。
- 巡检讨论（`source=inspection_discuss`）每轮 `/chat/send` 生成**新 `trace_id=B`**，原始巡检 trace 作为 `**ticket_id=A**` 传递。讨论中若触发 `write_report`，则在 `reports` 插入新行 `(trace_id=B, ticket_id=A, report_type="inspection")`。
- 因此同一个 `ticket_id` 下可以有**多条 reports**，按 `created_at` 排序就是版本序列。`get_latest_report(ticket_id, ["inspection"])` 已是按 `created_at DESC` 取最新。
- `request_logs` 与 `reports` **不是完全映射**：不是每轮讨论都会产出报告。

## 目标

1. 在 `**reports`** 文档上记录反馈状态（`report_feedback`），用户在巡检历史详情中可对**某一版报告**标记「👍 有用」或「👎 待改进」。`useful` 视为采纳。
2. 在**监控统计 → 巡检统计** Tab 中增加采纳指标，支持按报告版本（第 N 版）分布。

## 推荐实现方案

### 反馈落在 `reports` 上

在 `reports` 文档上使用字段：

- `report_feedback`: str（`"useful"` / `"not_useful"` / 无）
- `report_feedback_at`: datetime
- `report_feedback_by`: str（邮箱，与 `CurrentUser.mail` 一致）

`report_feedback == "useful"` 等价于采纳，用于统计和前端兼容。同一个 `ticket_id` 下**允许多条** reports 同时处于 `report_feedback="useful"`（每条报告独立反馈，互不影响）。

取消反馈：`$unset report_feedback / report_feedback_at / report_feedback_by`。

> **已废弃**：`adopted` / `adopted_at` / `adopted_by` / `ever_adopted` 字段不再写入和读取，统计和 API 全部基于 `report_feedback`。

### 版本号

**不持久化，全部动态计算**。同一 `ticket_id + report_type` 下 reports 按 `created_at ASC` 排序，序号 1, 2, 3… 即为版本号。

- **API 层**（列表/详情）：批量查出 reports 后，在 Python 侧按 `ticket_id` 分组、`created_at` 排序赋序号。同一 ticket 下 reports 通常个位数，开销可忽略。
- **统计聚合**：Mongo 管道用 `$setWindowFields` 按 `(ticket_id, report_type)` 分区、`created_at ASC` 排序，`$rank` 算版本序号，再按序号 `$group`。

不持久化的好处：`create_report` 无需改动，无并发写入风险，无历史数据迁移。

### API

- **反馈路由**：`POST /atticus/inspection/reports/{report_id}/feedback`
Body: `{ "feedback": "useful" | "not_useful" | "none" }`
逻辑：校验 report 存在且 `report_type="inspection"` → 对该条 report 设置/清除 `report_feedback` 字段，不影响同 ticket 下其它报告。需鉴权（`CurrentUser`）。
- **扩展只读模型**：`InspectionHistoryItem`（`src/atticus/models/inspection_schemas.py`）增加：
  - `reportVersion`: int（第几版，从 1 开始）
  - `totalReportVersions`: int（该 ticket 共几版报告）
  - `adopted`: bool（`report_feedback=="useful"` 时为 True，兼容前端）
  - `reportFeedback`: str（`"useful"` / `"not_useful"` / null）
- **详情接口**（`get_history_detail`）：已有 `ReportStore.get_latest_report(trace_id, ...)` 逻辑，改为也返回反馈状态与版本序号。若历史记录缺少 report 则自动补建。
- **列表接口**（`list_history`）：批量查 reports 填充摘要字段（反馈状态、当前最新版号），用 `ticket_id in [...]` 批量查，避免 N+1。

### 监控统计

在 `StatsStore.realtime_inspection_stats`（`src/atticus/infra/stats_store.py`）中增加一路对 `**reports`** 的聚合（与现有 6 路 `asyncio.gather` 并行）：

条件：`report_type="inspection"` 且 `report_feedback="useful"` 且 `created_at ∈ [start, end)`。

指标：

- `**total_reports**`：区间内产出的巡检报告总数。
- `**adopted_reports**`：上述产出中 `report_feedback="useful"` 的报告数。
- `**adopted_ticket_count**`：区间内有至少一条 `report_feedback="useful"` 报告的**去重 ticket 数**。
- `**adoption_rate`**：`adopted_reports / total_reports`。
- `**adoption_by_version**`：先用 `$setWindowFields` 按 `(ticket_id, report_type)` 分区、`created_at ASC` 排序算 `$rank` 作为版本号，再按版本号 `$group`，返回 `[{ version: 1, count: N }, { version: 2, count: M }, ...]`，含每版的采纳率和采纳占比。

Schema：`InspectionStatsMetrics`（`src/atticus/models/dashboard_schemas.py`）新增嵌套 `InspectionAdoptionStats`（`total_reports`、`adopted_reports`、`adopted_ticket_count`、`adoption_rate`、`by_version`、`adoption_task_ranking`）+ `InspectionAdoptionByVersionItem`（`version`、`count`、`label`、`adoption_rate`、`adopt_share`）+ `InspectionTaskAdoptionRankItem`。

路由组装：`dashboard_inspection_stats`（`src/atticus/api/dashboard/routes.py`）填入新字段。

### 前端

- `frontend/src/pages/inspection/history.tsx`：
  - 详情面板展示当前报告版本号（紧凑样式，位于反馈按钮左侧）。
  - **反馈按钮**：👍 有用 / 👎 待改进，调用 `POST /reports/{report_id}/feedback`；现有「有用」按钮（`request_logs.feedback`）保留不动。
  - 列表标签：「有用」(绿色) / 「待改进」(橙色)。
  - traceId 支持选中复制。
  - 巡检指令收起时支持滚动查看。
- `frontend/src/pages/dashboard/index.tsx` 巡检统计 Tab：
  - 漏斗图（报告产出 → 已采纳）+ 版本分布卡片（含采纳率、采纳占比）。
  - 底部「巡检任务采纳排行」可排序表格（Top 10，支持按巡检次数/报告数/采纳率/首版采纳率/平均耗时排序）。
- `frontend/src/resources/inspection.ts`：`reportFeedback` 资源方法。

## 相关改动 & 步骤

1. `src/atticus/infra/report_store.py` — 新增 `feedback_report(report_id, feedback, feedback_by)` 方法（设置 `report_feedback`/`report_feedback_at`/`report_feedback_by`）；新增按 `ticket_id` 批量查 reports 的方法（供列表填充版本号与反馈状态）；`ensure_indexes` 加 `(report_type, report_feedback, report_feedback_at)` 索引。`create_report` 支持可选 `created_at` 参数（供历史补建使用原始时间）。
2. `src/atticus/api/inspection/routes.py` — 新增 `POST .../reports/{report_id}/feedback`；扩展 `_doc_to_history_item` 以返回版本号与反馈状态；`adopted` 从 `report_feedback == "useful"` 推断。详情接口支持自动补建历史缺失的 report。新增 `POST /reports/batch-adopt` 批量采纳接口（内部调用 `feedback_report`）。
3. `src/atticus/models/inspection_schemas.py` — 扩展 `InspectionHistoryItem`（`reportFeedback`、`adopted` 兼容字段）；新增 `ReportFeedbackBody` / `ReportFeedbackResponse` 请求模型。
4. `src/atticus/infra/stats_store.py` — `realtime_inspection_stats` 增加 reports 聚合 pipeline，全部基于 `report_feedback: "useful"` 而非 `adopted`。
5. `src/atticus/models/dashboard_schemas.py` — 新增 `InspectionAdoptionStats` + `InspectionTaskAdoptionRankItem`，嵌入 `InspectionStatsMetrics`。
6. `src/atticus/api/dashboard/routes.py` — 组装采纳指标与任务排行。
7. 前端：history 反馈按钮 + 版本样式 + dashboard 漏斗/排行 + resource 层。

## 验证方式

- 首次巡检执行后，详情显示 `reportVersion=1`，无反馈状态。
- 讨论产出新报告后，详情（取最新）显示 `reportVersion=2`，`totalReportVersions=2`。
- 对第 2 版点「👍 有用」→ `report_feedback="useful"`；再对第 1 版点「👍 有用」→ 两版均 useful（互不影响）。
- 对第 2 版点「👎 待改进」→ 第 2 版变为 `not_useful`，第 1 版不受影响。
- 再次点击已选中的反馈按钮 → 取消反馈（`report_feedback` 清除）。
- 统计：时间窗内 `report_feedback="useful"` 的报告按版本号分组计数正确。
- 非巡检场景（告警）的 feedback / 采纳逻辑不受影响。
- 历史无 report 的巡检记录，打开详情时自动补建 report，可正常反馈。

## 假设与技术风险

- **假设**：同一 ticket 下允许多条报告同时被标记 useful（非互斥），每条独立操作。
- **假设**：版本序号不持久化，全部按 `created_at ASC` 动态计算；同一 ticket 下 reports 数量很少，性能无压力。
- **历史兼容**：历史 reports 无 `report_feedback` 字段，读时缺省视为无反馈（无迁移成本）。旧 `adopted` 字段不再读写，可后续按需清理。
- **风险**：列表批量查 reports 需索引 `(ticket_id, report_type)`，已在 `ensure_indexes` 中覆盖。
- MongoDB 版本为 8.0，`$setWindowFields` 可直接使用。

