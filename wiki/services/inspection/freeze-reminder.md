---
type: rule
summary: 巡检任务冻结提醒规则：自动反馈长期关闭时按天数/执行次数/反馈率推预警，达上限升级兜底通知人
sources:
- src/atticus/services/inspection_adoption_reminder.py
- src/atticus/services/inspection_adoption_reminder.py#run_freeze_reminder()
- src/atticus/services/inspection_adoption_reminder.py#_check_task()
links:
- executor/inspection-auto-adoption.md
- services/inspection/auto-adoption.md
- services/inspection/task-lifecycle.md
hash: 40d2b04f7ad2f72d75f9d59da44a719103bfbc86c441ee56504697622169d2ee
---
# 巡检任务冻结提醒规则

## 适用条件

`run_freeze_reminder` 周期扫描「自动反馈关闭且仍在运行」的巡检任务（`find_auto_adoption_disabled_tasks`：`auto_adoption_enabled=False` 且定时或 burst 仍开着），判断哪些该推冻结预警、哪些已提醒到顶需升级兜底。与 [[services/inspection/auto-adoption.md]] 配套——劣化暂停是触发关闭的主因之一。

## 单任务判定（`_check_task`，全部满足才 ready）

按顺序短路，任一不满足即 `skip`：

1. **关闭天数达阈值**：`now - auto_adoption_meta.operated_at ≥ threshold_days`（默认 3）。无 `operated_at` 直接 skip。
2. **关闭以来定时执行次数达阈值**：`list_inspection_logs(start=operated_at)` 的 total ≥ `min_scheduled_runs`（默认 3）。
3. **反馈率仍偏低**：基于 reports 表 `feedback_count / total_reports < min_feedback_rate`（默认 0.5）。反馈率已回升到阈值即 skip（说明用户在手动反馈，无需提醒）。
4. **未达提醒上限**：`auto_adoption_meta.freeze_reminder_count < max_reminders`（默认 3）。达上限归为 `exhausted`（注意：必须先过 1–3 条天数/次数/反馈率门槛，才会被判为 exhausted 而非 skip）。
5. **距上次通知满足最小间隔**：`now - freeze_reminder_last_sent_at ≥ reminder_interval_days`（默认 3）。

## 通知与升级

- **ready 任务** 逐个发冻结预警，目标 = 通知组 + 通知人 + 创建人去重合并；无任何目标则跳过。发送成功后原子 `$inc` `freeze_reminder_count` 并刷新 `freeze_reminder_last_sent_at`，构成幂等与间隔控制基础。发送失败不更新计数（下轮重试），更新计数失败仅告警。
- **exhausted 任务** 汇总成一条升级文案发给 `escalation_notify_users`（兜底通知人）；未配置兜底人则仅 log。

## 幂等与重置

`freeze_reminder_count` / `freeze_reminder_last_sent_at` 是幂等与节流的唯一状态。用户在 `update_inspection_task` 里把 `auto_adoption_enabled` 从 False 重新开到 True 时，这两个字段被重置为 0 / None（见 [[services/inspection/task-lifecycle.md]]），让下一轮冻结周期重新计数。

## dry_run

`dry_run=True` 时所有判定照常，但不实际发送、不更新计数，仅 log「would notify / would escalate」，用于演练与排查阈值。
