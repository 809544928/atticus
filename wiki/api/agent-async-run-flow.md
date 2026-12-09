---
type: tech-doc
summary: Agent 执行入口的提交-轮询异步契约：trace 注册、llm_task_pool 调度、后台流式/非流式执行、Redis+MongoDB 双写顺序与 pendingTrace 合并读
sources:
- src/atticus/api/chat/chat.py
- src/atticus/api/chat/chat.py#_process_in_background_impl()
- src/atticus/api/agent/run_routes.py#_run_in_background()
- src/atticus/api/agent/run_routes.py#agent_run()
- src/atticus/api/chat/chat_history.py#get_pending_trace()
links:
- api/alert-analysis-flow.md
- api/chat-send-flow.md
hash: 231540f09aad74f1cf05cb90f99267a0d4548d4bf6190d96cf9d0cc0b06621fc
---
## Scope

适用于所有"提交即返回、客户端轮询取结果"的 Agent 执行入口：`/atticus/chat/send`（流式）、`/atticus/agent/{agent_name}/run`（非流式）、`/atticus/alert-analysis/reanalyze`（见 [[api/alert-analysis-flow]]）。这些入口不在请求生命周期内运行 Agent，而是把执行排进后台任务池，由前端轮询 `/atticus/chat/session/pendingTrace` 取进度与最终结果。

不覆盖 `/atticus/chat/send-sync`：它在请求内同步等待 `agent.run()` 完成并直接返回 answer，仅用于网关不支持流式的测试场景，不走任务池、不写 Redis 流。

## Invariants / Do-not-break

- **answer 落库必须先于 Redis `mark_done`。** 流式背景任务在 `_process_in_background_impl` 中先 `RequestLogStore.update_answer()` 再 `stream_store.mark_done(trace_id)`。前端一旦从 pendingTrace 看到 `answered=true` 会立刻拉 session detail，若顺序颠倒会读到空 answer。
- **`register_trace` 与 `unregister_trace` 必须配对。** 入口在提交任务前 `register_trace(trace_id)`；背景任务在 `finally` 中仅当 `completed=True` 时 `unregister_trace` 并 `cleanup_session_artifacts(session_id)`。异常路径若未完成则不注销，由 trace heartbeat 机制兜底恢复。
- **风控前置于任务提交。** `/run` 在提交前调 `check_agent_disabled`；被禁用时直接把 `blocked_msg` 写进 request_logs 的 answer 并跳过任务提交，仍返回 traceId/sessionId（前端按已完成处理）。`/send` 的风控（`check_user_frozen` + `check_agent_disabled`）发生在背景任务内部，命中时写 answer + push message + `mark_done`。两者差异见下。

## Submit-then-Poll Contract

入口侧（请求线程）的统一动作：分配 `trace_id` / `session_id` → `RequestLogStore.log_request()` 落一条空 answer 的请求日志 → `register_trace` → `get_task_pool().submit(trace_id, coro_factory, priority)` → 立即返回 `SendMessageBody(traceId, sessionId)`。

任务池按来源分配优先级：`PRIORITY_ALERT_ANALYSIS`（alert_analysis）> `PRIORITY_AGENT_RUN` / `PRIORITY_CHAT`。`coro_factory` 是 lambda 延迟构造协程，由池在有空闲槽时调度。

```mermaid
sequenceDiagram
    participant FE as Frontend
    participant API as Route (send/run)
    participant Pool as llm_task_pool
    participant BG as background coro
    participant Redis as ChatStreamStore
    participant Mongo as RequestLogStore

    FE->>API: POST /send | /run
    API->>Mongo: log_request (answer=empty)
    API->>API: register_trace
    API->>Pool: submit(trace_id, coro, priority)
    API-->>FE: traceId + sessionId
    Pool->>BG: run coro (when slot free)
    loop agent.stream() events (/send only)
        BG->>Redis: push_event(tool_start/end, subagent_*)
    end
    BG->>Mongo: update_answer(final)
    BG->>Redis: mark_done
    loop poll
        FE->>API: GET /session/pendingTrace?traceId
        API->>Mongo: get_trace_by_id
        API->>Redis: get_snapshot (if no answer yet)
        API-->>FE: events + answered flag
    end
```

## Streaming vs Non-streaming Backgrounds

| | `/chat/send` → `_process_in_background_impl` | `/agent/{name}/run` → `_run_in_background` |
| --- | --- | --- |
| Agent 驱动 | `agent.stream()`，逐事件消费 | `agent.run()`，一次性拿 result |
| Redis 写入 | 写 `tool_start/tool_end/subagent_start/subagent_end`；`content_delta` 仅本地累加不写 Redis；`message` 作为最终 answer | 不写流；只 `update_answer` |
| 风控时机 | 背景任务内（frozen user / disabled agent → 写 answer + push + mark_done） | 入口处（disabled agent → 写 answer 跳过提交） |
| answer 兜底 | 无 `message` 事件时用累加的 `content_delta`，再退到 "No response generated" | 从 result.messages 末条提取文本，空则 "No response generated" |
| 报告持久化 | Agent 内部通过 `write_report` 工具写 reports 表；request_logs 只存 final answer 作 fallback | 同左 |

## pendingTrace 读取路径

`get_pending_trace` 是 Redis + MongoDB 的合并读：

1. 先查 MongoDB。doc 有非空 answer → 直接返回 `answered=true`，不碰 Redis。
2. 无 answer → 读 Redis snapshot 取实时 `events` 和 `done`。
3. doc 尚未落库（`/send` 刚返回、`log_request` 未提交的竞态）→ 若有 Redis snapshot 返回流式数据，否则 `trace=None`。
4. doc 存在但无 answer → 用 doc 的 query/timestamp 合并 Redis 的 events/done 返回。

`content_delta` 不写 Redis，所以轮询期间前端只展示工具/子 Agent 生命周期事件与阶段性 `message`，token 级增量仅用于 MongoDB 最终落库的兜底累加。

## 并发与会话

`/chat/send` 用对话进行中锁 `send_lock_key(mail, session_id)`：`try_acquire_send_lock` 失败返回 `CONVERSATION_IN_PROGRESS`，背景任务 `finally` 中 `release_send_lock`。`/run` 无此锁（面向自动化调用）。会话产物目录 `_session_artifacts_dir` 注入 context，完成后由 `cleanup_session_artifacts` 清理。
