---
type: tech-doc
summary: 请求路由：static_router 按 agent_type 分派到 Coordinator/CustomDebug/LangfuseAnalyst（含降级），chat_router 恒定返回 ChatAgent 以从代码层隔离主菜单入口
sources:
- src/atticus/agents/routing/static_router.py#get_agent_for_request()
- src/atticus/agents/routing/static_router.py#list_agent_options()
- src/atticus/agents/routing/chat_router.py#get_chat_agent_for_request()
links:
- agents/orchestration.md
- agents/prompt-assembly.md
hash: 8a923610c85cce761ec4c2b09f3509d2fd78f1d003488fb70ecbd39a31183340
---
请求进入 agents 层后，先经路由器把 `agent_name` 解析成一个具体的 `BaseAgent` 单例和生效名。路由由两个独立函数承担，分别服务不同入口，且都从 `agent_config` 表加载业务个性化字段。

## Scope

覆盖 `routing/static_router.py` 与 `routing/chat_router.py` 两条路由如何把请求映射到 endpoint。不覆盖 endpoint 内部构图（见 [[agents/orchestration.md]]）与提示词差异（见 [[agents/prompt-assembly.md]]）。

## 两条路由，两类入口

| 路由函数 | 入口 | 选 endpoint 的依据 | 结果集 |
| --- | --- | --- | --- |
| `get_agent_for_request` (static_router) | `/atticus/agent/...` 运行接口 | `agent_config.agent_type` | Coordinator / CustomDebug / LangfuseAnalyst |
| `get_chat_agent_for_request` (chat_router) | `/atticus/chat/open-send` 主菜单 | 恒定 | 始终 `ChatAgent` |

两者都返回 `(agent_instance, effective_agent_name)`，且 endpoint 都是模块级单例（`get_*_agent()` 工厂）。`agent_name` 的解析顺序一致：传入值 → `agent_config.agent_name` → `AGENT_NAME_DEFAULT`。

## static_router 的 agent_type 分派

`get_agent_for_request`（`routing/static_router.py`）先用 `AgentConfigStore.get_config(lookup)` 查配置，再按 `agent_type`（小写归一，缺省 `custom`）选 endpoint：

- `custom` → `CustomDebugAgent`
- `langfuse-analyst` → `LangfuseAnalystAgent`
- 其余（含 `system`）→ `CoordinatorAgent`

降级路径：查不到配置时，若 `lookup` 命中 `_LANGFUSE_ANALYST_NAMES`（`langfuse-analyst` / `langfuse-analyst-agent`）则返回 LangfuseAnalyst，否则回落到 `CoordinatorAgent` 且生效名重置为 `AGENT_NAME_DEFAULT`。`store.db is None`（DB 不可达）时也走这条降级。

`list_agent_options` 从 `agent_config` 表枚举全部选项供前端下拉，排序保证 `agent_type == "system"` 的内置 agent 始终排在最前。

## chat_router 的意义：从代码层隔离 ChatAgent

`get_chat_agent_for_request`（`routing/chat_router.py`）与 static_router 的关键差异：**不读 `agent_type`、不分派**，恒定返回 `ChatAgent`；但仍按 `agent_name` 查 `agent_config` 拉业务字段（供下游 `load_agent_prompt_config` 注入 feishu 根目录、analysis_guidelines 等）。

这是有意的边界约束：`ChatAgent` 只通过本路由 + `/atticus/chat/open-send` 暴露，从代码层杜绝任何老接口路径触达它。修改路由时若让 `ChatAgent` 出现在 static_router 的分派表里，就破坏了这条隔离。
