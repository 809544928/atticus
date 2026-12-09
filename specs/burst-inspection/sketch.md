**Workspace**: `burst-inspection`
**Created**: 2026-04-28
**Input**: 用户描述: "巡检任务支持持续一段时间的短周期自动巡检（与cron共存），由外部事件触发（如服务上线），burst与cron冲突时以burst为准；burst配置在任务创建/编辑时设置"

---

## 目标

为巡检任务新增「突发巡检（Burst）」能力：

- 在任务创建/编辑时可配置 burst 参数（是否启用、间隔、持续时长）
- 外部系统通过 REST API 触发 burst 模式
- burst 期间以短周期（如每 5 分钟）自动执行巡检
- burst 与 cron 冲突时，仅执行 burst，cron 被抑制
- burst 到期后自动停止，cron 恢复正常调度
- burst 执行记录标记为 `run_mode="burst"`，统计时与 `scheduled` 合并

## 推荐方案

**双 Yjob 架构**：为每个巡检任务创建两个独立的 Yjob job——定时 job（现有）和 burst job（新增），各自独立调度、独立暂停/恢复，彻底避免单 Yjob 改 cron 的复杂性和多 Pod 协调问题。

### 关键设计决策

1. **burst 配置 = 任务属性**，创建/编辑时配置，触发 API 极简（仅传可选的 `triggered_by`）
2. **双 Yjob**：`atticus-{task_id}`（定时）+ `atticus-burst-{task_id}`（burst），互不干扰
3. **burst 触发**：resume burst job，由 Yjob 按 cron 调度执行（不额外立即执行）
4. **burst 到期**：handler 检测 `expires_at`，到期后 pause burst job
5. **冲突处理**：定时 handler 检查 `burst_state.active`，为 true 则 skip
6. **`enabled` 与 `burst_enabled` 独立**：`enabled` 只控制定时调度，`burst_enabled` 只控制 burst 是否可触发，互不影响
7. **重复触发**：burst 期间再次触发返回 409
8. **统计归并**：`run_mode="burst"` 在 stats 和 adoption 中与 `scheduled` 同类处理
9. **interval 限制**：前端预设下拉（1/3/5/10/15/30 分钟），cron 用 `0 */{N} * * * ?`，从整点对齐
10. **burst 进行中编辑**：interval 变更立即更新 burst job cron，duration 变更立即更新 `expires_at`

### 数据模型

```python
# inspection_tasks (MongoDB) — 两个子文档
burst_config: {              # 用户配置（静态）
    "enabled": bool,
    "interval_minutes": int,
    "duration_minutes": int,
    "cron": str | None,      # 自定义 Cron（优先于 interval_minutes）
    "yjob_job_id": int | None,
}
burst_state: {               # 运行时状态（系统写入）
    "active": bool,
    "started_at": datetime,
    "expires_at": datetime,
    "triggered_by": str | None,
    "executed_count": int,
}
```

### 完整流程

**配置阶段**：用户创建/编辑任务时开启 burst 并设置 interval 和 duration。开启 `burst_enabled` 时在 Yjob 上创建 burst job（初始 stopped）；未开启则不创建 burst job，也无需填写 interval 和 duration。后续编辑开启时再补建 burst job。

**触发阶段**：
```
POST /tasks/{id}/burst  { "triggeredBy": "deploy:service-user-v2.3.1" }
  1. 校验 burst_enabled=true 且 burst_state.active=false
  2. 写 burst_state 到 MongoDB（active=true, expires_at=now()+duration）
  3. resume burst Yjob job
  4. 返回 200 + burst_state
  （首次执行由 Yjob 按 cron 调度，最多等一个 interval）
```

**执行阶段（burst handler 每次被 Yjob 调度）**：
```
handle_inspection_burst(task_id):
  if not burst_state.active or now() >= expires_at:
    pause burst Yjob job
    burst_state.active = False
    return  ← 到期直接停止，本次不执行
  _run_inspection(task_id, run_mode="burst")
  executed_count += 1
```

**定时 handler（现有，加冲突检查）**：
```
handle_inspection(task_id):
  if burst_state.active → skip, return
  if not enabled → skip, return
  _run_inspection(task_id, run_mode="scheduled")
```

**burst 到期后**：burst handler 自动 pause burst job，定时 handler 不再 skip，cron 自然恢复。

### 暂停/停止操作（前端分开操作）

