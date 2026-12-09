---
type: tech-doc
summary: 多 Agent 编排骨架：BaseAgent/CoordinatorBaseAgent/DeepAgents 三层构图、task 子 Agent 单向派发、流式 token 双层过滤与答案兜底链、大结果磁盘 offload
sources:
- src/atticus/agents/core/base_agent.py#BaseAgent
- src/atticus/agents/core/base_agent.py#_stream_event_to_yields()
- src/atticus/agents/core/coordinator_base.py#_get_graph()
- src/atticus/agents/orchestration.py#OrchestratorProtocol
- src/atticus/agents/adapters/deepagents.py#DeepAgentsOrchestrator
- src/atticus/agents/core/base.py#SubagentDef
- src/atticus/agents/core/backend.py#create_agent_backend()
links:
- agents/harness-graphs.md
- agents/prompt-assembly.md
- agents/subagents.md
- tools/execution-pipeline.md
hash: 973d59a39e6cf30a511ecccfbf56191f545deadf027b2e6919afdc701d50f094
---
多 Agent 编排建立在三层抽象上：`BaseAgent`（统一 run/stream 与事件循环）、`CoordinatorBaseAgent`（装配工具+子 Agent+提示词，构图）、以及 DeepAgents/LangGraph 运行时。一次请求的生命周期、子 Agent 派发机制、token 流的隔离都收敛在这里。

## Scope

覆盖 coordinator 类 endpoint（`coordinator-agent` / `custom-debug-agent` / `chat-agent` / `langfuse-analyst-agent`）从 `run`/`stream` 入口到 LangGraph 图执行的整体骨架。不覆盖各 endpoint 的提示词差异（见 [[agents/prompt-assembly.md]]）、子 Agent 角色边界（见 [[agents/subagents.md]]）、harness 旁路图（见 [[agents/harness-graphs.md]]）。

## 三层构图链路

`BaseAgent.run()` / `stream()` 是所有 agent 的统一入口（`core/base_agent.py`）。它本身不构图，而是调用抽象钩子 `_get_graph()` 拿到一个已编译的 LangGraph 图，再包一层 `request_context` + Langfuse config 后 `ainvoke` / `astream_events(version="v2")`。

`CoordinatorBaseAgent._get_graph()`（`core/coordinator_base.py`）是 coordinator 的标准实现，分四步：

1. `_build_subagents()` + `_build_coordinator_tools()` —— 由具体 endpoint 实现，返回 `SubagentDef` 列表与协调器自身的 LangChain 工具列表。
2. `tools_to_specs()` + `_build_subagent_specs()` —— 把工具/子 Agent 投影成提示词用的 `ToolSpec` / `SubAgentSpec`。
3. `_build_prompt_config()` + `build_system_prompt()` —— 渲染统一 Jinja2 模板得到 system prompt。
4. `create_deep_agent(model, tools, system_prompt, subagents, checkpointer, backend)` —— DeepAgents 把这些组装成一个 LangGraph 图。子 Agent 通过 `SubagentDef.to_deepagents_dict()` 转成 DeepAgents 期望的 dict。

`OrchestratorProtocol`（`orchestration.py`）+ `DeepAgentsOrchestrator`（`adapters/deepagents.py`）是一层「编排器后端可替换」的抽象（预留 Claude SDK 等实现），但当前生产路径上 coordinator 直接在 `_get_graph` 里调 `create_deep_agent`，并不经过 `DeepAgentsOrchestrator` 实例 —— 后者主要作为独立编排入口与未来迁移锚点存在。

## 子 Agent 派发：task 工具与单向上下文

协调器不直接调用子 Agent 的代码。DeepAgents 把每个 `SubagentDef` 暴露成协调器可调用的 `task` 工具（模板 §`Available Subagents` 指导 LLM「用 `task` 工具委派」）。派发是**单向**的：协调器把一段任务描述作为 `task` 入参传给子 Agent，子 Agent 在自己的子图里跑完后，只把**最终文本结论**作为工具结果回传给协调器。子 Agent 的中间推理 token 和工具调用不进入协调器的对话历史 —— 这是 token 流双层过滤（见下）能成立的前提。

子 Agent 与协调器**共享同一组业务工具实例**：endpoint 在 `_build_subagents` 与 `_build_coordinator_tools` 里都从 `BIZ_BASED_TOOL_SOURCES` 装配工具，并经 `_assemble_biz_tools` 缓存（缓存键挂在 `context["_assembled_tools_cache"]`，仅本次构图周期有效）。这层缓存是必要约束而非优化：某些 streamable-http MCP server 不支持短时间内二次 session，若两个钩子各自调一次 `assemble_tools` 会并发握手 MCP 两次，第二次以 TaskGroup 异常失败，导致协调器拿不到 MCP 工具。

## 流式 token 的双层过滤

`stream()` 走 `astream_events`，每个事件经 `_stream_event_to_yields()` 映射成零或多个对外 yield。核心约束：**子 Agent 的 LLM token 绝不能漏进协调器的 `content_delta` 流**。实现用两层过滤（`core/base_agent.py#_stream_event_to_yields()`）：

- **工具深度计数** `_active_tool_count`：每对 `on_tool_start`/`on_tool_end` 增减。子 Agent 运行在协调器的 `task` 工具内部，因此其 LLM 调用必然在 `count > 0` 时发生。
- **run-id 白名单** `_coordinator_llm_runs`：仅当 `on_chat_model_start` 在 `count == 0` 时触发，才把该 `run_id` 记入白名单；后续 `on_chat_model_stream` 只有 `run_id` 命中白名单才转成 `content_delta`，给出与事件顺序无关的逐调用精确保证。未命中的 token 计入 `_suppressed_tokens` 丢弃。

修改这段时不能破坏的不变量：`task` 工具自身的 start/end 也参与计数，所以协调器在派发期间产生的任何 LLM 调用都会被正确归到 count>0 而被抑制。

## 最终答案的兜底链

`stream` 结束时若一条 `message` 事件都没产生（典型场景：所有协调器 LLM turn 都在 count>0 下被抑制，例如最后一步是工具调用收尾），按优先级兜底：(1) `_extract_fallback_from_state` 读 `_last_coordinator_content`（由 `on_chat_model_end` 在 provider 回填 `output.content` 时写入）或累积的 `content_delta`；(2) `_extract_fallback_from_graph` 读图的持久化 checkpoint 取 `messages[-1]`，等价于 `ainvoke` 的返回。流式模式下多数 provider 把 `on_chat_model_end.output.content` 留空，所以累积 delta 常是唯一真相来源。

## 大结果 offload 到磁盘

`create_agent_backend`（`core/backend.py`）给图挂一个 `CompositeBackend`：写到 `/large_tool_results/` 的内容路由到本地文件系统（按 `thread_id`==session 隔离的子目录），其余路径仍走 `StateBackend`。意义在于大工具结果不进入 LangGraph state，因此不会膨胀 MongoDB checkpoint。模板里据此指导 LLM「大结果已自动存盘，用 `read_file()` 按需加载」。

## Langfuse trace id 复用

`_build_config` 在调用方未预绑 Langfuse trace id 时，会校验业务 `trace_id` 是否为 32 位小写 hex（OTel TraceId 格式，`_is_valid_langfuse_trace_id`），是则直接复用为 Langfuse trace id，使 MongoDB / InfluxDB / Langfuse UI 共用同一 key 无需映射表；非 hex 的历史 id 则留空让 CallbackHandler 自生成。`recursion_limit` 固定为 100。
