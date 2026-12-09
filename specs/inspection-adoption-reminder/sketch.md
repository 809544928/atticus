**Workspace**: `inspection-adoption-reminder`
**Created**: 2026-04-09
**Input**: 用户描述: "增加一个job用于扫描通知过去一段时间已出报告但未进行任何采纳的巡检报告，并退闭通知提醒巡检任务创建人完成采纳。特殊支持对指定时间段、指定任务的历史巡检报告进行批量的采纳通知提醒。"

---

## 目标

1. 新增 **Yjob 调度任务**：周期性扫描 `reports` 中 `report_type=inspection`、**已产出有效内容**、且 **`report_feedback` 仍为空**（未提交任何反馈）的文档，向对应 **巡检任务创建人**（`inspection_tasks.created_by`，邮箱，与现有 `sendWechatToSingle` 一致）发送企微提醒，引导其完成报告反馈。
2. 支持 **一次性批量提醒**：通过任务参数指定 **时间区间** 与可选 **task_id 列表**，对历史未采纳报告触发同一套扫描与通知逻辑（供补发、专项治理）。

## 推荐实现方案

### 判定规则（与现有采纳模型对齐）

- 数据源：`reports` 集合（见 `src/atticus/infra/report_store.py` 及 `specs/inspection-report-adoption-feedback/sketch.md` 约定）。
- **按 `ticket_id` 去重（核心）**：同一次巡检（同一个 `ticket_id`）可能因讨论迭代产出多个版本的报告。判定规则以 **`ticket_id` 粒度** 为准——只要该 `ticket_id` 下 **任意一条** 报告的 `report_feedback` **非空**（任意非空字符串即视为已反馈），整体不再提醒。具体实现：聚合 `$max` 判断 `strLenCP($ifNull(report_feedback,"")) > 0`。
- **已出报告**：`content` 非空（strip 后长度大于 0）；可选排除明显失败占位（如以 `[Error]` 开头）以减少误提醒，实现时若成本低可一并加上。
- **时间窗**：以 `created_at`（报告写入时间）落在 `[start, end)` 为准；与统计侧「报告产出」语义一致。同一 `ticket_id` 下只要有 **最早一条** 报告的 `created_at` 落在窗口内即纳入扫描。
- **可关联任务**：`task_id` 非空；用 `InspectionTaskStore.get_by_id`（`src/atticus/infra/inspection_store.py`）取任务，读取 `created_by` 作为收件人。若任务已逻辑删除或缺少 `created_by`，跳过并打日志。
- **退闭升级（escalation）**：每条巡检（`ticket_id` 粒度）最多提醒 **3 次**，时间节点基于 **最早报告的 `created_at`**：
  - 第 1 次：报告产出后 **30 分钟**
  - 第 2 次：报告产出后 **1.5 小时**（即第 1 次后 1 小时）
  - 第 3 次：报告产出后 **3.5 小时**（即第 2 次后 2 小时）
  一旦该 `ticket_id` 下任意版本已有非空 `report_feedback`，立即停止后续提醒。
- **实现机制**：在 `reports` 文档上（取同一 `ticket_id` 下最早那条，或单独字段均可）维护 `adoption_reminder_count`（int，已发送次数，默认 0）和 `adoption_reminder_last_sent_at`（datetime）。定时 Job 每次扫描时，对每条未采纳的 `ticket_id`，需同时满足 **两个条件** 才发送下一级提醒：
  1. **到达升级窗口**：`now >= created_at + escalation_minutes[reminder_count]`
  2. **距上次发送间隔足够**：`reminder_count == 0`（首次无需检查），或 `now >= last_sent_at + min_interval_minutes`
  判定示例：
  - `reminder_count == 0` 且 `now >= created_at + 30min` → 发第 1 次
  - `reminder_count == 1` 且 `now >= created_at + 1.5h` 且 `now >= last_sent_at + min_interval` → 发第 2 次
  - `reminder_count == 2` 且 `now >= created_at + 3.5h` 且 `now >= last_sent_at + min_interval` → 发第 3 次
  - `reminder_count >= 3` → 不再提醒
  配置项（**Yjob 未传 `escalationMinutes` / `minIntervalMinutes` 时生效**）：
  - `adoption_reminder_escalation_minutes`：退闭时间表（JSON 数组），默认 `[30, 90, 210]`，基于 `created_at` 的绝对偏移。
  - `adoption_reminder_min_interval_minutes`：两次提醒之间的最小间隔，默认 `20`（分钟）。防止因 Job 调度延迟、补发等导致多次提醒扎堆。
