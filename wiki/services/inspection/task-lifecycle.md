---
type: tech-doc
summary: 巡检任务创建/更新与 Yjob 双 job 同步、auto_adoption 开关切换副作用（baseline_cutoff/提醒重置）与 burst 状态机
sources:
- src/atticus/services/inspection_service.py
- src/atticus/services/inspection_service.py#update_inspection_task()
- src/atticus/services/inspection_service.py#_sync_burst_yjob_job()
links:
- models/inspection-task-model.md
- services/inspection/auto-adoption.md
- services/inspection/freeze-reminder.md
hash: eb516507e2418fab3cd773069c348a372d4325a8440e4e0b5b9d8275250f79a5
---
# 巡检任务生命周期与 Yjob 同步

## Scope

巡检任务（`inspection_tasks`）创建/更新时与外部调度器 Yjob 的双 job 同步（定时主 job + burst job）、auto_adoption 开关切换的副作用，以及 burst 配置变更的状态机。不覆盖单次巡检执行本身（由 executor handler 触发后调 agent）。

## 双 Yjob Job 模型

每个任务最多挂两个 Yjob job，job 名固定派生自 `task_id`：

- **主定时 job** `atticus-{task_id}`：按 `cron` 跑常规巡检。`_sync_yjob_job` 在创建时建、更新时改；job_id 回写 `yjob_job_id`。
- **burst job** `atticus-burst-{task_id}`：突发巡检，间隔由 `interval_minutes` 转 Quartz cron（`0 */N * * * ?`）或显式 `burst_config.cron`。job_id 回写 `burst_config.yjob_job_id`。

Yjob 未配置（无 `app_name`）时同步静默跳过，任务本身仍落库。

## auto_adoption 开关切换的副作用

`update_inspection_task` 改 `autoAdoptionEnabled` 时：

- 值变化即写 `auto_adoption_meta.operated_at/operated_by`（这是 [[services/inspection/freeze-reminder.md]] 计「关闭天数」的基准）。
- **False → True**（恢复自动反馈）时额外：
  1. 重置 `freeze_reminder_count=0`、`freeze_reminder_last_sent_at=None`，让冻结提醒周期重新开始。
  2. 任务更新成功后尽力调 `RequestLogStore.mark_latest_scheduled_log_cutoff(task_id)` 打 `baseline_cutoff`，**封住恢复前的旧日志**，使 [[services/inspection/auto-adoption.md]] 的 baseline 不混入暂停期数据。该步失败不回滚任务更新（无历史日志时 mark 返回 False 属正常）。

## Burst 状态机（update 时）

依据「旧 enabled → 新 enabled」四象限处理，且区分配置变更：

- **关 → 开**：建/同步 burst job。
- **开 → 关**：暂停 burst job（`pause_inspection_job`）；若 `burst_state.active` 则置 inactive（保留 started_at/expires_at/triggered_by/executed_count）。
- **持续开**：burst job 缺失则补建；`interval` 或 `cron` 变了则同步 job；`duration` 变且当前 burst active 时按新 duration 重算 `expires_at = started_at + duration`。

`burst_state` 是运行态（是否激活、何时过期、已执行次数），与 `burst_config`（用户配置）分离。

## 字段更新约束

`update_inspection_task` 用部分更新：仅 body 中非 None 的字段进 updates。`instruction` 若传入则不能为空白（PARAM_ERROR）。创建时 `operators` 缺省回退到 `[creator]`。所有路径返回 `(doc, None, None)` 或 `(None, msg, BizCode)` 三元组供 API 层转 HTTP。
