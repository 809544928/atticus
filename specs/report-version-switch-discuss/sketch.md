**Workspace**: `report-version-switch-discuss`
**Created**: 2026-04-10
**Input**: 用户描述: "1. 允许告警分析和巡检历史在页面上切换报告版本，并展示相应的报告内容；2. 调整目前告警和巡检报告的和我讨论对话逻辑，用户和报告之间只维护一份讨论会话；一旦其他人触发报告版本更新，将新版本报告内容加入非更新触发人的会话上下文中，并在会话中有所体现（谁在何时触发了报告更新，具体内容）"

---

## 目标

1. 告警分析和巡检历史页面支持通过下拉选择器切换报告版本，展示对应版本的完整内容
2. 改造讨论（和我讨论）逻辑：每用户每 ticket 保持唯一一份讨论会话，版本更新时不清除历史；当他人触发报告更新时，在非触发人的会话中插入系统通知消息并更新 LLM 上下文

## 推荐方案

### Feature 1: 报告版本切换

**核心思路**：在 `reports` 集合上构建「按版本列举 + 按 reportId 精确获取」的能力，前端在报告标题区增加版本下拉选择器。

**后端：新增版本列表 API + 改造现有详情 API**

- `src/atticus/api/reports/routes.py`（**新文件**）— 共享报告 API
  - `GET /atticus/reports/versions?ticketId=xxx&reportType=alert_report` → 返回该 ticket 下所有报告版本的摘要列表 `[{reportId, version, createdAt, createdBy, agentName}]`，按 `created_at` 升序，version 为 1-based 序号
  - `GET /atticus/reports/{report_id}` → 返回单个报告完整内容（content + 元信息）

- `src/atticus/infra/report_store.py::ReportStore`
  - 新增 `list_versions(ticket_id, report_type)` → 返回 `[{report_id, created_at, created_by, agent_name}]`，排序 `created_at ASC`
  - `get_report_by_id` 已存在，可直接复用

- `src/atticus/models/report_schemas.py`（**新文件**）— 版本列表/详情的 Pydantic 模型
  - `ReportVersionItem(reportId, version, createdAt, createdBy, agentName)`
  - `ReportVersionListBody(data: list[ReportVersionItem], ticketId, reportType)`
  - `ReportVersionListResponse(status, body)`
  - `ReportDetailBody(reportId, ticketId, reportType, content, version, createdAt, ...)`
  - `ReportDetailResponse(status, body)`

- `src/atticus/main.py` — 注册新 router

**前端：版本下拉选择器**

- `frontend/src/resources/report.ts`（**新文件**）— API 封装
  - `listVersions(ticketId, reportType)` → `GET /atticus/reports/versions`
  - `getReportDetail(reportId)` → `GET /atticus/reports/{report_id}`

- `frontend/src/pages/alert-analysis/index.tsx` — 告警分析页
  - 在 Tabs `rightExtra` 区域，把现有的 `v{version}` 静态标签替换为版本下拉选择器（`Select` 组件）
  - 新增状态：`reportVersions`（版本列表）、`selectedReportId`（当前选中版本的 reportId）
  - 当 `detailData` 加载完成后，调用 `listVersions` 拉取版本列表
  - 选中不同版本时，调用 `getReportDetail(reportId)` 获取对应报告内容，更新展示区的 `answer`
  - 默认选中最新版本；切换版本不影响讨论状态

- `frontend/src/pages/inspection/history.tsx` — 巡检历史页
  - 同上模式：在报告头部增加版本下拉
  - 已有 `reportVersion`/`totalReportVersions` 字段，改为从 `listVersions` API 获取完整列表
  - 选中版本后调用 `getReportDetail(reportId)` 获取内容

### Feature 2: 讨论会话保持 + 版本更新通知

**核心思路**：
1. 取消 reanalyze 时清除讨论的行为
2. 讨论首条报告上下文锚定到**发起讨论时刻的报告版本**，而非总取最新（后续版本更新通过系统通知体现）
3. 当新报告版本产生时，向该 ticket 下其他用户的活跃讨论会话注入一条系统通知消息（存为 `request_logs` 文档）
4. 用户下一次发送消息时，检测到有未处理的版本更新，将新报告的 checkpoint 合并到当前会话

#### 2a. 首条报告上下文锚定版本

**问题**：当前 `_get_report_as_context` 每次都取 `get_latest_report()`，导致讨论首条内容随版本更新悄悄变化，和后续对话产生上下文错位。

**正确时间线**：
```
[报告上下文: v2 内容]          ← 发起讨论时刻的版本，不会变
用户: "根因分析第三点是否准确？"
助手: "关于 v2 报告中的第三点……"
[系统通知: 张三于 04-10 14:00 触发了报告更新（v3），摘要：……]
用户: "新版本改了什么？"
助手: "v3 的主要变化是……"           ← LLM 已通过 checkpoint 更新获取 v3 上下文
```

