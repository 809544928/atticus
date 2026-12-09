---
type: tech-doc
summary: Trace 中断恢复 job：靠 Redis 心跳 TTL 判定 owning Pod 死活，SET NX 跨 Pod 抢占同一 trace，按 source 分流为重试(report 类)或写中断提示标记失败(会话类)
sources:
- src/atticus/executor/handlers/trace_recovery_handler.py#_do_recover()
- src/atticus/executor/handlers/trace_recovery_handler.py#_retry_trace()
- src/atticus/executor/handlers/trace_recovery_handler.py#_mark_trace_failed()
- src/atticus/infra/trace_heartbeat.py#scan_active_traces()
- src/atticus/infra/trace_heartbeat.py#is_pod_alive()
links:
- executor/dispatch-model.md
- executor/inspection-run.md
hash: 64eee7d3f8b2420fe7fa3cda079eee8a0ae45522a12cbe4db7f68b04bd422439
---

# Trace 中断恢复

Pod 重启 / OOM 会让正在执行的 Agent 运行半途中断，留下没有 answer 的 `request_log`。Trace recovery job 周期扫描这类"主人已死"的活跃 trace，按来源决定重试还是标记失败。分发机制见 [[executor/dispatch-model.md]]。

## Scope

覆盖 `trace_recovery_handler` 的中断检测、跨 Pod 抢占、重试 vs 标记失败的分流。心跳键的 TTL 与续期由 `infra/trace_heartbeat.py` 拥有，本页只用其语义。

## Invariants / Do-not-break

- **死活判定靠 TTL，不靠 EXISTS**。Pod 心跳键 `atticus:pod:{pod_id}`（TTL 30s，每 10s 续）过期即视为 Pod 死亡；trace 索引键 `atticus:trace:active:{trace_id}`（TTL 600s）的存在表示该 trace 仍"活跃"。一个活跃 trace 指向一个已过期的 pod 心跳 ⇒ 判定中断。
- **同一 trace 只能被一个 Pod 恢复**。多 Pod 都跑此 job，靠 Redis `SET claim_key NX EX 300` 抢占；抢不到的 Pod 跳过。claim 在处理结束后释放，使失败的 trace 能被后续轮次重试。
- 重试前必须复核 `request_log`：doc 不存在 → 清心跳退出；`doc.answer` 已非空（说明原 Pod 其实完成了或已被恢复）→ 清心跳退出，不重复执行。

## 检测与抢占流程

```mermaid
flowchart TD
    A[scan_active_traces] --> B{有活跃 trace?}
    B -- 无 --> Z[结束]
    B -- 有 --> C[逐个 is_pod_alive\n按 pod_id 缓存结果]
    C --> D{owning Pod 存活?}
    D -- 是 --> Z
    D -- 否 --> E[加入 interrupted 列表]
    E --> F[并发恢复 sem=5]
    F --> G[SET claim NX EX 300]
    G -- 抢到 --> H[复核 request_log]
    G -- 未抢到 --> Z
    H --> I{answer 已存在?}
    I -- 是 --> J[unregister_trace]
    I -- 否 --> K{source 可重试?}
    K -- 是 --> L[重跑 Agent]
    K -- 否 --> M[写入中断提示语 + 标记失败]
```

恢复并发上限 `MAX_CONCURRENT_RETRIES=5`（`asyncio.Semaphore`）。`is_pod_alive` 结果按 `pod_id` 缓存，避免同 Pod 的多个 trace 重复查。

## 重试 vs 标记失败

按 `request_log.source` 分流，可重试来源为 `_RETRYABLE_SOURCES = {alert_analysis, alert_reanalyze, inspection}`：

- **可重试（report 类）**：重新 `register_trace` 并 `agent.run(...)` 重跑。
  - `inspection` 走 `_retry_inspection`，重建 context（source=inspection）、取报告、可选写飞书、复用 [[executor/inspection-run.md]] 的 `_trigger_inspection_notify` 发通知。
  - 其余走 `_retry_alert_analysis`，重建 alert center context（`request_from=REQUEST_FROM_ALERT_CENTER`，payload 带 ticketId + metadata）。
  - 两者都在 `finally` 中 `completed` 时 `unregister_trace` + `cleanup_session_artifacts`，与正常路径对齐。
- **不可重试（conversation 类等其它 source）**：把固定话术「抱歉，处理过程中服务重启，请稍后重试。」写入 `request_log.answer`，`unregister_trace`。不重跑——交互式会话已无前端等待，重跑无意义。

重试失败时与正常巡检一致：发 `agent_error` metric、发错误通知（inspection 才发）、把 `[Error]` 写入 answer，仍走清理。
