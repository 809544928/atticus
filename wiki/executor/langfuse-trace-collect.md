---
type: tech-doc
summary: Langfuse trace 采集 job：窗口计算(lookback_minutes/end_back_seconds)与幂等(measurement+tags+timestamp replace)约束，进程级单飞锁，Langfuse 未启用时跳过
sources:
- src/atticus/executor/handlers/langfuse_trace_collect_handler.py#register()
- src/atticus/executor/handlers/langfuse_trace_collect_handler.py#_run_collection()
links:
- executor/dispatch-model.md
- infra/langfuse-trace-stitching.md
hash: be7d8e9faa331012de6183d05e247fb0e27c68848f497f3789b2f121d6f7814b
---

# Langfuse trace 采集 job

周期把最近一段时间的 Langfuse trace 快照写入 InfluxDB，供质量指标读取。handler 负责窗口计算与单飞，采集逻辑在 `services/langfuse_trace_collector.py::collect_window`。分发机制见 [[executor/dispatch-model.md]]。

## Scope

覆盖 `langfuse_trace_collect_handler` 的时间窗口语义、幂等约束与单飞。Trace→InfluxDB 的字段映射、指标定义属于 services 层。

## Invariants / Do-not-break

- **窗口必须有重叠余量**。`lookback_minutes`（默认 30）应 ≥ cron 周期；写入按 `measurement + tags + timestamp` 幂等 replace，重叠不会重复计数，但窗口短于周期会漏 trace。
- `end_back_seconds`（默认 60）把窗口上界从 now 往回推，给 Langfuse 时间 finalize in-flight trace。最近一分钟系统性欠采集时调大此值。
- class name `com.atticus.langfuse.LangfuseTraceCollectJob` 是与 YJob Admin 的契约。

## 窗口计算与单飞

handler 防御式读参（转换失败回默认；`lookback_minutes<=0` 回默认，`end_back_seconds<0` 归零），算出 `end = now - end_back_seconds`、`start = end - lookback_minutes`，再 `run_on_main_loop(collect_window(start, end))`。

单飞与 [[executor/dispatch-model.md]] 中 quality_risk 同构：进程级 `threading.Lock + _running` 布尔，前一次在跑就跳过本次。Langfuse 未启用（`is_langfuse_enabled()` 为假）时协程直接返回。

采集结果记录 `scanned / emitted / failed_traces / error_observations / skipped` 计数，便于排查欠采集与失败 trace。
