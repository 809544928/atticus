---
summary: 事件驱动后台 job 层：YJob worker 通过 run_on_main_loop 复用主 loop，含巡检/采纳/trace 采集与清理/中断恢复/Mongo 写执行六类 job 与多种单飞/幂等机制。
---
# INDEX: executor

## Module Summary

事件驱动的后台 job 执行层：YJob worker 线程通过 `run_on_main_loop` 复用 uvicorn 主 event loop，handler 注册链路 + 多种单飞/并发/跨 Pod 幂等机制是这一层的核心约束。覆盖巡检（scheduled/burst/manual）、自动采纳/冻结提醒、Langfuse trace 采集与清理、trace 中断恢复和 Mongo 写执行六类 job。改这里要先理解线程边界——handler 是 sync worker 线程，必须把协程提交回主 loop。

## Documents

| Doc ID | Summary | When To Read |
| --- | --- | --- |
| `executor/dispatch-model.md` | YJob worker→主 loop 的桥接、handler 注册、三种单飞/幂等机制（process-lock / 并发槽 / Redis 抢占）。 | 新增 handler、改并发/幂等策略、排查 worker 线程相关 mongo 复位问题。 |
| `executor/inspection-run.md` | 巡检 job：scheduled/burst/manual 触发与互斥、风控双闸、并发槽、happy/异常路径、instruction_hash 语义。 | 改巡检触发、调整 burst/scheduled 互斥、修改 instruction_hash 计算口径。 |
| `executor/inspection-auto-adoption.md` | 自动采纳与冻结提醒两个周期 job 的执行壳：参数防御解析与 scheduled-only 适用范围。 | 改自动采纳/冻结提醒的 job 触发口径或与 services 层的边界。 |
| `executor/trace-recovery.md` | 中断 trace 恢复：Redis 心跳 TTL 判活、SET NX 跨 Pod 抢占、按 source 分流重试或写失败。 | 修改 trace 中断恢复策略、调整 Pod 心跳/抢占间隔、新增需要恢复的 source。 |
| `executor/langfuse-trace-collect.md` | Langfuse trace 采集到 InfluxDB：窗口与幂等(replace)约束、进程级单飞、Langfuse 未启用时跳过。 | 改 trace 采集窗口、调整 measurement/tags 写入语义、解释 metric 缺数据。 |
| `executor/langfuse-trace-cleanup.md` | Langfuse trace 清理 job：按 timestamp.asc 批量删除超过 retention_days 的旧 trace，retention_days>=30 + max_delete_per_run + interval_seconds 三重安全阀。 | 调整 retention 周期/批次/节流，排查 Langfuse 异步删除队列积压。 |
| `executor/mongo-execution.md` | Mongo 写执行 job：写白名单、结构化 error、best-effort 回调、无内建幂等需调用方自保。 | 新增 mongo 写操作支持、调整错误返回语义或回调处理。 |
