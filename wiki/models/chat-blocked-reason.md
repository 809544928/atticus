---
type: term
summary: open-send-mcp 入口的 blockedReason 枚举契约：answer 永远非空，answered/blockedReason 区分正常与风控/超时兜底
sources:
- src/atticus/models/chat_schemas.py#BlockedReason
- src/atticus/models/chat_schemas.py#OpenChatMcpBody
- src/atticus/models/chat_schemas.py#OpenChatMcpRequest
links:
- models/quality-risk-enums.md
hash: c504107edeee3bffae3d76da046f2a90109a7ccecfc95752677566bde8368e4d
---
`OpenChatMcpResponse.body.blockedReason` 的字符串枚举集合，是 MCP-friendly chat 入口（`POST /atticus/chat/open-send-mcp`）与业务方之间的契约：它告诉调用方"为什么这次没有正常出答案"。

## 取值含义

`None` 表示正常出答案。其余取值（定义在 `chat_schemas.py#BlockedReason`）：

- `param_error`：入参非法。
- `conversation_in_progress` / `processing`：会话已有未完成的请求在跑。
- `user_frozen`：用户被风控冻结，对应 [[models/quality-risk-enums.md]] 的 `RiskActionType.freeze_user`。
- `agent_disabled`：Agent 被风控停用，对应 `RiskActionType.disable_agent`。
- `agent_not_found`：找不到指定 agent。
- `internal_error`：内部异常兜底。

## 响应不变量

`OpenChatMcpBody.answer` 在任何分支下都**非空**：正常时是 LLM 答案，blocked / 超时时是给最终用户看的人话原因文案。`answered=True` 表示同步调用已拿到最终答案，`False` 表示走了兜底（超时或风控）。因此调用方可以直接展示 `answer`，用 `blockedReason` 决定是否额外提示，而不需要自己拼错误文案。

`open-send-mcp` 是最小字段集入口：业务方不能改路由、不能挑模型（无 `model` 字段），`agentName` 只用于拉个性化配置，不影响 endpoint 类型。
