**Workspace**: `inspection-trial-vs-prod-auto-adoption`
**Created**: 2026-04-24
**Input**: 用户描述: "1. 区分试跑和正式数据，页面显示区分+反馈统计数据也区分；2. 支持同版本默认点赞（假如用户未更新 prompt，且正式巡检时间未出现严重劣化，则默认点赞，加快数据回收），用户可选择关闭/开启；3. 一旦用户未更改，且巡检时间出现严重劣化，告警提示用户（发一条通知），并停止默认点赞"

---

## 目标

围绕巡检（`source=inspection`）做三件事：

1. **试跑 vs 正式 区分**：在 `request_logs` / `reports` 上标 `run_mode`，巡检历史页支持 Tag 展示与筛选；默认点赞与劣化告警**仅针对正式数据**。（Dashboard 统计的拆列/筛选留待后续独立 sketch）
2. **同版本默认点赞**：新增 `inspection_auto_adoption_job`，周期扫描未反馈的正式巡检报告；同版本（`instruction + agent_name` 哈希）历史耗时**未严重劣化**时自动 `report_feedback=useful`，任务级开关默认开。
3. **严重劣化告警 + 暂停默认点赞**：连续 2 次 `duration_ms > baseline_avg × 1.5` 时，暂停默认点赞（`auto_adoption_enabled=false`）+ 发企微通知，仅**手动恢复**；恢复时通过 `baseline_cutoff` 标记封印旧样本，从下一次正式执行起重建 baseline。

副产物：预留后续独立 sketch 下线 `inspection_adoption_reminder_job`（本次不做，仅在本 sketch 落地后观察再评估）。

---

## 术语

- **正式 (scheduled)**：Yjob cron 调度的巡检执行
- **试跑 (manual)**：其余全部入口（UI 试跑按钮、Harness 模拟等）
- **同版本**：`sha256(instruction + agent_name)`；`model` 不计入（默认跟 agent 走）
- **baseline_avg**：同 task + 同版本 + 正式 近 N=10 次成功执行的 `duration_ms` 均值
- **严重劣化**：同 task、同版本、正式执行，**连续 2 次** `duration_ms > baseline_avg × 1.5`

---

## 推荐方案

### 1. 数据模型变更

#### 1.1 `inspection_tasks` 仅新增一个字段

| 字段 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `auto_adoption_enabled` | bool | `true` | 唯一状态字段。同时承载"用户开关"与"系统因劣化暂停"两层语义。劣化触发 → `false`；用户手动恢复 → `true` |

不引入 `auto_adoption_suspended / suspended_at / suspended_reason / degradation_baseline_ms` 等状态机字段，简化任务表。

#### 1.2 `request_logs.metadata` 新增字段（仅 `source=inspection` 时）

| 字段 | 类型 | 产生时机 | 说明 |
|---|---|---|---|
| `run_mode` | `"scheduled" \| "manual"` | log 创建时 | Yjob 入口 `scheduled`；其它入口 `manual` |
| `instruction_hash` | str | log 创建时 | `sha256(instruction + agent_name)`，不随执行结果变化 |
| `duration_ms` | int | `update_answer` 时 | `updated_at - timestamp`（毫秒），负值或异常落 null |
| `baseline_cutoff` | `true \| 缺省` | 任务 `auto_adoption_enabled` 从 `false` 翻到 `true` 时，写入该任务最近一条 scheduled log | **封印语义**：Baseline 聚合遇到 cutoff 即停；该条及更旧的同版本样本全部弃用 |

#### 1.3 `reports` 新增字段

| 字段 | 类型 | 说明 |
|---|---|---|
| `run_mode` | `"scheduled" \| "manual"` | 从 request_logs 冗余一份，便于聚合统计过滤 |
| `adoption_source` | `"auto" \| "manual" \| null` | `report_feedback="useful"` 时记录点赞来源；未采纳时为 null |