| 操作 | 影响定时 job | 影响 burst job |
|------|-------------|---------------|
| 暂停定时调度 | pause 定时 job, enabled=false | 不影响 |
| 恢复定时调度 | resume 定时 job, enabled=true | 不影响 |
| 停止 burst | 不影响 | pause burst job, burst_state.active=false |
| 删除任务 | 删除 Yjob job | 删除 burst Yjob job |

## 改动点

### 1. 后端：Yjob 客户端

**`src/atticus/infra/yjob_client.py`**
- 新增常量 `INSPECTION_BURST_JOB_CLASS_NAME = "com.atticus.inspection.InspectionBurstJob"`
- 新增 `create_inspection_burst_job()` — 与 `create_inspection_job` 类似，使用 burst class name
- 新增 `update_inspection_burst_job()` — 更新 burst job 的 cron
- 复用 `pause_inspection_job` / `resume_inspection_job`（通用，按 job_id 操作）
- 新增 `delete_inspection_job(job_id)` — 删除 Yjob job（删除任务时调用，替代现有的 pause）

### 2. 后端：数据模型

**`src/atticus/infra/inspection_store.py`**
- 无结构性修改，新字段通过 MongoDB schema-less 直接写入
- 新增方法 `update_burst_state(task_id, burst_state)` — 原子更新 `burst_state` 子文档

**`src/atticus/models/inspection_schemas.py`**
- `CreateTaskBody` 新增：`burstEnabled: bool = False`, `burstIntervalMinutes: int = 5`, `burstDurationMinutes: int = 60`
- `UpdateTaskBody` 新增：同上三个字段（均 Optional）
- `InspectionTaskItem` 新增：上述三个 + `burstYjobJobId: Optional[int]`, `burstState: Optional[BurstStateItem]`
- 新增 `BurstStateItem` model：`active`, `startedAt`, `expiresAt`, `triggeredBy`, `executedCount`
- 新增 `TriggerBurstBody`：`triggeredBy: Optional[str] = None`
- 新增 `TriggerBurstResponse`：含 `burstState`

### 3. 后端：Service 层

**`src/atticus/services/inspection_service.py`**
- `create_inspection_task` — doc 构建时加入 burst 配置字段；若 `burst_enabled=true` 则调 `create_inspection_burst_job`（初始 stopped）；`burst_enabled=false` 时不创建 burst job，也不存储 interval/duration
- `update_inspection_task` — 处理 burst 配置字段更新；`burst_enabled` 从 false 改为 true 时补建 burst job；从 true 改为 false 时终止当前 burst（如有）并 pause burst job；burst 进行中 interval 变更则更新 burst job cron，duration 变更则更新 `burst_state.expires_at`

### 4. 后端：Burst Handler（新增）

**`src/atticus/executor/handlers/inspection_burst_handler.py`**（新建）
- `register(executor)` — 注册 `INSPECTION_BURST_JOB_CLASS_NAME` handler
- `handle_inspection_burst(ctx)` — 读取 task，检查 `burst_state.active` 和 `expires_at`，到期则 pause burst job + 清理 state，未到期则调 `_run_inspection(run_mode="burst")` + 更新 `executed_count`
- 复用 `inspection_handler.py` 的 `_run_inspection`，仅 `run_mode` 不同

**`src/atticus/executor/handlers/__init__.py`**
- `register_all` 中注册新 handler

### 5. 后端：API 路由

**`src/atticus/api/inspection/routes.py`**
- 新增 `POST /tasks/{task_id}/burst` — 触发 burst；校验 `burst_enabled` 和 `active`；写 `burst_state`、resume burst job
- 新增 `DELETE /tasks/{task_id}/burst` — 手动停止 burst；pause burst job、清理 `burst_state`
- `_doc_to_task_item` — 新增 burst 相关字段映射（`burstEnabled`, `burstIntervalMinutes`, `burstDurationMinutes`, `burstYjobJobId`, `burstState`）
- `pause_task` — 只操作定时 job，不影响 burst
- `delete_task` — 删除 Yjob 侧两个 job（定时 + burst），而非仅暂停（现有逻辑也从 pause 改为 delete）

### 6. 后端：定时 Handler 冲突处理

**`src/atticus/executor/handlers/inspection_handler.py`**
- `RUN_MODE_BURST = "burst"` 常量
- `handle_inspection`（Yjob cron 入口）：在执行前检查 `burst_state.active`，为 true 则 skip

### 7. 后端：统计 & 自动反馈

