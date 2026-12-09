---
summary: Atticus 多 Agent 排障系统 wiki 入口：代码层按 agents/api/services/executor + 横切支撑组织；按改的对象类型从对应模块入手。
hash: dbbd21c7efae97505e06bcbbbffd0e230195918cdc997af8dbb1792ba0534435
---
# INDEX: .

## Module Summary

Atticus 多 Agent 排障系统的 wiki 入口。代码层按 `agents`（编排核心）→ `api`（请求入口）→ `services`（业务规则）→ `executor`（后台 job）→ `tools` / `models` / `business` / `infra`（横切支撑）组织。改业务规则先去 `services`；改 Agent 行为/路由先去 `agents`；改后台 job 先去 `executor`；改外部系统集成先看 `tools/client-pattern`。

## Modules

| Module ID | Summary | When To Read |
| --- | --- | --- |
| `agents` | 多 Agent 编排核心：构图、路由、子 Agent 派发、提示词装配、harness 旁路图。 | 改 Agent 主循环、子 Agent、提示词或 harness 图。 |
| `api` | FastAPI 关键业务流程入口：Agent 异步契约、chat/send 分支、告警 RCA 流程。 | 修改 Agent/chat/告警入口的跨层行为。 |
| `services` | 业务逻辑层：外部 skill、巡检、告警预验真、质量风险与 Langfuse 指标。 | 改业务规则、扫描/校验流程、口径或阈值。 |
| `executor` | 事件驱动后台 job：YJob worker→主 loop 桥接、五类 job、单飞/幂等机制。 | 新增/修改后台 job、调整并发与幂等。 |
| `tools` | 工具集成通用模式与高风险工具：client-pattern、code_exec 沙箱、execution-pipeline。 | 新增外部集成、改 code_exec 或大结果 offload。 |
| `models` | 承载状态机/枚举/跨模块契约的模型；不沉淀普通字段。 | 新增 RiskType、改 blockedReason 契约或巡检任务状态语义。 |
| `business` | agent_config→deepagents subagent 的装配链路。 | 修改 agent_config 字段或装配。 |
| `infra` | 配置三级回退、MCP 异步校验状态机、Langfuse trace 缝合。 | 修改全局配置/MCP 校验/trace 行为。 |