- **批量补发**（历史治理场景）：通过参数 `forceResend: true` 跳过计数和时间窗判断，对命中集中所有未采纳 `ticket_id` 各发一次提醒（不重置 `reminder_count`，只更新 `adoption_reminder_last_sent_at`）。

### 一键采纳落地页

通知消息中的一键采纳链接指向 **前端落地页**，进入后走正常登录流程，登录态就绪后自动触发采纳：

- **前端页面**：`frontend/src/pages/inspection/quick-adopt.tsx`（新建），对应路由 `/inspection/quick-adopt`。
  - URL 参数：`ticket_ids`（逗号分隔，支持单个或多个）。
  - 页面逻辑：
    1. 进入页面 → 框架自动走 Chidori Cookie 登录（与其他页面一致，未登录会跳登录页，登录后回跳回来）。
    2. 登录态就绪后，调用后端 **批量采纳接口**（见下方），一次性对所有 `ticket_id` 执行采纳。
    3. 显示结果列表：每个 `ticket_id` 对应一行，标明任务名、采纳结果（成功 / 已采纳 / 无报告 / 失败），附「查看报告」链接。
    4. 顶部汇总：「共 N 条，成功 X 条，已采纳 Y 条，失败 Z 条」。
    5. 提供「全部采纳」按钮（若有部分失败可重试）。
  - UI 极简：居中卡片，加载态 → 结果列表。
- **后端批量采纳接口**：`POST /atticus/inspection/reports/batch-adopt`（`src/atticus/api/inspection/routes.py`）。
  - Body：`{ "ticket_ids": ["tid1", "tid2", ...] }`。
  - 逻辑：对每个 `ticket_id`，查出最新一条 `report_type=inspection` 报告 → 若 `report_feedback` 不为 `"useful"` 则执行 `feedback_report(feedback="useful")`；返回每条的处理结果。
  - 鉴权：复用 `CurrentUser`（Cookie 登录态），`report_feedback_by` 记录实际登录用户。
- **链接拼接**（`src/atticus/services/inspection_adoption_reminder.py`）：
  - 单条巡检：`{atticus_admin_url}/inspection/quick-adopt?ticket_ids={ticket_id}`。
  - 聚合消息底部「全部一键采纳」：`{atticus_admin_url}/inspection/quick-adopt?ticket_ids={tid1},{tid2},...`。
  - 复用 `_app_public_base()`（`src/atticus/services/inspection_notify.py`）。

### 通知内容与通道

- 复用 `src/atticus/services/inspection_notify.py`：`send_inspection_notify(content, group_id=None, user_ids=[creator_email])`，与巡检完成通知一致走告警平台企微接口。
- 文案在 `src/atticus/services/inspection_adoption_reminder.py` 的 `_build_reminder_content` 中拼装；企微 Markdown 限制与 `build_inspection_notify_content` 相同。
- **按创建人聚合**，一条消息汇总该轮所有待提醒巡检，避免刷屏。
- **固定文案（无 reminder_level）**：不论第 1/2/3 次提醒，标题与正文语气一致；随数据变化的部分含任务名、条数、**报告产出时间**（北京时间 `YYYY-MM-DD HH:mm`，取自该 `ticket_id` 下最早报告的 `created_at`，用于区分同任务多次执行）。

  **统一结构**（1 条与多条相同，仅 `count` 与列表行数不同）：
  ```
  [Atticus] **巡检报告反馈提醒**
  > 您有 **{count}** 份巡检报告待处理，请查阅并反馈结果。
  **{任务名}** · 产出 {YYYY-MM-DD HH:mm}  📋 查看
  …（每行一条待提醒执行）
  ✅ 全部一键采纳
  ```

  仅 1 条时示例：
  ```
  [Atticus] **巡检报告反馈提醒**
  > 您有 **1** 份巡检报告待处理，请查阅并反馈结果。
  **日志异常扫描** · 产出 2026-04-09 22:30  📋 查看

  ✅ 全部一键采纳
  ```

- 标题中 `[Atticus]` 用 `<font color="info">` 与现有巡检完成通知一致。
- 每条一行：**任务名**、**产出时间**（北京时间）、📋 **查看**（`_inspection_history_url`）；底部统一 **✅ 全部一键采纳**（`ticket_ids` 含本消息内全部待提醒 `ticket_id`，单条时亦为该一个 id）。

### Job 形态（与现有 Executor 一致）