**实现**：

- `src/atticus/api/chat/chat.py::send_message`
  - 在 `needs_session_inherit` 分支（新建讨论会话）中，已 fetch latest report 用于 checkpoint。将 `report.get("report_id")` 写入首条 `request_log` 的 `metadata.initial_report_id`

- `src/atticus/infra/chat_history_store.py`
  - `_get_report_as_context(ticket_id, report_type, report_id=None)` — 新增可选 `report_id` 参数：
    - 有 `report_id` → `ReportStore.get_report_by_id(report_id)`（锚定版本）
    - 无 `report_id`（兼容旧数据）→ 退回当前行为 `get_latest_report()`
  - `get_alert_discuss_messages` / `get_inspection_discuss_messages` / `get_quality_risk_discuss_messages`:
    - 查出 `request_logs` 后，从第一条记录的 `metadata.initial_report_id` 提取 report_id
    - 传入 `_get_report_as_context(..., report_id=initial_report_id)`

#### 2b. 取消 reanalyze 清除讨论

- `src/atticus/api/alert_analysis/routes.py::reanalyze_ticket`
  - **删除** `await chat_store.mark_discuss_deleted_by_ticket(ticket_id, source="alert_discuss")` 这一行

#### 2c. 版本更新通知注入

- `src/atticus/tools/report/tools.py::write_report`（报告写入工具）
  - 在 `ReportStore().create_report(...)` 成功后，调用新函数 `notify_discuss_of_version_update(...)`
  - 传入 `ticket_id`、`report_type`、`created_by`（从 `request_context` 获取 `user_id`）、`report_content`（完整报告原文）、`session_id`（当前 session，排除自己）

- `src/atticus/infra/chat_history_store.py::ChatHistoryStore`
  - 新增 `notify_discuss_of_version_update(ticket_id, source, created_by, report_content, version, exclude_session_id)`:
    1. 查询 `request_logs` 中 `ticket_id + source` 且 `deleted != true` 的所有不同 `(user_id, session_id)` 组合
    2. 排除 `created_by` 对应的用户（触发人自己不需要通知）
    3. 排除 `exclude_session_id`（当前产出报告的 session）
    4. 对每个目标 `(user_id, session_id)`，插入一条通知型 `request_logs`:
       - `query = ""`
       - `answer = "【报告更新通知】{created_by} 于 {time} 触发了报告更新（v{version}）\n\n{full_report_content}"`
       - `source = {original source}`
       - `metadata = {"is_version_update_notification": true, "report_version": version, "triggered_by": created_by}`
       - `trace_id = generate_trace_id()`
       - `session_id = {target user's session_id}`
       - `user_id = {target user's user_id}`
       - `ticket_id = ticket_id`
  - 新增 `get_active_discuss_sessions(ticket_id, source)` → 返回 `[{user_id, session_id}]`，即该 ticket 下所有活跃讨论会话的用户和 session

#### 2d. LLM 上下文更新（追加而非覆盖）

**不使用 `copy_checkpoint_to_thread`**（全量覆盖会丢失已有对话状态）。

通知消息在插入 `request_logs`（前端展示用）的同时，以**结构化 framing** 追加到目标会话的 LangGraph checkpoint messages 中，让 LLM 明确理解这是报告更新：

- `src/atticus/infra/checkpointing.py`
  - `append_message_to_thread(session_id, message, *, role="human", dedup_tag="")`
    - 加载 checkpoint → 向 `messages` 列表末尾追加一条 `HumanMessage`（不用 `SystemMessage`，因为 Anthropic 要求 system 消息必须连续排列在开头）
    - **幂等保护**：通过 `dedup_tag`（如 `report_update:{ticket_id}:v{N}`）标记消息的 `additional_kwargs`，append 前遍历已有消息检查是否已存在相同 tag，存在则跳过
    - **结构化 framing**：追加到 checkpoint 的消息内容区别于前端展示文本，包含明确的指令性前缀，引导 LLM 以新版本为准：
      ```
      [报告版本更新通知]
      {who} 于 {when} 触发了报告更新，当前为第 N 版。
      请在后续对话中以此版本报告内容为准。

      --- 更新后的报告内容 ---
      {report_content}
      ```

- `src/atticus/infra/chat_history_store.py::notify_discuss_of_version_update`
  - 在插入通知型 `request_logs` 后，调用 `append_message_to_thread(target_session_id, checkpoint_text, role="human", dedup_tag=...)` 将报告更新内容写入该用户会话的 LangGraph 上下文
  - `request_logs` 中的 `answer` 保持前端友好格式（报告原文 + 脚注）；checkpoint 中的消息使用 LLM 友好的 framing 格式
  - 这样用户下次发消息时，agent 已经能看到报告更新通知，无需在 `send_message` 中做额外检测

