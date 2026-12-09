---
type: tech-doc
summary: Langfuse trace 清理 job：按 timestamp.asc 从最早起批量删除超过 retention_days 的 trace，retention_days>=30 硬下限 + max_delete_per_run 单次上限 + 进程级单飞 + interval_seconds 节流四件套
sources:
- src/atticus/executor/handlers/langfuse_trace_cleanup_handler.py#register()
- src/atticus/executor/handlers/langfuse_trace_cleanup_handler.py#sanitise_params()
- src/atticus/services/langfuse_trace_cleanup.py#cleanup_old_traces()
- src/atticus/tools/langfuse_query/client.py#delete_traces()
links:
- executor/dispatch-model.md
- executor/langfuse-trace-collect.md
---

# Langfuse trace 清理 job

周期按创建时间从最早起批量删除 Langfuse 历史 trace，参数控制保留窗口与单次规模。handler 负责参数防御与单飞，删除逻辑在 `services/langfuse_trace_cleanup.py::cleanup_old_traces`，DELETE 调用封装在 `LangfuseClient.delete_traces`。分发机制见 [[executor/dispatch-model.md]]。

## Scope

覆盖 `langfuse_trace_cleanup_handler` 的参数语义、单飞、安全阀、节流。Langfuse 自身异步删除队列（BullMQ → ClickHouse → blob storage）行为属于 Langfuse 侧，本文不展开。

## Invariants / Do-not-break

- **retention_days 硬下限 30**：handler 把任何 `<30` 的输入强制改为 30 并 WARN，避免误删近期数据。改这条要同步更新此文档与单测。
- **不走客户端重试**。`LangfuseClient._public_delete` 故意不带 `@with_retry`：DELETE 在 Langfuse 侧会再次入队，重试会放大队列压力且每次都返回 200，调用方无法判断真实重复。任何瞬时失败由 `cleanup_old_traces` log + `errors` 计数后 break 本轮，下次 cron 自然续上。
- **按 timestamp 推进游标 + 进程内 ID 去重**。Langfuse 删除异步入队，刚 DELETE 的行在下次查询里还会出现；service 用上一批的 max(timestamp) 作为下一批的 `fromTimestamp`，并维护 `seen_ids` 集合，避免对同一 ID 反复发起 DELETE 浪费 Langfuse 队列容量。
- class name `com.atticus.langfuse.LangfuseTraceCleanupJob` 是与 YJob Admin 的契约。

## 参数与默认值

handler 防御式读参（转换失败回默认）：

| 参数 | 默认 | 范围/clamp | 用途 |
| --- | --- | --- | --- |
| `retention_days` | 60 | 硬下限 30（<30 → 30 + WARN） | 删 `< now - retention_days` 的 trace |
| `batch_size` | 50 | clamp `[1, 100]` | 单次 `DELETE /api/public/traces` 带多少 traceId |
| `max_delete_per_run` | 5000 | clamp `>= batch_size` | 单次 job 运行总上限，大积压分多次 cron 消化 |
| `interval_seconds` | 1.0 | clamp `[0, 60]` | 两批 DELETE 之间 sleep，给 Langfuse 后台队列让位 |

cutoff 用 UTC 计算（`now - retention_days`），ISO-8601 秒精度发给 Langfuse。

## 删除节奏

游标 `from_ts` 初始为 `1970-01-01T00:00:00Z`，每轮循环：

1. `list_traces(fromTimestamp=from_ts, toTimestamp=cutoff, page=1, limit=min(batch_size, remaining), orderBy=timestamp.asc)`
2. 收集 `(id, timestamp)`：过滤非 dict / 空 id；用 `seen_ids` 去重，本轮已删过的跳过；记录本批 max(timestamp)
3. `delete_traces(ids)`（空列表跳过 HTTP；超出 page_limit 截断防止越过 max_delete_per_run）
4. `seen_ids.update(ids)`；`from_ts ← max(timestamp)`
5. `await asyncio.sleep(interval_seconds)`（`>0` 时）

结束条件（任一命中即停）：
- `deleted_count >= max_delete_per_run`
- 当页返回空（无更多旧 trace）
- max(timestamp) 与游标相同 → 无法推进（避免死循环；线上极少发生，需 trace 缺少 timestamp 字段才会出现）
- 当页返回数 `< page_limit`（视为尾部已到）
- HTTP 异常（log + `errors` 计数，**不抛**）

## 单飞与启用前置

单飞与 [[executor/langfuse-trace-collect.md]] 同构：进程级 `threading.Lock + _running` 布尔，前一次在跑就跳过本次。Langfuse 未启用（`is_langfuse_enabled()` 为假）时协程直接返回，不影响其他后台 job。

## 操作建议

- **首次上线**：把 `max_delete_per_run` 调小（如 500）观察一次 cron，确认 cutoff、计数、Langfuse 队列状态正常后再恢复 5000。
- **积压追赶**：若 `deleted_count` 持续 == `max_delete_per_run`，说明在追赶积压；可临时提高 `max_delete_per_run` 或缩短 cron 间隔，但要留意 Langfuse 侧 ClickHouse 删除速率。
- **触发 429 / 队列拥塞**：调大 `interval_seconds`（如 5）或减小 `batch_size`。
- **UI 上看不到删除生效**：Langfuse 删除是异步的（参考官方 [Data Deletion](https://langfuse.com/docs/administration/data-deletion)），通常 15 分钟内可见，自托管大批量可能更久；handler log 返回 200 仅代表已入队。
