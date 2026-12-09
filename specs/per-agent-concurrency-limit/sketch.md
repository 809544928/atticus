**Workspace**: `per-agent-concurrency-limit`
**Created**: 2026-06-04

---

## 目标

为 Atticus 增加 per-agent 并发上限：某 agent 跨 Pod 正在跑的分析数达到阈值时，新 `agent_run` / `reanalyze` / chat 请求直接硬拒绝。

同时把 trace 生命周期管理（注册、续期、限流配额）统一到 `infra/trace_lifecycle.py`。

非目标：用户/token/QPS 限流、LLMTaskPool 排队、Pod 级 LLM 上限、删除 inspection 的 `_acquire_inspection_slot`。

## 数据结构

```
atticus:pod:{pod_id}              String, TTL 30s,  10s 续期        ← Pod 心跳
atticus:agent_running:{agent}     ZSET  member=trace_id score=registered_at_ms  ← 限流配额
atticus:trace:lifecycle           ZSET  member=trace_id score=last_heartbeat_ms ← recovery 扫描入口
atticus:trace:meta:{trace_id}     Hash  TTL 1h                      ← pod_id/agent_name/source/started_at
```

进程内：
```
_active_traces: set[str]            ← 本 Pod 的活跃 trace_id
_renewal_task: asyncio.Task | None  ← 全 Pod 共享 renewal loop
```

常量：`_FALLBACK_AGENT_LIMIT = 20`, `_LIFECYCLE_TTL_MS = 30 * 60 * 1000`, `_RENEW_INTERVAL_S = 5 * 60`, `_META_TTL_S = 60 * 60`。

**关键设计**：
- **agent_running 是限流配额的权威数据**（ZCARD O(1) 读 + Lua 原子判定），消除 burst 超限风险
- **lifecycle 是 recovery 扫描入口**（按 score 找 score_timeout，按 meta 找 pod_dead）
- **agent_running 跟随 lifecycle 收敛**：renewal loop 只刷 lifecycle 不刷 agent_running；reconcile 对照 lifecycle 清 agent_running 里多余的成员
- **清理顺序：先释放配额，再清状态**——所有清理路径必须先 ZREM agent_running，避免业务结束但 slot 被卡死
- **Cluster 兼容**：唯一 Lua 脚本只动 `agent_running:{agent}` 单 key；其余跨 key 走 pipeline + 应用层逻辑

## 核心 API（`infra/trace_lifecycle.py`）

### Lua 脚本（唯一，单 key）

```lua
-- _REGISTER_LIMIT_LUA
-- KEYS[1] = atticus:agent_running:{agent}
-- ARGV   = trace_id, limit, now_ms
-- 返回   = {acquired(0/1), count_after}
local cnt = redis.call('ZCARD', KEYS[1])
if cnt >= tonumber(ARGV[2]) then
    return {0, cnt}
end
redis.call('ZADD', KEYS[1], ARGV[3], ARGV[1])
return {1, cnt + 1}
```

### 流程

**register_trace(trace_id, agent_name, source, enforce_limit=True) → (acquired, count, limit)**
1. enforce_limit=True：EVAL Lua → 返回 acquired=0 直接拒；enforce_limit=False：跳过判定直接 ZADD 占位
2. pipeline 写 lifecycle ZADD + meta HSET + meta EXPIRE
3. 任何一步失败：先 ZREM agent_running 回滚配额，再清 lifecycle/meta
4. 全部成功才 `_active_traces.add(trace_id)`
5. Redis 故障 → fail-open `(True, 0, 0)`

**unregister_trace(trace_id)**
1. `_active_traces.discard(trace_id)`
2. HGET meta agent_name（必须在 DEL meta 之前）
3. pipeline 按顺序：ZREM agent_running → ZREM lifecycle → DEL meta
4. 顺序关键：即使 pipeline 中途失败，配额已最先释放
5. meta 已丢导致拿不到 agent_name → reconcile 兜底清

**scan_interrupted_traces() → list[dict]**

遍历 lifecycle ZSET，按以下顺序分类：
- meta 不存在 → `meta_missing`
- meta.pod_id 心跳不存在 → `pod_dead`
- score < now - LIFECYCLE_TTL_MS（且未被上面标记）→ `score_timeout`

返回 `{trace_id, agent_name, source, pod_id, reason}`，不做任何清理（交给 recovery 处理后调 unregister）。

**reconcile_agent_zsets(grace_ms=5min)**

recovery 末尾调一次：以 lifecycle 为 SoT，清掉 agent_running 里 lifecycle 已经没有的成员。纯幂等，多 Pod 并发跑无害。

**关键：grace window 避免 register/reconcile 竞态**

register 是两步写（Lua ZADD agent_running → pipeline ZADD lifecycle），存在毫秒级"agent_running 已写、lifecycle 未写"的瞬态。如果 reconcile 直接拿 lifecycle 当 SoT 全量对账，会误把这种 in-flight 成员当 orphan 删除，导致反向泄漏（trace 在跑但不占名额，agent 超限）。

解决：reconcile 用 `ZRANGEBYSCORE agent_running:{a} -inf (now - grace_ms)` 只看"老成员"，5min grace 远大于任何正常 register/pipeline 时延（毫秒级），同时与 recovery 调度周期对齐——下一轮就能清。