#### 2e. 前端改动

- `src/atticus/models/chat_schemas.py::ChatMessage`
  - 新增可选字段 `isSystemNotification: Optional[bool] = None`
  - `from_log_list` 方法中检查 `metadata.is_version_update_notification`，设置该字段

- `frontend/src/pages/alert-analysis/index.tsx`
  - 重新分析后不再清空讨论状态（删除 `setDiscussSlot(tid, { messages: [], ... })` 那段逻辑）
  - 讨论消息列表中对 `isSystemNotification` 类型的消息使用特殊样式渲染（居中、浅灰背景、系统图标）

- `frontend/src/pages/inspection/history.tsx`
  - 同上：讨论消息中识别并渲染系统通知消息

- `frontend/src/resources/chat.ts`
  - 无需修改（`ChatMessage` 类型扩展即可，字段由后端返回）

## 改动清单

### 新文件
| 文件 | 说明 |
|------|------|
| `src/atticus/api/reports/routes.py` | 报告版本列表 + 报告详情 API |
| `src/atticus/api/reports/__init__.py` | 模块 init |
| `src/atticus/models/report_schemas.py` | 版本列表/详情的 Pydantic 模型 |
| `frontend/src/resources/report.ts` | 前端报告 API 封装 |

### 修改文件
| 文件 | 改动 |
|------|------|
| `src/atticus/infra/report_store.py` | 新增 `list_versions()` 方法 |
| `src/atticus/infra/chat_history_store.py` | `_get_report_as_context` 增加 `report_id` 参数锚定版本；`get_*_discuss_messages` 提取 `initial_report_id` 传入；新增 `notify_discuss_of_version_update()`、`get_active_discuss_sessions()` |
| `src/atticus/infra/checkpointing.py` | 新增 `append_message_to_thread(session_id, message)` — 向已有 checkpoint 追加消息 |
| `src/atticus/tools/report/tools.py` | 写入报告后调用讨论通知 |
| `src/atticus/api/alert_analysis/routes.py` | 删除 reanalyze 中的 `mark_discuss_deleted_by_ticket` |
| `src/atticus/api/chat/chat.py` | 新建 discuss session 时写入 `metadata.initial_report_id` |
| `src/atticus/models/chat_schemas.py` | `ChatMessage` 增加 `isSystemNotification` 字段 |
| `src/atticus/main.py` | 注册 reports router |
| `frontend/src/pages/alert-analysis/index.tsx` | 版本下拉选择器 + 讨论保持 + 系统通知渲染 |
| `frontend/src/pages/inspection/history.tsx` | 版本下拉选择器 + 系统通知渲染 |

## 技术风险与假设

1. **Checkpoint 追加实现**：`append_message_to_thread` 需要正确处理 LangGraph 的 checkpoint 格式（加载 → 追加 message → 保存）。需先确认 `checkpointing.py` 中 `MongoDBSaver` 的读写接口是否支持这种增量操作，若不支持需直接操作 MongoDB 文档。
2. **通知消息时机**：`write_report` 可能在同一个 agent run 中被多次调用（报告内容分段更新）。`create_report` 的 upsert 语义意味着同一个 `trace_id + report_type` 只有一个文档。通知应只在**新文档插入**时触发（即 `$setOnInsert` 生效时），更新已有文档不应重复通知。需要在 `create_report` 的返回值中区分 insert vs update。
3. **巡检场景的 created_by**：自动巡检由定时任务触发，`created_by` 可能为 `None` 或系统账号。通知消息应能处理这种情况（如显示「系统自动更新」）。

## 验证方式

### Feature 1: 版本切换
- 一个 ticket 有多版报告时，下拉列表展示 v1/v2/…/vN，默认选中最新
- 切换版本后，报告区展示对应版本内容；切换不影响讨论抽屉
- 只有一版时，下拉不可选（或隐藏）

### Feature 2: 讨论保持 + 版本通知
- 用户 A 重新分析后，用户 A 的讨论历史保持（不被清空）
- 用户 B 已有该 ticket 的讨论会话，A 触发重新分析并出报告后，B 打开讨论能看到一条「报告更新通知」系统消息
- B 在看到通知后继续提问，LLM 能基于最新报告内容回答（而非旧版本）
- 触发人 A 自己的会话中不出现通知

### Feature 2 补充: 首条报告上下文锚定
- 用户基于 v2 发起讨论，首条报告上下文显示 v2 内容
- 后续产生 v3 后，再次打开讨论，首条仍为 v2 内容（不会悄悄变成 v3）
- v3 的内容通过系统通知消息体现
- 对于旧数据（无 `initial_report_id`），退回当前行为取最新报告（兼容）
