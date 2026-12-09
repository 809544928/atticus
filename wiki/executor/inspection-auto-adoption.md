---
type: tech-doc
summary: 巡检自动采纳与冻结提醒两个周期 job：executor handler 作为薄壳解析参数并委派 services，防御式参数解析约束，自动采纳口径仅作用于 scheduled run_mode
sources:
- src/atticus/executor/handlers/inspection_auto_adoption_handler.py#_run()
- src/atticus/executor/handlers/inspection_adoption_reminder_handler.py#_run_reminder()
- src/atticus/executor/handlers/inspection_adoption_reminder_handler.py#_parse_str_list_param()
links:
- executor/inspection-run.md
- services/inspection/auto-adoption.md
- services/inspection/freeze-reminder.md
hash: 7663b9aee541e3025a48aeaf493a153730ebd58b51da26f3dc81077d89934373
---

# 巡检自动采纳与冻结提醒 job

两个周期 job 维护巡检反馈闭环：auto-adoption 对无人反馈的正式报告自动点赞、并在劣化时关闭默认反馈；adoption-reminder 对自动反馈长期关闭的任务推送冻结预警。两个 handler 都是薄壳——参数解析后委派 services 层，本页说明 executor 侧承载的契约与约束。业务规则细节在 `services` 层（`inspection_auto_adoption.py`、`inspection_adoption_reminder.py`）。

## Scope

覆盖 `inspection_auto_adoption_handler` 与 `inspection_adoption_reminder_handler` 的触发、参数契约与 executor↔services 边界。劣化阈值的具体计算、基线口径属于 services 层。

## executor↔services 边界

两个 handler 共同模式：handler 只负责 (1) 接 YJob 调度并 `reset_thread_mongo()`，(2) 把 `ctx.get_params` 的原始 dict 解析成 service 入参，(3) `run_on_main_loop` 提交协程，(4) 吞掉异常仅 `logger.exception`（job 失败不上抛，避免 YJob 重试风暴）。所有判定逻辑在 services 层：

- auto-adoption：`parse_job_params(params)` → `run_auto_adoption(**kwargs)`，class name `INSPECTION_AUTO_ADOPTION_JOB_CLASS_NAME`。
- adoption-reminder：handler 自己把 params 逐个解析（`thresholdDays` / `maxReminders` / `minScheduledRuns` / `minFeedbackRate` / `reminderIntervalDays` / `escalationNotifyUsers` / `dryRun`）→ `run_freeze_reminder(...)`，class name `com.atticus.inspection.InspectionAdoptionReminderJob`。

## 参数解析约束

adoption-reminder 的参数来自 YJob Admin 的 JSON 配置，类型不可控，因此 handler 做防御式解析：

- 数值用 `_parse_int_param` / `_parse_float_param`，转换失败回 `None`（让 service 用自身默认值）。
- `dryRun` 用 `_parse_bool_param`，接受 bool / 数字非零 / 字符串 `true|1|yes|y|on`。
- `escalationNotifyUsers` 用 `_parse_str_list_param`，兼容逗号分隔字符串与 JSON array 两种写法。

`None` 在这里是"未配置、用 service 默认"的明确信号，不是错误——这是 Admin 侧能省略字段的前提。

## 采纳口径依赖 run_mode

auto-adoption 只处理 `run_mode=scheduled` 的正式报告：试跑 / 手动 / burst 不进基线、不被自动点赞，也不参与劣化计数。这条线的源头是 [[executor/inspection-run.md]] 写入 `request_log.metadata.run_mode`，以及 `instruction_hash` 标识"同版本"（model 不参与，避免模型切换造成基线断档）。劣化触发时关闭默认反馈并可发企微通知，使后续报告回到人工审阅。