历史存量数据缺失字段一律按**缺省值**处理：
- `run_mode` 缺失 → 视为 `scheduled`（保留历史统计连续性）
- `duration_ms` 缺失 → 不参与 baseline 计算（`auto-adopt job` 跳过）
- `adoption_source` 缺失 → 既有 `report_feedback` 的视为 `manual`，无 feedback 的视为 null

### 2. Auto-Adoption Job（新建）

**形态**：新建 Yjob handler，与现有巡检 job 同应用，通过 Java Bean + Python handler 配对调度。

**cron**：每 5 分钟（`0 */5 * * * ?`）。

**参数**（`ctx.get_params(dict)`，均可覆盖配置；参数不传时走 `src/atticus/infra/config_definitions.py` 中对应配置项的默认值）：

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `lookbackMinutes` | int | 30 | 扫描窗口（分钟）。Job 高频执行，只处理近 30 分钟内产出的报告；更老的未处理报告视为遗漏，不再追溯 |
| `maxSampleCount` | int | 10 | baseline 样本数 N |
| `degradationRatio` | float | 1.5 | 劣化倍数阈值 |
| `consecutiveCount` | int | 2 | 连续劣化判定次数 |
| `notifyOnDegradation` | bool | `true` | **劣化导致自动关闭默认反馈时，是否发企微通知用户**。`false` 时仅 `$set auto_adoption_enabled=false`，不走通知链路。用于静默观察或灰度期 |

> 窗口 30 分钟的含义：Job 每 5 分钟跑一次，配合 `adoption_source` 缺省过滤，一个巡检报告产出后有 ~6 次 Job 机会处理。若 Job 停机 > 30 分钟，遗漏的报告不会被 retroactively 处理——这是可接受的权衡，避免无限追溯历史。

**扫描命中集**（在 `reports` 上聚合）：
```
report_type == "inspection"
AND run_mode == "scheduled"
AND report_feedback 字段缺省（用户未反馈）
AND adoption_source 字段缺省（Job 未处理过）
AND created_at ∈ [now - lookbackMinutes, now)
AND content 非空且不以 "[Error]" 开头（排除失败执行）
```

**单条处理逻辑**：
1. Join `request_logs`（`trace_id`）取 `instruction_hash / duration_ms`
2. Join `inspection_tasks`（`task_id`）取 `auto_adoption_enabled / notify_group / notify_persons / created_by`
3. `auto_adoption_enabled == false` → 跳过（既不采纳也不告警，避免骚扰）
4. 计算 baseline（见下）
5. 若样本数 < 3（样本不足）→ 直接 auto-adopt（数据回收优先）
6. 若 `duration_ms > baseline_avg × degradationRatio` 且**前一次正式执行也劣化** → 进入劣化流程
7. 否则 → auto-adopt

**baseline 计算**（同 task + 同 instruction_hash + run_mode=scheduled；**排除失败执行**，与扫描命中集同口径）：
```
sort timestamp DESC, limit N+1
for log in 结果（从新到旧）:
    if log.metadata.baseline_cutoff is True:
        break                              # 封印点：它及更旧的全部弃用
    if log.answer 以 "[Error]" 开头:
        continue                           # 失败执行不纳入 baseline
    if log.metadata.duration_ms 有效:
        samples.append(duration_ms)
    if len(samples) >= N:
        break
baseline_avg = mean(samples) if len(samples) >= 3 else None
```

> 样本不足（`< 3`）时兜底 auto-adopt 的效果：新 `instruction_hash` 的前若干次（具体是 `maxSampleCount - 3 + 1` 次执行形成 3 个样本前）会**直接默认点赞**，不做劣化判定。换个 prompt 后**不会**因样本不足导致好几天失去默认点赞。

**auto-adopt 动作**：调 `ReportStore.feedback_report(report_id, feedback="useful", feedback_by="system:auto-adoption")`，同时 `$set adoption_source="auto"`。

