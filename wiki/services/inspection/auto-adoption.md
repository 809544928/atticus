---
type: rule
summary: 巡检同版本自动采纳与耗时劣化判定规则：baseline 计算、连续超阈暂停任务、幂等与跳过条件
sources:
- src/atticus/services/inspection_auto_adoption.py
- src/atticus/services/inspection_auto_adoption.py#run_auto_adoption()
- src/atticus/services/inspection_auto_adoption.py#compute_baseline()
- src/atticus/services/inspection_auto_adoption.py#_count_consecutive_degraded()
- src/atticus/infra/report_store.py#find_auto_adoption_candidates
links:
- executor/inspection-auto-adoption.md
- services/inspection/task-lifecycle.md
hash: a642fbb70ab0499c755a2c09d060ee2999bc33bc1f88c02157ac562868df9d8a
---
# 巡检自动采纳与劣化规则

## 适用条件

`run_auto_adoption` 周期扫描近 `lookbackMinutes`（默认 30）内未反馈、未处理过的 **正式** 巡检报告，逐条决定「同版本默认点赞」还是「确认劣化并暂停任务」。命中集要求 `report_type=inspection` 且 `run_mode ∈ {scheduled, burst}`：burst 在采纳漏斗与 baseline 中与 scheduled 同类处理。`run_mode=manual` 的试跑、discuss 类报告以及 `[Error]` 开头的失败执行均不在扫描集内。

## 候选与跳过规则

命中候选要求 `adoption_source` 缺省（已采纳的不再命中，天然幂等）。逐条处理前 **实时查询任务最新状态**：

- 缺 `report_id` / `trace_id` / `task_id` → 计 `skipped_missing`。
- 任务不存在或对应 `request_log` 查不到 → `skipped_missing`。
- 任务 `auto_adoption_enabled=False` → `skipped_disabled`（避免暂停期骚扰；也意味着前序候选若已触发暂停，后续同任务候选自然跳过）。

任务静态信息（name、通知配置）缓存，但 `auto_adoption_enabled` 每条实时查 DB。

## 决策链（自上而下，命中即停）

1. **缺 `instruction_hash` 或 `duration_ms`，或 duration 解析失败** → 直接 auto-adopt（无法判定耗时的兜底）。
2. **基线样本不足** → 直接 auto-adopt。`compute_baseline` 仅在有效样本数 **达到 `max_sample_count`（默认 10）** 时才给出 `baseline_avg`，否则返回 None 视为样本不足。
3. **未超阈值**（`duration_ms ≤ baseline_avg × degradationRatio`，默认 ratio 1.5）→ auto-adopt。
4. **超阈值但连续次数不够**（`1 + 历史连续超阈数 < consecutiveCount`，默认 2）→ 仍 auto-adopt，并 `mark_degraded_adopted(trace_id)` 打标（该样本后续不计入 baseline）。
5. **达到连续阈值** → 先 auto-adopt 本条并打 `degraded_adopted`，再立即把任务 `auto_adoption_enabled` 置 False 并记 `auto_adoption_meta.operated_by = system:auto-adoption`，按配置发企微劣化通知。

## Baseline 计算口径（`compute_baseline`）

输入是 `list_baseline_logs` 按 timestamp DESC 的日志（已剔除当前 trace）：

- 遇 `metadata.baseline_cutoff=True` 即停，该条及更旧全部弃用（auto_adoption 从关到开时会打 cutoff 封旧日志，见 [[services/inspection/task-lifecycle.md]]）。
- 跳过 `answer` 以 `[Error]` 开头的失败执行。
- 跳过 `metadata.degraded_adopted=True`（曾劣化但因不连续而采纳的样本）。
- 取最多 `max_sample_count` 条正 `duration_ms`，用算术均值（`fmean`）。

## 连续劣化计数口径（`_count_consecutive_degraded`）

从新到旧数连续超阈条数，遇正常样本即停。失败日志（`[Error]`）对连续性 **不打断也不计数**（与 baseline 一致）；缺 `duration_ms` 则保守停止。最终连续数 = `1（当前条）+ 历史连续数`。

## 采纳写入语义（`_auto_adopt`）

调 `feedback_report(feedback="useful", feedback_by="system:auto-adoption", adoption_source="auto")`，再尽力同步 `request_logs.feedback="useful"`。`feedback_report` 失败直接 return（本轮不计采纳，下轮重试）；`request_logs` 同步失败仅 debug，不影响采纳结果。

## 暂停后的失败重试

达到连续阈值后若 `task_store.update` 暂停失败，本条 continue 不计 `degraded`，下轮重新评估。通知失败仅告警，不回滚暂停状态。所有阈值参数（lookback/maxSample/ratio/consecutive/notify）经 `parse_job_params` 从 Yjob params 解析，未显式传入的回退到默认。