**`src/atticus/infra/stats_store.py::realtime_inspection_stats`**
- `_is_scheduled_log_cond` 扩展为匹配 `["scheduled", "burst"]`
- `_is_scheduled_report`（adoption funnel）同步扩展
- overview 中新增 `burst_runs` 计数

**`src/atticus/infra/database.py::RequestLogStore`**
- `list_inspection_logs` 的 `run_mode` 白名单加入 `"burst"`
- `get_recent_inspection_logs`（baseline）：`run_mode` 过滤扩展为 `["scheduled", "burst"]`
- `mark_latest_scheduled_log_cutoff`：同上扩展

**`src/atticus/infra/report_store.py`**
- `find_auto_adoption_candidates`：`run_mode` 过滤扩展为 `["scheduled", "burst"]`

**`src/atticus/api/inspection/routes.py::list_history`**
- `run_mode_filter` 白名单加入 `"burst"`

### 8. 前端：任务创建/编辑表单

**`frontend/src/pages/inspection/index.tsx`**
- `InspectionTask` 接口新增：`burstEnabled`, `burstIntervalMinutes`, `burstDurationMinutes`, `burstYjobJobId`, `burstState`
- `formData` ref 新增：`burstEnabled: false`, `burstIntervalMinutes: 5`, `burstDurationMinutes: 60`
- 调度配置分区新增 burst 区块：
  - 突发巡检开关 `Switch`
  - 执行间隔下拉（预设 1/3/5/10/15/30 分钟）
  - 持续时长下拉（预设 30min/1h/2h/4h/8h + 自定义）
  - burst 开关关闭时折叠隐藏
- `submitForm` 提交时包含 burst 字段
- 编辑时回填 burst 配置

### 9. 前端：任务列表/详情状态展示

**`frontend/src/pages/inspection/index.tsx`**
- 任务卡片/列表分开显示两个状态：
  - 定时调度：已开启/已关闭
  - 突发巡检：已开启（可触发）/ 进行中（剩余 X 分钟）/ 未开启
- 详情 Drawer 展示 burst 配置和当前 burst_state
- 暂停/恢复操作分开：暂停定时 vs 停止 burst 是两个独立按钮

### 10. 前端：执行历史

**`frontend/src/pages/inspection/history.tsx`**
- `HistoryItem` 类型：`runMode` 扩展为 `'scheduled' | 'manual' | 'burst'`
- `getRunModeTag`：新增 `burst` → `{ label: '突发', color: 'orange' }`
- 历史筛选下拉新增 "突发" 选项

### 11. 前端：API Resource

**`frontend/src/resources/inspection.ts`**
- 新增 `triggerBurst: customPost('tasks/burst')` — 批量触发，body 传 `taskIds` 列表
- ~~`stopBurst`~~ 已移除，停止 burst 通过编辑任务关闭 `burstConfig.enabled` 实现

### 12. 前端：Dashboard

**`frontend/src/pages/dashboard/index.tsx`**
- burst 执行已在后端与 scheduled 合并，前端无需额外处理
- 可选：overview 区域增加 burst 运行中的任务数

## 验证方式

1. **单元测试**：burst cron 生成（`interval_to_cron`）、burst_state 流转逻辑
   - 运行 `pytest tests/test_burst_inspection.py`

2. **集成测试**：触发 burst API → 检查 burst_state → 模拟 burst handler 执行 → 到期后自动停止 → 验证定时 handler skip/恢复
   - 运行 `pytest tests/test_burst_integration.py`

3. **手动验证**：
   - 创建任务开启 burst（间隔 1 分钟、持续 5 分钟）
   - 调用 `POST /inspection/tasks/{id}/burst` 触发
   - 观察：最多等 1 分钟后开始执行，之后每分钟执行
   - 5 分钟后 burst 自动停止
   - 暂停定时调度，确认不影响正在进行的 burst
   - 停止 burst，确认不影响定时调度
   - 历史页 runMode 标签显示 "突发"

## 技术风险 & 假设

1. **Yjob burst handler 注册**：需要在 Yjob 侧注册 `InspectionBurstJob` class name，确认 Yjob executor 框架支持多 handler 注册（现有 auto_adoption handler 已验证可行）
2. **burst 到期的精度**：依赖 Yjob 调度频率，到期时刻不一定精确在 `expires_at`，可能延迟最多一个 interval，可接受
3. **无 Yjob 环境**：burst 不可用，触发 API 返回错误
4. **并发槽共享**：burst 执行共用 `inspection_max_concurrent` 槽，高频 burst 可能挤占定时任务并发位
