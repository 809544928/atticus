---
type: tech-doc
summary: 巡检任务模型的状态语义：burstConfig(用户配置)与burstState(系统运行时)分写、autoAdoption 的 baseline_cutoff 触发、runMode/adoptionSource 统计口径
sources:
- src/atticus/models/inspection_schemas.py#BurstConfigItem
- src/atticus/models/inspection_schemas.py#BurstStateItem
- src/atticus/models/inspection_schemas.py#UpdateTaskBody
- src/atticus/models/inspection_schemas.py#InspectionHistoryItem
links:
- services/inspection/auto-adoption.md
- services/inspection/task-lifecycle.md
hash: 17427f5c140c1d7f7a9f0c6ec30cb6bf5d5dd33aa5d36c4751bd4dfc8dea6bc7
---
巡检任务（`InspectionTaskItem`）模型中承载状态语义的几组字段。普通配置字段（name / cron / notify*）从代码直读即可，本页只沉淀容易踩坑的状态划分与跨字段语义。

## 用户配置 vs 系统运行时：burstConfig / burstState

"持续触发"（burst）拆成两个对象，**写入方不同**：

- `BurstConfigItem`（`burstConfig`）：用户配置，静态。`enabled` / `intervalMinutes` / `durationMinutes` / `cron`（`cron` 优先于 `intervalMinutes`）/ `yjobJobId`。
- `BurstStateItem`（`burstState`）：系统写入的运行时状态。`active` / `startedAt` / `expiresAt` / `triggeredBy` / `executedCount`。

修改巡检相关流程时不要把这两者混写：用户表单只应触及 `burstConfig`，调度/触发逻辑只应推进 `burstState`。`TriggerBurst` 接口的 `status` 反映状态机判定结果（`already_active` / `not_enabled` / `no_job` / `not_found` 等）。

## 自动采纳与 baseline_cutoff

`autoAdoptionEnabled`（默认 `True`）表示"同版本未劣化时系统自动点赞"。关键约束记录在 `UpdateTaskBody.autoAdoptionEnabled` 的描述里：该字段由 `false -> true` 的过渡会触发 `baseline_cutoff` 标记——即重新开启自动采纳时会设一个基线切点，避免历史报告被回溯自动采纳。`autoAdoptionMeta` 记录最近一次自动反馈状态操作的人与时间。

## 反馈来源与运行模式

`reportFeedback` 取值 `useful` / `not_useful` / `null`；`adoptionSource` 区分该反馈是 `auto`（系统自动）还是 `manual`（人工），且仅在 `reportFeedback` 存在时有值。`runMode` 区分 `scheduled`（正式定时）与 `manual`（试跑），用于把试跑数据与正式巡检数据分开统计。这两个字段共同决定一条巡检历史在质量统计里如何被计入。

## 报告反馈的迁移

报告反馈相关 schema（`ReportFeedbackBody` / `ReportFeedbackResponse`）的定义已迁到 `report_schemas.py`，`inspection_schemas.py` 仅 re-export 兼容旧接口（`AdoptReportBody` / `AdoptReportResponse` 是别名）。新代码应直接引用 `report_schemas`。
