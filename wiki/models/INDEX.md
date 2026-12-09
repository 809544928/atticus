---
summary: 只沉淀承载状态机/枚举语义/跨模块契约的模型：质量风险枚举与去重锚点、chat blockedReason 契约、巡检任务的运行时状态语义。
hash: 4e4e83de8203e11f9934424f3a42d76201d57fcc9d67d237428d67bca75b494a
---
# INDEX: models

## Module Summary

只沉淀承载状态机/枚举语义/跨模块契约的模型；普通字段定义不在此。覆盖质量风险枚举（含去重锚点）、open-send-mcp 的 blockedReason 契约（answer 永远非空）、和巡检任务模型的状态语义（用户配置/系统运行时分写、autoAdoption 触发 baseline_cutoff）。

## Documents

| Doc ID | Summary | When To Read |
| --- | --- | --- |
| `models/quality-risk-enums.md` | RiskType（兼去重锚点）/RiskLevel/ScanStatus/RiskActionType 与两段式扫描契约。 | 新增 RiskType、修改 risk 枚举、调整 dedup/scan 流水线契约。 |
| `models/chat-blocked-reason.md` | open-send-mcp 的 blockedReason 枚举与 answer-非空不变量、风控/超时区分。 | 新增 blockedReason、改 answer 兜底逻辑、解释 answered/blockedReason 联动。 |
| `models/inspection-task-model.md` | 巡检任务的 burstConfig vs burstState 写权分离、autoAdoption 的 baseline_cutoff 触发、统计口径。 | 修改巡检任务字段、调整 burst 状态写权、改采纳率/runMode 统计口径。 |
