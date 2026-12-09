---
type: tech-doc
summary: MCP server 异步去重校验状态机：fail-open、失败两分(verify_failed vs 保持中间态自愈)、Redis 抢锁幂等、arrayFilters 精确回写、启动重投覆盖范围
sources:
- src/atticus/business/parsers.py#VERIFICATION_STATUSES
- src/atticus/infra/mcp_verify_service.py#_run_verify()
- src/atticus/infra/mcp_verify_service.py#scan_pending_and_reschedule()
- src/atticus/infra/agent_config_store.py#update_mcp_verification_fields()
links:
- business/agent-config-assembly.md
- services/external-skill/lifecycle.md
hash: d89f98fdc22062e7c927d0d0543c1c139371b1d2bb7cc73b2b96e7cf65554f4e
---
用户授权的 MCP server 在保存后会经过一次异步 LLM 去重校验，决定它最终是否对 Agent 可用。这是一个 fail-open 状态机，跨 `business/parsers.py`（状态常量）与 `infra/mcp_verify_service.py`（调度与流转）。

## 状态机

状态常量定义在 `parsers.py`，流转在 `mcp_verify_service._run_verify`：

```mermaid
stateDiagram-v2
    [*] --> pending
    pending --> verifying
    verifying --> verified_no_duplicate: LLM 判定不重复 / 无 tool
    verifying --> disabled_by_dedup: LLM 判定 duplicate
    verifying --> verify_failed: MCP 不可达
    verifying --> verifying: 我方 DB/LLM 异常(保持中间态)
    verified_no_duplicate --> [*]
    disabled_by_dedup --> [*]
    verify_failed --> [*]
```

终态：`verified_no_duplicate`、`disabled_by_dedup`、`verify_failed`。中间态：`pending`、`verifying`。

## Fail-open 与失败两分

核心原则：**默认可用**。只有 LLM 明确判定 duplicate 才会 `disabled_by_dedup`；所有中间态（`pending` / `verifying` / `verify_failed`）下 MCP 仍正常可用。`disabled_by_dedup` 是唯一会让 MCP 在运行期被 `load_tools_from_mcp_servers` 跳过的状态（影响 subagent prompt 的 MCP 提示，见 [[business/agent-config-assembly.md]]）。

失败按来源分两类，落库不同：

- `McpUnreachableError`（MCP server 本身不可达 / handshake 失败 / URL 非法 / `list_tools` 超过 15s）→ 标 `verify_failed`，**不自动重试**，仅在用户保存或手动点"重新校验"时再跑。
- 我方 DB / LLM 超时 / 未预期异常 → **保持原中间态不动**，交给 Pod 启动时的 `scan_pending_and_reschedule` 自愈。

## 并发与幂等

调度入口 `schedule_mcp_verify` 先用 Redis 锁（`mcp_verify_lock`，key = config_id + mcp_name）抢锁，抢不到直接跳过，保证多 Pod 下同一 MCP 不重复校验。任务投递到 `llm_task_pool` 的 `PRIORITY_BACKGROUND_CHECK` 最低优先级，不挤占用户流量。回写用 MongoDB `arrayFilters` 精确定位数组内 `name == mcp_name` 的那一条（`update_mcp_verification_fields`），避免整数组覆盖引起的并发写冲突，且**不更新 `updated_at`**（校验是系统动作，不应被当成用户编辑）。

## 启动重投覆盖范围

`scan_pending_and_reschedule` 会拾起 `pending` / `verifying` / `verification_status` 为 `null` 或字段缺失（功能上线前的历史数据）三类条目重投；终态不会被拾起。external_skill 走结构相同但独立的校验路径，状态字段经 `update_external_skill_verification_fields` 按 `(item_id, commit_sha)` 定位回写。