- 新增 Python handler 常量，例如 `INSPECTION_ADOPTION_REMINDER_JOB_CLASS_NAME = "com.atticus.inspection.InspectionAdoptionReminderJob"`（类名以 Java/Yjob 侧最终定义为准，与 `INSPECTION_JOB_CLASS_NAME` 用法一致，见 `src/atticus/infra/yjob_client.py`、`src/atticus/executor/handlers/inspection_handler.py`）。
- 在 `src/atticus/executor/handlers/` 新增 `inspection_adoption_reminder_handler.py`（或等价命名），`register` 中 `@executor.handler(...)`，内层 `run_on_main_loop` 调用异步扫描逻辑；在 `src/atticus/executor/handlers/__init__.py` 中注册。
- **Yjob cron 建议** `0 */10 * * * ?`（每 10 分钟一次）：退闭最短间隔 30min，10 分钟粒度能保证首次提醒延迟不超过 10 分钟。cron 可按实际需要调整。
- **Yjob 参数 JSON**（`ctx.get_params(dict)`）建议字段：
  - `escalationMinutes`：**退闭时间表**（正整数数组，单位分钟）。第 i 次提醒需满足 `now >= earliest_created_at + escalationMinutes[i-1]`；**数组长度即最多提醒次数**。支持类型：JSON 数组、`"[30,90,210]"` 字符串、`"30,90,210"` 逗号分隔。不传则使用配置 `adoption_reminder_escalation_minutes`，再默认 `[30, 90, 210]`。
  - `minIntervalMinutes`：两次提醒之间的最小间隔（分钟），不传则用配置 `adoption_reminder_min_interval_minutes`，默认 20。
  - `taskIds`：可选字符串数组；缺省表示不限制任务。
  - `lookbackHours`：定时模式扫描窗口，默认 6（只看最近 6 小时产出的报告；若拉长退闭，宜同步调大该值或改用 `start`/`end`）。
  - `forceResend`：批量补发时置 true，跳过退闭计数。
  - `start` / `end`：批量补发专用，覆盖 `lookbackHours` 自动计算。
- **本仓库无 Java Job 实现**：需在 **Yjob 应用**（与 `InspectionJob` 同应用）中增加对应 Bean Job，并在 Admin 配置 cron；Python 侧只负责消费调度。若团队希望完全免注册新类，可退化为「仅 API + 手动 trigger 已有通用 Mongo Job」——与现有 `MongoExecutionJob` 模式是否契合需单独评估，**首选仍与 Inspection 一致的专用 Bean**。

### 数据访问层

- `ReportStore`（`src/atticus/infra/report_store.py`）新增聚合方法，例如 `find_unadopted_ticket_ids_for_reminder(...)`，核心逻辑：
  1. `$match`：`report_type=inspection`、`content` 非空、可选 `task_id $in`、`created_at ∈ [start, end)`。
  2. `$group` by `ticket_id`：
     - `has_report_feedback: { $max: { $cond: [{ $gt: [{ $strLenCP: { $ifNull: ["$report_feedback", ""] } }, 0] }, 1, 0] } }`
     - `task_id: { $first: "$task_id" }`
     - `earliest_created_at: { $min: "$created_at" }`
     - `reminder_count: { $max: { $ifNull: ["$adoption_reminder_count", 0] } }`
  3. `$match`：`has_report_feedback == 0`；`reminder_count < len(escalationMinutes)`（已发满与退闭档位数相同次数则不再处理）。
  返回 `[{ticket_id, task_id, earliest_created_at, reminder_count, ...}]`。
- service 层（`run_adoption_reminder`）对每条结果，根据 **当前生效的 escalation 列表**（Job 参数优先）+ `reminder_count` + `min_interval` 判断是否到达下一档，仅对已到达的发送通知。
- 发送成功后对该 `ticket_id` 下 **最早一条** 报告 `$set adoption_reminder_count: count+1, adoption_reminder_last_sent_at: now`（只更新一条即可，聚合时取 `$max`）。
- **批量补发**（`forceResend`）：跳过 `reminder_count` 和时间窗判断，各发一次，仅更新 `adoption_reminder_last_sent_at`，不递增 `reminder_count`。

### 可选：管理 API

- 若不希望仅依赖 Yjob 控制台填参数，可增加 **仅管理员 / system_editor** 可调的 `POST`（例如 `src/atticus/api/inspection/routes.py`）触发同一异步逻辑或直接调用 service，body 与上述 JSON 对齐；权限模式对齐 `_is_system_editor` / `_can_operate`（`src/atticus/api/inspection/routes.py`）。

## 相关改动 & 步骤