**劣化流程**：
1. 本条报告不 auto-adopt（保留空反馈，留给用户手动评估）
2. `$set inspection_tasks.auto_adoption_enabled = false`
3. 若 `notifyOnDegradation == true` → 调 `send_inspection_notify(content, group_id=task.notify_group, user_ids=[task.created_by] + task.notify_persons)`；否则跳过通知步骤，仅记录一条 warning 级日志（`logger.warning("auto_adoption suspended silently, task_id=%s", task_id)`），便于事后追查。文案模板：
   ```
   [Atticus] **巡检耗时显著劣化，已暂停默认点赞**
   > 任务：**{name}**
   > 本次 {cur_s}s，同版本历史均值 {avg_s}s（+{pct}%）
   > 已连续 2 次超过阈值（×1.5），请评估报告质量。
   📋 [查看报告]({history_url}) / 🔧 [打开任务编辑]({task_edit_url})
   ```
   - `history_url`：`{atticus_admin_url}/inspection/history?taskId={task_id}&traceId={trace_id}`
   - `task_edit_url`：`{atticus_admin_url}/inspection?taskId={task_id}`（现有路由，打开任务详情抽屉，用户在里面切 `autoAdoptionEnabled=true` 走 PATCH 即触发 cutoff + 恢复）
   - 标题沿用 `<font color="info">[Atticus]</font>` 风格，与现有巡检完成通知一致
   - 公共 URL 复用 `_app_public_base()`（见 `src/atticus/services/inspection_notify.py`）

**幂等**：扫描条件要求 `adoption_source` 缺省；劣化触发后 `enabled=false`，后续命中也被第 3 步拦截，天然防重。

### 3. `baseline_cutoff` 触发机制

**唯一触发点**：`auto_adoption_enabled` 从 `false` 翻到 `true`。两个入口：

1. `POST /inspection/tasks/{task_id}/auto-adoption/resume`（新增）
2. `PATCH /inspection/tasks/{task_id}` 且 body 含 `autoAdoptionEnabled=true`（之前为 false）

两条路径都调用同一辅助函数：

```python
async def _mark_latest_scheduled_log_cutoff(task_id: str) -> None:
    await request_logs.update_one(
        {"metadata.task_id": task_id,
         "source": "inspection",
         "metadata.run_mode": "scheduled"},
        {"$set": {"metadata.baseline_cutoff": True}},
        sort=[("timestamp", -1)],
    )
```

找不到（任务从未被调度过）→ no-op，下次执行扫不到 cutoff 自然从头算，符合预期。

**Instruction 变更**：`instruction_hash` 变化天然形成独立 epoch（baseline 聚合 filter 会排除旧 hash 的 log），不需要写 cutoff。

### 4. 执行链路改动

`src/atticus/executor/handlers/inspection_handler.py::_run_inspection`：

- log 创建前计算 `instruction_hash = sha256((instruction.strip() + "|" + agent_name.strip()).encode()).hexdigest()`（`strip()` 规范化，避免用户尾部加删空格/换行导致 hash 抖动；`model` 当前**不**纳入 hash）
- `log_request` 扩展为接受 `run_mode / instruction_hash` 进 `metadata`（Yjob handler 传 `scheduled`）
- `update_answer` 调用处补 `duration_ms = int((now - log.timestamp).total_seconds() * 1000)`，异常/缺失不阻塞主流程；**正常和失败（`[Error]` 分支）均写入**，baseline 计算层通过 "answer 以 [Error] 开头" 过滤失败样本
- `create_report` 透传 `run_mode`
- `write_report` 工具同步透传 `run_mode`（从 `context["run_mode"]` 读取；`build_agent_run_context` 将 `run_mode` 放入 context）

`src/atticus/api/inspection/routes.py::trigger_task`：调用 `_run_inspection` 时**传 `run_mode="manual"`**。

### 5. 巡检 API 改动