```python
lifecycle_members = set(await r.zrange(_ZSET_KEY, 0, -1))
async for key in r.scan_iter(match="atticus:agent_running:*"):
    agent_members = set(await r.zrange(key, 0, -1))
    stale = agent_members - lifecycle_members
    if stale:
        await r.zrem(key, *stale)
```

**get_agent_concurrency_snapshot() → list[dict]**

SCAN agent_running:* + pipeline ZCARD（O(1)）+ EXISTS pod 过滤死 Pod 占位。需要 trace 详情时再 ZRANGE + HGETALL 展开。

### Renewal Loop（全 Pod 共享）

每 5min 执行：
```python
tids = list(_active_traces)
pipeline:
  for tid in tids:
    ZADD lifecycle {tid: now} XX     # XX 防 unregister 竞态
    EXPIRE meta:{tid} _META_TTL_S
```

不刷 agent_running（其 score 是 registered_at，不随续期变化；清理由 reconcile 对账完成）。

## 入口接入

三层并发控制并存：

| 层 | 作用域 | 满了行为 |
|---|---|---|
| per-agent lifecycle（本次新增） | 全局 Redis | 硬拒，返回 RATE_LIMITED |
| per-Pod LLMTaskPool | 单 Pod | 排队 |
| per-Pod inspection 信号量 | 单 Pod（仅巡检） | 阻塞排队 |

调用顺序：`风控 → lifecycle.register_trace → log_request → LLMTaskPool → _run_in_background (finally: unregister_trace)`

| 入口 | enforce_limit | 失败行为 |
|---|---|---|
| agent_run / reanalyze_ticket / chat / open_chat / open_chat_mcp | True | 返回 `RATE_LIMITED`，不写 request_log |
| inspection_handler / quality_risk_scan | True | warn + 跳过本轮 |
| trace_recovery_handler._retry_* | **False** | 永远成功（否则中断 trace 永久卡死） |

**recovery 必须 `enforce_limit=False`**：满负荷时 Pod 崩溃，若 recovery 也判 limit 会因新请求挤占而无法接管。

被拒返回（所有用户入口统一）：
```python
StatusInfo.error("当前 agent 并发已达上限，请稍后再试", BizCode.RATE_LIMITED)
```

错误码：`BizCode.RATE_LIMITED = 10004`。

配置项：
- `agent_max_concurrent`: JSON dict, e.g. `{"default": 30, "alert_xxx": 5}`，缺省 `_FALLBACK_AGENT_LIMIT`
- `legacy_trace_compat_enabled`: bool, 动态配置；上线后保持 True ≥1 周让老索引自然过期，之后置 False

## Recovery 流程（`trace_recovery_handler.py`）

```
1. interrupted = scan_interrupted_traces()
   (legacy_trace_compat_enabled=True 时额外扫老 atticus:trace:active_set 补 pod_dead)
2. 并发处理（semaphore=5），每个 trace 抢 claim 锁后：
   - log_store 不存在 / 已有 answer    → 只 unregister_trace
   - reason == "meta_missing"          → 写中断话术 + unregister + warn
   - reason == "score_timeout"         → 写中断话术 + unregister + error log (不重试，防双跑)
   - reason == "pod_dead" + source ∈ _RETRYABLE_SOURCES → _retry_*（finally unregister）
   - reason == "pod_dead" + 其他 source → 写中断话术 + unregister
3. 末尾调 reconcile_agent_zsets() 兜底
```

**死 Pod 误限流窗口** = 30s（心跳 TTL）+ recovery 调度周期。快路径靠 recovery 处理 pod_dead 时同步 ZREM agent_running；慢路径靠 reconcile 兜底。

## 观测接口

`GET /atticus/ops/agent-concurrency`（`CurrentUser` 鉴权，挂 `api/ops/` 路由组）：

```json
{
  "status": {"code": 0, "message": "success"},
  "body": {
    "agents": [
      {
        "agentName": "default", "running": 3, "limit": 20,
        "traces": [
          {"traceId": "...", "source": "alert_analysis", "podId": "pod-1", "startedAt": 1733376000000}
        ]
      }
    ]
  }
}
```

InfluxDB 指标 `atticus_agent_concurrency` 字段 `running` 来自 ZCARD；告警基于 `usage_ratio = running / limit`。

## 已知风险与假设

- **死 Pod 误限流窗口**：30s + recovery 周期内，limit 小的 agent 可能短暂误拒新请求；本期不做"被拒时即时核对"自愈
- **score_timeout 不重试**：Pod 还活但续期挂了，重试会双跑污染 langfuse/request_log；选择 fail-fast 写中断话术
- **30min TTL 假设**：99%+ 分析在 30min 内完成；超长批处理任务需单独评估
- **fail-open**：Redis 不可用时不限流（与 `check_agent_disabled` 一致），运维靠 Redis 告警
- **recovery `enforce_limit=False` 是死锁防护**：代码中必须明确注释，禁止误改为 True
- **inspection 被拒会跳轮**：limit 应至少 = 峰值用户请求 + 同 agent 巡检并发数
