---
type: flow
summary: 巡检 job 执行流程：scheduled/burst/manual 三种 run_mode 的触发与互斥、风控双闸、并发槽、Agent 运行到报告/通知的 happy path 与异常清理、instruction_hash 版本语义
sources:
- src/atticus/executor/handlers/inspection_handler.py#_run_inspection()
- src/atticus/executor/handlers/inspection_handler.py#compute_instruction_hash()
- src/atticus/executor/handlers/inspection_handler.py#_trigger_inspection_notify()
- src/atticus/executor/handlers/inspection_burst_handler.py#_handle_burst()
- src/atticus/infra/yjob_client.py#INSPECTION_BURST_JOB_CLASS_NAME
links:
- executor/dispatch-model.md
- executor/inspection-auto-adoption.md
- executor/trace-recovery.md
- models/inspection-task-model.md
- services/inspection/task-lifecycle.md
hash: 7c2a5adfa3cfb58f7ee6ea8101d8f08ed146ed9c55311c7ba52c96d4a9c62edd
---

# 巡检 job 执行流程（scheduled / burst）

巡检 job 把一个保存的巡检任务（instruction + agent + model）当作一次 Agent 运行触发，产出报告并按配置发企微通知。本页覆盖正式（scheduled）与突发（burst）两条触发路径及其分流约束；分发与线程边界见 [[executor/dispatch-model.md]]。

## Actors 与触发

- **scheduled**：YJob cron 按任务周期触发 `INSPECTION_JOB_CLASS_NAME`（`com.atticus.inspection.InspectionJob`），params 带 `taskId`。`run_mode=scheduled`，参与基线/劣化/自动采纳。
- **burst**：短周期高频补充扫描，触发 `INSPECTION_BURST_JOB_CLASS_NAME`，`run_mode=burst`。
- **manual**：UI 试跑 / Harness 等从其它入口调 `_run_inspection(run_mode="manual")`，仅作样本观察，不参与基线/告警。

`run_mode` 是贯穿下游的关键标记：写入 `request_log.metadata.run_mode`，[[executor/inspection-auto-adoption.md]] 据此只对 scheduled 报告做自动采纳与劣化判定。

## Scheduled 与 burst 的互斥

burst 激活期间 scheduled 不重复跑：scheduled handler 读到 `task.burst_state.active == True` 时直接跳过本次 cron 执行。这是防止同一任务在 burst 窗口内被两个 cron 同时打的去重约束。

burst handler 每次执行时校验：

- `burst_state.active` 为假 → 跳过。
- 当前时间 ≥ `burst_state.expires_at`（naive 时间按 UTC 处理）→ 调 `pause_inspection_job(burst_yjob_job_id)` 暂停 burst job，并把 `burst_state.active` 置 False，结束 burst 生命周期。
- 否则正常执行，结束后 `executed_count += 1` 写回 `burst_state`。

burst 的暂停依赖外部 YJob 调度（`pause_inspection_job`），暂停失败仅告警不阻断状态翻转——`active` 仍会被置 False，避免下次再跑。

## 并发槽

scheduled 与 burst 在真正执行前都要 `_acquire_inspection_slot()`（见 [[executor/dispatch-model.md]] 的并发槽机制），拿不到槽（600s 超时）就放弃本次，不排队堆积。槽计数对两种 run_mode 共享。

## Happy path（`_run_inspection`）

1. 读 `InspectionTaskStore` 取任务；任务不存在 / `enabled=False`（manual 即 `ignore_disabled` 时除外）→ 跳过。
2. **风控双闸**（非 ignore_disabled 时）：`is_restricted("disable_inspection", task_id)` 任务级禁用、`check_agent_disabled(agent_name)` agent 级禁用，命中任一则跳过，且**不落 request_log / report**。
3. 生成 `trace_id` / `session_id`，`register_trace(trace_id)` 写入 Redis 心跳索引（供 [[executor/trace-recovery.md]] 检测中断）。
4. 落 `request_log`（source=`inspection`，metadata 带 `task_id`/`run_mode`/`instruction_hash`/可选 `model`）；落库失败则 `unregister_trace` 后退出。
5. `get_agent_for_request(agent_name)` 解析 endpoint agent（lookup miss 回落 coordinator），在 `trace_name_scope` 内 `agent.run(...)` 执行。
6. 报告优先取 agent 主动写的 `inspection` report；agent 未写则用 answer 兜底 `create_report`。
7. 可选写飞书 wiki 文档（`feishu_output_wiki_link` 配置时，失败仅告警）。
8. `_trigger_inspection_notify`：配了 `notify_group` / `notify_persons` 才发；正式结论先用 `FastTaskAgent` 生成 ≤500 字符的企微 Markdown 摘要，挂在主 agent root span 下形成 `coordinator-agent > summary` 层次。
9. `update_answer(trace_id, answer)` 回写。

## 异常分支

agent 运行抛错时：发 `agent_error` metric（best-effort），发**错误通知**（`is_error=True`，跳过摘要生成），把 `[Error] {e}` 写入 `request_log.answer`。无论成功失败，`finally` 中 `completed=True` 时都会 `unregister_trace` 并 `cleanup_session_artifacts`——清掉心跳与会话产物目录，避免被 trace-recovery 误判为中断。endpoint agent 解析特意放在 `try` 内，使早期失败也走错误通知 + 清理路径。

## instruction_hash 的语义

`compute_instruction_hash(instruction, agent_name) = sha256(instruction.strip() + "|" + agent_name)`。**model 故意不参与**：同 agent 内切换模型视为同一"版本"，避免模型运营导致基线断档。未提供 agent 回落 `"default"`。该 hash 是 [[executor/inspection-auto-adoption.md]] 判定"同版本"的依据。