| 动作 | 位置 | 说明 |
|---|---|---|
| 新增 | `POST /inspection/tasks/{task_id}/auto-adoption/resume` | 设 `auto_adoption_enabled=true` + 写 cutoff；鉴权对齐任务编辑 `_can_operate`（即 `created_by` 本人 或 system_editor，见 `src/atticus/api/inspection/routes.py`） |
| 扩展 | `PATCH /inspection/tasks/{task_id}` | body 支持 `autoAdoptionEnabled`；检测 false→true 时调 `_mark_latest_scheduled_log_cutoff` |
| 扩展 | `POST /inspection/tasks/{task_id}/trigger` | 内部传 `run_mode="manual"`；**不检查 `auto_adoption_enabled`**，试跑在任何状态下都能发起（试跑不走 auto-adopt 流程，天然安全） |
| 扩展 | `GET /inspection/history` | Query `runMode`；响应项补 `runMode / adoptionSource` |
| 扩展 | `GET /inspection/history/{traceId}` | 响应补 `runMode / adoptionSource` |

模型扩展：
- `InspectionTaskItem`：`autoAdoptionEnabled: bool`
- `InspectionHistoryListItem` / `InspectionHistoryItem`：`runMode: "scheduled"|"manual"`、`adoptionSource: "auto"|"manual"|null`、`durationMs: int | null`（直出 `request_logs.metadata.duration_ms`，用于前端优先读取；存量数据缺失则为 null，前端走兜底计算）
- 新增 `AutoAdoptionResumeResponse`

### 6. Dashboard / 统计改动

> **本次不做**。Dashboard 的 `runMode` 筛选、采纳拆列（manual / auto）、暂停任务卡片、劣化事件统计等全部留到后续独立 sketch 再推进。本 sketch 落地后，存量 Dashboard 的采纳率指标**会自动包含**自动点赞的报告（因为 auto-adopt 也写 `report_feedback=useful`），需要在后续 Dashboard 专项 sketch 中明确是否要分拆、以何种默认视图展示，避免运营指标突变时没有预期。

### 7. 前端改动

`frontend/src/pages/inspection/index.tsx`（任务列表/编辑）：
- 编辑抽屉新增 Switch：**默认点赞**（`autoAdoptionEnabled`），tooltip 简短说明机制
- 任务行：当 `autoAdoptionEnabled=false` 时展示橙色徽标 "⚠ 默认点赞已关闭"，点击 popover 展示说明 + **一键恢复** 按钮（调 resume 接口）
- 支持 URL 参数 `?taskId={task_id}` 自动打开对应任务编辑抽屉（用于企微通知 deeplink 跳转）

`frontend/src/pages/inspection/history.tsx`：
- 列表每行加来源 Tag：**定时**（蓝）/ **试跑**（灰）
- 顶部筛选器：来源多选（默认都选）
- 详情反馈区：若 `adoptionSource="auto"`，反馈按钮上方显示浅色 hint "已默认采纳（可撤回）"
- **耗时显示调整**（`getDuration` 函数）：
  1. 若 `item.durationMs` 有值 → 格式化展示（`<60s` 显示 `Xs`；`≥60s` 显示 `XmYs`；`≥1h` 显示 `XhYm`）
  2. 无 `durationMs`（存量数据），且已完成（`answer` 非空）→ 用 `updatedAt - timestamp` 兜底计算
  3. 还在执行中（`!answer`）→ 显示 `/`（而不是当前的 `0s` 或空串）

`frontend/src/resources/inspection.ts`：
- 新增 `resumeAutoAdoption({taskId})`
- 扩展 history 列表项、详情、任务项类型

### 8. 下线 `inspection_adoption_reminder`（**推后处理，不在本 sketch 范围**）

`reminder` 的"催采纳"职责在本 sketch 落地后被 auto-adoption 的默认点赞覆盖，但**本次不删 Python 代码**：

