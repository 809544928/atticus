---
summary: 巡检任务子域：任务/双 Yjob 生命周期、同版本自动采纳与耗时劣化、长期无反馈冻结提醒；run_mode 三态中 scheduled 与 burst 在采纳漏斗中同类入选，manual 为试跑边界。
hash: dcfad2b80fc8655829d281aac587f5fe59fca211a60995a3e622dfd268d59cfe
---
# INDEX: services/inspection

## Module Summary

巡检任务子域：覆盖任务生命周期与 Yjob 双 job 同步、同版本自动采纳和耗时劣化判定、长期无反馈下的冻结提醒。这里是最容易把规则当流水账的区域——`run_mode` 三态（scheduled/burst/manual）中 scheduled 与 burst 在采纳漏斗与 baseline 中同类入选、`baseline_cutoff` 封印、连续超阈暂停等都是规则不是 CRUD。executor 层的 inspection-run / auto-adoption job 是这里的运行时入口（见 [[executor/inspection-run]]、[[executor/inspection-auto-adoption]]）。

## Documents

| Doc ID | Summary | When To Read |
| --- | --- | --- |
| `services/inspection/auto-adoption.md` | 同版本自动采纳与耗时劣化判定：baseline 计算、连续超阈、幂等与跳过条件；scheduled/burst 同类入扫描集。 | 改自动采纳规则、调整 baseline/降级阈值、解释为什么某次没自动采纳。 |
| `services/inspection/freeze-reminder.md` | 冻结提醒：天数/执行次数/反馈率三维触发、上限升级到人。 | 修改提醒触发规则或升级链路、解释为什么没收到提醒/收到太多提醒。 |
| `services/inspection/task-lifecycle.md` | 任务创建/更新与 Yjob 双 job 同步、autoAdoption 切换副作用、burst 状态机。 | 改任务字段写入路径、调整 cron/burst 调度同步、排查任务状态与 job 不一致。 |
