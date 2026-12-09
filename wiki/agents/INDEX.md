---
summary: 多 Agent 编排核心：三层构图、按 agent_type 路由、子 Agent 单向派发、提示词与工具同源装配、按 source 旁路到 SOP/巡检/Agent 助填三种 harness 图。
hash: 8a18fbd5a893d63ddd35f525b199bf3dde68e548d27c94cddc1206340f0bfa39
---
# INDEX: agents

## Module Summary

多 Agent 编排核心：BaseAgent / CoordinatorBaseAgent / DeepAgents 三层构图、按 agent_type 的请求路由、子 Agent 单向派发、提示词与工具的同源装配、以及按 source 旁路到 SOP/巡检/Agent 助填三种无子 Agent 的 harness 图。改这里要先理解"协调器持有大部分专用工具，子 Agent 实际只挂 explore"这条与命名直觉相反的事实。

## Documents

| Doc ID | Summary | When To Read |
| --- | --- | --- |
| `agents/orchestration.md` | 三层构图、task 子 Agent 派发、流式 token 双层过滤与答案兜底、大结果磁盘 offload。 | 改 Agent 主循环、流式输出契约、子 Agent 派发协议或 trace 缝合。 |
| `agents/routing.md` | static_router 按 agent_type 分派与降级，chat_router 恒返回 ChatAgent 隔离主菜单入口。 | 新增 agent_type、调整路由降级链、改 chat 入口隔离。 |
| `agents/subagents.md` | 子 Agent 名册、触发边界、当前 endpoint 实际只挂 explore 的现状与约定。 | 新增/挂载子 Agent、调整 use_cases、解释为什么某专用能力不走子 Agent。 |
| `agents/prompt-assembly.md` | 统一 Jinja 模板按 mode 分支、assemble_tools 同源装配、ToolSourceMeta 去重 SSOT、skill 渐进加载。 | 改提示词模板、新增工具来源、调整 builtin/external skill 加载触发条件。 |
| `agents/harness-graphs.md` | 按 source 旁路到 SOP/巡检/Agent 助填三种 harness 图，含 AGENT_PATCH 协议与 MCP 两层去重。 | 新增 harness 图、改 AGENT_PATCH 行为、解释为什么走旁路而非通用 Agent。 |