- **本 sketch 落地时**：Python 侧 `inspection_adoption_reminder_*` 保持原状（代码、handler 注册、config 项、yjob_client 常量都不动）；只要 Yjob 侧 cron 没停，它会继续跑但实际上命中集会被 auto-adoption 先于它处理——影响可控
- **后续独立清理**：等线上观察 1~2 周、确认 auto-adoption 稳定后，再起一个单独的 chore sketch 做完整下线，包含：
  - Yjob 应用侧下线 `InspectionAdoptionReminderJob` Bean + cron（**仓库外**）
  - 删除 Service / Handler / Handler 注册 / config 项 / yjob_client 常量
  - `POST /inspection/reports/batch-adopt` 接口 + `frontend/src/pages/inspection/quick-adopt.tsx` 一键采纳落地页是否保留，届时决定
- `reports` 文档的 `adoption_reminder_count` / `adoption_reminder_last_sent_at` 字段，本 sketch 不写、不读、不删，留给后续清理 sketch 统一处理

---

## 相关改动 & 步骤

### 新增文件

1. `src/atticus/services/inspection_auto_adoption.py` — 核心 Service：命中集聚合、baseline 计算、auto-adopt / 劣化流程、通知拼装
2. `src/atticus/executor/handlers/inspection_auto_adoption_handler.py` — Yjob handler，`@executor.handler(INSPECTION_AUTO_ADOPTION_JOB_CLASS_NAME)`
3. `specs/inspection-trial-vs-prod-auto-adoption/sketch.md`（本文档）

### 修改文件

**后端 - 基础层**
- `src/atticus/infra/database.py::RequestLogStore.log_request` — 接受 `run_mode / instruction_hash`，写 `metadata`
- `src/atticus/infra/database.py::RequestLogStore.update_answer` — 读出 log 后计算 `duration_ms`，与 `answer` 一起 `$set`
- `src/atticus/infra/database.py::RequestLogStore.list_inspection_logs` — 支持 `run_mode` 过滤参数
- `src/atticus/infra/report_store.py::create_report` — 新增 `run_mode` 参数写入
- `src/atticus/infra/report_store.py::feedback_report` — 支持 `adoption_source` 参数（`"auto"` / `"manual"`）
- `src/atticus/infra/yjob_client.py` — 新增 `INSPECTION_AUTO_ADOPTION_JOB_CLASS_NAME` 与可选的创建函数

**后端 - 执行链路**
- `src/atticus/executor/handlers/inspection_handler.py::_run_inspection` — 计算 `instruction_hash`，传 `run_mode` 到 log/report，`duration_ms` 在 answer 更新时一并写入
- `src/atticus/executor/handlers/__init__.py` — 注册新 auto-adoption handler（reminder handler 注册保留不动）
- `src/atticus/tools/report/tools.py::write_report` — 透传 `run_mode`（从 `context` / 从关联 request_log 反查）

**后端 - API 与模型**
- `src/atticus/api/inspection/routes.py` — 新增 resume 接口、PATCH 支持 `autoAdoptionEnabled`、trigger 传 `run_mode="manual"`、history 支持 `runMode` query + 响应字段；`_doc_to_history_list_item` / `_doc_to_history_item` 从 `doc.metadata.duration_ms` 读 `durationMs` 注入响应
- `src/atticus/models/inspection_schemas.py` — `InspectionTaskItem` 加 `autoAdoptionEnabled`，`InspectionHistoryListItem` / `InspectionHistoryItem` 加 `runMode / adoptionSource`，新增 `AutoAdoptionResumeResponse`
- `src/atticus/infra/inspection_store.py` — `create` / `update` 默认值覆盖 `auto_adoption_enabled=True`

**前端**
- `frontend/src/pages/inspection/index.tsx` — 默认点赞 Switch、任务行暂停徽标 + popover + 一键恢复
- `frontend/src/pages/inspection/history.tsx` — 来源 Tag、筛选器、auto 采纳 hint、耗时显示逻辑调整
- `frontend/src/resources/inspection.ts` — `resumeAutoAdoption` + 类型扩展