1. `src/atticus/services/inspection_adoption_reminder.py`（新建）— 核心逻辑：解析参数、查询 reports（ticket_id 粒度去重 + 退闭计数判断）、**固定文案**拼装通知（无 `reminder_level`）、含一键采纳落地页链接、按创建人聚合、调用 `send_inspection_notify`、更新 `adoption_reminder_count / last_sent_at`。
2. `src/atticus/infra/report_store.py` — 采纳提醒专用聚合查询 + 批量更新提醒计数字段。
3. `src/atticus/infra/config_definitions.py` — 新增 `adoption_reminder_escalation_minutes`（默认 `[30, 90, 210]`）、`adoption_reminder_min_interval_minutes`（默认 `20`）。
4. `src/atticus/executor/handlers/inspection_adoption_reminder_handler.py`（新建）+ `src/atticus/executor/handlers/__init__.py` — 注册 Yjob handler。
5. `src/atticus/infra/yjob_client.py` — 可选：新增 `create_inspection_adoption_reminder_job`，便于运维创建定时任务。
6. `src/atticus/api/inspection/routes.py` + `src/atticus/models/inspection_schemas.py` — 新增 `POST /reports/batch-adopt` 批量采纳接口及请求/响应模型。
7. `frontend/src/pages/inspection/quick-adopt.tsx`（新建）— 一键采纳落地页，支持单个或批量 `ticket_ids`，登录后自动调用批量采纳接口。
8. `frontend/src/resources/inspection.ts` — 新增 `batchAdoptReports` 资源方法。
8. （可选）`src/atticus/api/inspection/routes.py` — 批量触发 HTTP 接口（管理员用）。
9. **仓库外**：Yjob Java 侧新增 Job 类并配置 cron；文档中写清默认 params 示例。

## 验证方式

**退闭升级**：
- 报告 `created_at` 为 T，Job 在 T+30min 首次扫到 → 发第 1 次提醒，`reminder_count` 从 0 → 1。
- Job 在 T+1h 扫到 → `reminder_count==1` 但 `now < created_at + 1.5h` → 跳过。
- Job 在 T+1.5h 扫到 → `now >= created_at + 1.5h` 且 `now - last_sent_at >= min_interval(20min)` → 发第 2 次提醒，`reminder_count` 1 → 2。
- Job 在 T+3.5h 扫到 → `now >= created_at + 3.5h` 且 `now - last_sent_at >= 20min` → 发第 3 次提醒，`reminder_count` 2 → 3。
- 之后扫到 → `reminder_count >= 3` → 不再提醒。

**最小间隔保护**：
- 假设第 1 次因 Job 延迟在 T+85min（接近 1.5h）才发出，则第 2 次虽然 `now >= created_at + 1.5h`，但 `now - last_sent_at < 20min` → 跳过，下一轮 Job（10min 后）再检查时满足 → 发出。避免两次推送扎堆。

**反馈中断升级**：
- 任意一次提醒后，用户提交任意非空 `report_feedback`（有用 / 待改进等）→ 后续扫描命中集排除该 `ticket_id`。

**ticket_id 去重**：
- `ticket_id=T1` 下任一条报告已有非空 `report_feedback` → 该 `ticket_id` 不在命中集中。

**一键采纳落地页（单条）**：
- 点击单条一键采纳链接（`ticket_ids=T1`）→ 未登录跳登录 → 回跳 → 自动采纳 → 显示「采纳成功」+ 查看报告。
- 已采纳 → 显示「该报告已采纳」（幂等）。

**一键采纳落地页（批量）**：
- 聚合消息底部「全部一键采纳」链接（`ticket_ids=T1,T2,T3`）→ 登录后 → 批量采纳 → 显示结果列表（成功 2、已采纳 1）。
- 部分失败时可点「重试失败项」。

**聚合消息**：
- 同创建人多个不同 `ticket_id` 的未采纳巡检（同轮次到达提醒窗口）：仅 1 条聚合消息，每条巡检各有独立的一键采纳链接。

**批量补发**：`forceResend=true` + 指定 `start/end/taskIds` → 命中历史未采纳巡检各发一次，不影响 `reminder_count`。

## 假设与技术风险

- **假设**：创建人邮箱与告警平台 `sendWechatToSingle` 所需 `userIds` 一致（与巡检任务创建链路相同，`src/atticus/services/inspection_service.py`）。
- **假设**：讨论产出的巡检报告在上下文中带有 `task_id`，`write_report` 会写入 `reports.task_id`（`src/atticus/tools/report/tools.py`）；极老数据若缺 `task_id` 将无法归因创建人，只能跳过或后续单独治理。
- **风险**：一键采纳链接可被转发给他人，但落地页走正常登录鉴权，`report_feedback_by` 记录的是实际登录用户邮箱，可追溯。
- **风险**：首次退闭提醒（30min）与巡检完成通知时间较近 —— 可接受，因为完成通知是「巡检已完成」的通知，退闭提醒是「请采纳」的催促，语义不同；如需拉开间距可将首次升级从 30min 调大。
- **风险**：Java Job 与 Python handler 类名、部署版本需同步上线，否则调度无入口。