> **不在本 sketch 范围**：`src/atticus/infra/stats_store.py` / `src/atticus/models/dashboard_schemas.py` / `src/atticus/api/dashboard/routes.py` / `frontend/src/pages/dashboard/index.tsx` 的改动留待后续独立 Dashboard sketch 处理。

### 删除文件

> **本次不删文件**。`inspection_adoption_reminder` 相关代码全部保留，后续另起 chore sketch 统一清理（见 §8）。

### 调整内容

- `src/atticus/infra/config_definitions.py` — **新增** `auto_adoption_lookback_minutes`（30）、`auto_adoption_max_sample_count`（10）、`auto_adoption_degradation_ratio`（1.5）、`auto_adoption_consecutive_count`（2）、`auto_adoption_notify_on_degradation`（`true`），作为 Job 参数不传时的兜底默认。**reminder 相关配置项保持不动**
- `src/atticus/infra/yjob_client.py` — **新增** `INSPECTION_AUTO_ADOPTION_JOB_CLASS_NAME` 与可选的创建函数；**reminder 相关常量保持不动**
- `src/atticus/executor/handlers/__init__.py` — **新增** auto-adoption handler 注册；**reminder handler 注册保持不动**

### 建议实施顺序

1. 基础层：`database.py` / `report_store.py` / `inspection_store.py` 字段与方法扩展（可独立先行落地）
2. 执行链路：`inspection_handler.py` 写入 `run_mode / instruction_hash / duration_ms`；trigger 接口传 `manual`
3. API + Model：`routes.py` / `schemas.py` / `inspection.ts` 打通
4. 前端基础：历史页面的来源 Tag、筛选、耗时显示调整、任务编辑开关
5. Job：`inspection_auto_adoption.py` / handler + Yjob 侧 Bean 配置（每 5 分钟 / 扫近 30 分钟）
6. Resume 入口：PATCH / resume 接口 + 前端一键恢复
7. 观察 1~2 周后另起 sketch 下线 reminder（本 sketch 不涉及）

---

## 验证方式

### 单元测试（新增）

`tests/services/test_inspection_auto_adoption.py`：
- baseline 计算：从新到旧遇 `baseline_cutoff` 终止、跨 `instruction_hash` 不混、样本 < 3 的样本不足判定
- 劣化判定：连续 2 次 × 1.5 触发、单次超阈但前次正常不触发
- `auto_adoption_enabled=false` 任务跳过
- auto-adopt 幂等（`adoption_source` 已写过不再处理）
- **失败执行排除**：`answer` 以 `[Error]` 开头的 log 既不进 baseline，也不 auto-adopt（扫描命中集已过滤）
- **新 instruction_hash 样本不足兜底**：同任务切到新 hash 后，前几次即使耗时异常也直接 auto-adopt（不触发劣化）
- `notifyOnDegradation=false` 劣化触发时：`auto_adoption_enabled` 被置 false，但 `send_inspection_notify` 未被调用（mock 断言 call_count=0），仅产生 warning 日志

`tests/infra/test_report_store.py` + `tests/infra/test_database.py`：
- `run_mode` / `instruction_hash` / `duration_ms` 写入/读取
- `baseline_cutoff` 更新最近 scheduled log 的原子性（用 `sort+limit` 确保不误伤更早 log）

### 集成测试（扩展/新增）

`tests/api/test_inspection_routes.py`：
- `POST /tasks/{id}/trigger` 触发的 log `run_mode=manual`；Yjob 模拟触发的 `run_mode=scheduled`
- `PATCH /tasks/{id}` 将 `autoAdoptionEnabled` false→true → 最近 scheduled log `baseline_cutoff=true`，true→false 不写 cutoff
- `POST /tasks/{id}/auto-adoption/resume` → 同上 + 响应成功
- `GET /history?runMode=scheduled` 仅返回定时记录；响应项 `durationMs` 从 `metadata.duration_ms` 正确注入

### 端到端（手动 / 脚本化）

启动完整服务，按步骤验证：
1. 新建巡检任务 A，开启 `default adoption`
2. UI 点"试跑" → 历史列表该行展示"来源=试跑"Tag
3. Yjob 调度 A 连续 5 次，duration 稳定 → Job（每 5 分钟一次、扫近 30 分钟命中集）扫到后从第 3 次起 `adoptionSource=auto`，详情页反馈区 hint 出现
4. 人为让 A 的 duration 显著拉高（拉到 >1.5× 均值）连续 2 次
5. Job 扫描后：`auto_adoption_enabled=false`，收到企微通知；任务行出现橙色徽标；通知里的 "🔧 打开任务编辑" deeplink 能跳转到 `inspection?taskId=...` 并自动打开抽屉
6. 点"一键恢复"或在编辑抽屉切开关 `autoAdoptionEnabled=true` → `enabled=true`，最近 scheduled log 的 `baseline_cutoff=true`；下一次正式执行时 baseline 重新累积
7. 修改 instruction 再跑 → `instruction_hash` 变，新 epoch 独立累积
8. 历史列表中执行中任务展示耗时为 `/`；已完成任务展示秒/分秒，值与 `metadata.duration_ms` 一致
9. 人为让一次 Yjob 执行失败（`answer` 以 `[Error]` 开头）→ 该 log 不被 auto-adopt，且后续 baseline 计算中不计入该样本

---

## 风险与假设

**假设**
- `notify_persons` / `notify_group` 与巡检完成通知含义一致，复用 `send_inspection_notify` 即可
- `report_feedback_by` 字段无邮箱格式校验，可写 `"system:auto-adoption"` 便于识别（已看过 `feedback_report` 实现仅做字符串存储）
- `_run_inspection` 的 `duration_ms` 以 `log.timestamp → update_answer 调用时刻` 为口径；包含 LLM 调用、tool 执行、report 写入时间
- 本 sketch 落地期间 `inspection_adoption_reminder` 与 auto-adoption 短暂共存：由于 auto-adopt 在命中集上优先处理（扫描条件 `adoption_source` 缺省 → 处理后立即 `$set adoption_source="auto"`），reminder 拿到的命中集会变少；同时 reminder 的通知阈值（分钟级）远大于 auto-adopt（小时内），所以双写不会造成用户侧重复通知

**风险**
- 劣化判定 × 1.5 在业务初期可能误报频繁。阈值/样本数/连续次数全部做进 Job 参数，线上可调
- Auto-adopt 率过高会把"真实反馈率"稀释。本 sketch 未修改 Dashboard 统计口径，现有 Dashboard 看到的"采纳率"会自动含 auto 部分——上线后需尽快推进 Dashboard 专项 sketch，拆分 manual/auto 两列
- `baseline_cutoff` 位于 `request_logs.metadata`（深层字段），需要在 Mongo 索引上至少有 `(metadata.task_id, metadata.run_mode, timestamp)` 的复合索引支撑聚合查询，否则高频扫描会退化——在 `RequestLogStore.ensure_indexes` 中补齐
- 存量 `request_logs`（source=inspection）缺失 `run_mode / instruction_hash / duration_ms`：
  - `run_mode` 读时按缺省值 `scheduled` 处理（保留历史统计连续性）
  - `instruction_hash` 缺失时不参与 baseline（样本不足）
  - `duration_ms` 缺失不参与 baseline
- Yjob 新 Bean 与 Python handler 类名必须同步上线，否则调度无入口；交接文档列 todo

**YAGNI 决定**
- 不持久化"暂停原因"枚举（用户关 vs 系统关） → UI 不区分；真要追溯看企微通知或 Job 日志
- 不持久化 `baseline_avg_snapshot` → 每次动态算，Mongo 复合索引足以支撑
- 不做任务级阈值自定义 → 先用全局 Job 参数，后续有需求再下放
