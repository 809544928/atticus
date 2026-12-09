**Workspace**: `atticus-chat-integration`
**Scope**: 只覆盖 **atticus 仓库**内的改动。rag 仓库的 Java / SQL / 前端方案已从本 sketch 移除（属于另一个 repo，本仓库无法核对），只保留 atticus 这一侧的联动接口。

---

## 目标

给 rag 项目（企业微信智能机器人回调）等内部业务系统一个**直接调用 atticus chat LLM** 的入口：

- 入口：`POST /atticus/chat/service-send`（异步）+ 现有 `GET /atticus/chat/session/pendingTrace`（轮询事件流），**不新增 SSE**。
- 服务对服务、当前**无 endpoint 鉴权**——网关/内网边界做粗粒度访问控制，body 只承载业务字段。
- 与 `/open-send` **共享** fire-and-forget 骨架（锁 / lifecycle / log / task_pool / core），只有 endpoint 特有的前置校验各写各的。
- Prompt 侧：`service_chat` 入口跳过 `chat_agent.jinja2` 的 `【范围判定】` 段，`【拒答风格】` 及其它公共规范全部保留。

同时提供 **atticus UI 一站式绑定企微机器人** 的后端 proxy（Phase 2.5），供前端调用 rag `/api/bot-agent/*`；rag 表结构 / 分发逻辑不在本仓库讨论。

## 现状 & 关键决策

已在本仓库落地的关键决策（读代码可核对）：

1. **无 endpoint 鉴权**：`X-Atticus-Chat-Token` / `chat_service_tokens` / `model_allow` **已全部下线**（`src/atticus/infra/chat_service_auth.py` 及 `tests/infra/test_chat_service_auth.py` 删除，`config_definitions.py` 里的 `CHAT_SERVICE_CONFIGS` 移除）。想收紧访问面走网关/反代。
2. **`externalUserId` 原样透传**：作为下游 `user_id` 直接交给 ChatAgent / `check_user_frozen` / `send_lock_key` / `RequestLogStore`，**不做任何前缀拼接**。运营在管理后台冻结用户时输入的就是业务方原始 id（如企微 userid）。
3. **`imageUrls` / `source` / `ticketId` 不接受**：service-send 场景下让业务方随意传 URL 会引入 SSRF 面；`source` 由 endpoint 内部固定为 `"service_chat"`。
4. **可选 `model` 字段**：直接透传给 `_resolve_chat_model` / 下游 `create_llm_with_model`，无白名单校验；空白视为未传，走 `chat_model_routing["service_chat"]`。
5. **agent 存在性预检**：显式传 `agentName` 时查 `AgentConfigStore`，找不到返 `PARAM_ERROR`；不传时落 `AGENT_NAME_DEFAULT`，让 `chat_router` fallback 兜底。
6. **共享公共骨架**：`_submit_open_chat_send` / `_process_chat_in_background` / `_run_open_chat_core` 位于 `open_chat.py`，`service_chat.py` 只做前置校验后 delegate。**测试 patch dependency 时必须 patch 到 `open_chat` 模块**（骨架层调用点在那里）。
7. **prompt skip_sections**：不再走 `{% if bypass_scope_policy %}` 分支模板；`renderer.py` 新增 `_strip_heading_section` 按 `【<heading>】` 从渲染结果里裁段。`ChatAgent._build_prompt_variables` 根据 `context.source == "service_chat"` 注入 `skip_sections=["范围判定"]`，其它入口不注入该 key。
8. **content_delta 事件仍不 push**：只推 `tool_start / tool_end / subagent_start / subagent_end` 到 `ChatStreamStore`；`content_delta` 只用来累积 `final_content`。业务方看到的是"工具进度事件 + 最终一次性完整 answer"，如联调后要"逐字增长"，改一行即可（core 里 `push_event`）。
9. **per-token 限流不做**：靠现有 `llm_max_concurrent_per_pod` + `agent_max_concurrent` 两层兜底。
10. **rag 侧联动**：本仓库只做**后端 proxy**（`rag_client.py` + `rag_binding_routes.py`），rag 表 / 分发 / 前端 UI 不属于本仓库。

## atticus 现有 Guard 对新链路的覆盖

| # | 机制 | 位置 | 新链路覆盖情况 |
|---|---|---|---|
| 1 | Per-Pod LLM 并发限流 `llm_max_concurrent_per_pod=20` | `LLMTaskPool` | 完全生效（复用 `get_task_pool().submit()`） |
| 2 | Per-Agent 并发限流 `agent_max_concurrent[default]=30` | `trace_lifecycle.register_trace` | 完全生效（`source="service_chat"`） |
| 3 | 发送锁（同一 user+session 不并发） | `conversation_lock` | 完全生效（key 走 `externalUserId + sessionId`） |
| 4 | LangGraph `recursion_limit=100` | `base_agent` | 完全生效（agent 内部机制） |
| 5 | Agent 禁用风控 `disable_agent` bucket | `check_agent_disabled(agent_name)` | 完全生效 |
| 6 | Chat model routing（按 source 选模型） | `chat_model_routing` config | 需运营配置 `"service_chat": "..."` 来降本，可选 |
| 7 | User 级冻结 `freeze_user` bucket | `check_user_frozen(user_id)` | 完全生效；主键 = `externalUserId` 原样 |
| 8 | Image SSRF/MIME/size 校验 | `_validate_mcp_images` | 不涉及（`service-send` 拒收 `imageUrls`） |
| 9 | Token / 成本硬卡控 | atticus 本无 | 沿用现状；观测走 langfuse |

## 代码结构

```
POST /atticus/chat/service-send  (service_chat.py)
  ├─ 前置校验：externalUserId / question 空值；explicit agentName 存在性预检
  ├─ resolve model：req.model 优先 → 否则 _resolve_chat_model("service_chat")
  └─ 委托 open_chat._submit_open_chat_send(source="service_chat", image_urls=None, ...)

POST /atticus/chat/open-send     (open_chat.py::open_send_message)
  ├─ 前置校验：cookie 鉴权、question 或 imageUrls 至少一项
  ├─ resolve model / image_urls
  └─ 委托 open_chat._submit_open_chat_send(source="open_chat", ...)

open_chat._submit_open_chat_send                ← ★ 公共提交骨架
  ├─ 生成 trace_id / session_id
  ├─ try_acquire_send_lock  → CONVERSATION_IN_PROGRESS
  ├─ lifecycle_register     → RATE_LIMITED（并释放锁）
  ├─ RequestLogStore.log_request（metadata 里补 model）
  └─ task_pool.submit(_process_chat_in_background(source=...))
       ↓
open_chat._process_chat_in_background            ← fire-and-forget wrapper
  ├─ _run_open_chat_core(source=...)             ← 核心：风控 / stream / mongo+redis 落库
  └─ finally: release_send_lock / lifecycle_unregister
```

## Prompt 侧改造

- `chat_agent.jinja2`：**完全去掉** `{% if bypass_scope_policy %} ... {% else %} ... {% endif %}` 的分流；模板恢复为不带条件分支的完整版（`【范围判定】` + `【拒答风格】` + `【范围内工具使用】` + `【输出风格】` + 示例）。
- `renderer.py::build_system_prompt`：接受 `extra_vars["skip_sections"]: list[str]`。每个 heading 名（如 `"范围判定"`）会用正则 `^【<heading>[^】]*】.*?(?=^【[^】]+】)`（`re.DOTALL | re.MULTILINE`）**从渲染结果**裁掉从该 heading 到下一个 `【…】` 之前的整段。未知 heading 静默 no-op。
- `chat_agent.py::_build_prompt_variables`：`context.source == "service_chat"` 时注入 `skip_sections=["范围判定"]`；其它入口**不注入** `skip_sections` key（缺失即等价于"不裁"）。
- 效果：service-send 只跳过"三类范围外拒答"这一段，`【拒答风格】`/示例仍存在——agent 遇到确实无法处理的诉求仍能给出软引导；rag 企微机器人 `/sop` 等合法诉求不再被"这类问题不在我的范围"错杀。

## 改动点（相对 master 现在的 diff）

改动全部在本仓库，可与 `git diff` 对照：

- **`src/atticus/api/chat/service_chat.py`** — endpoint 大幅简化：删除 `verify_chat_service_token` 依赖、`ChatServiceIdentity` 使用、`model_allow` 白名单校验；`user_id` 逻辑改为 `externalUserId` 原样透传；主流程完全委托 `open_chat._submit_open_chat_send`。
- **`src/atticus/api/chat/open_chat.py`** — 抽出 `_submit_open_chat_send` 公共骨架；`_process_open_chat_in_background` 改名为 `_process_chat_in_background` 且 `source` 参数化；`open_send_message` 里手写的锁/lifecycle/log/submit 流水全部替换为 `_submit_open_chat_send` 调用。
- **`src/atticus/infra/chat_service_auth.py`** — **删除**。
- **`tests/infra/test_chat_service_auth.py`** — **删除**。
- **`src/atticus/infra/config_definitions.py`** — 删除 `CHAT_SERVICE_CONFIGS`（`chat_service_tokens` ConfigDefinition）。`RAG_INTEGRATION_CONFIGS.rag_endpoint` 已存在，保留。
- **`src/atticus/agents/prompt_template/renderer.py`** — 新增 `_strip_heading_section` 和 `build_system_prompt` 对 `skip_sections` 的后处理逻辑。
- **`src/atticus/agents/prompt_template/templates/chat_agent.jinja2`** — 删除 `{% if bypass_scope_policy %} else {% endif %}` 分支及 else 分支里的 `【服务鉴权入口说明】` / `【系统指令执行规范】` / 重复的 `【输出风格】` / `【范围内工具使用】` 段落。
- **`src/atticus/agents/endpoints/chat_agent.py`** — `_build_prompt_variables` 从写 `bypass_scope_policy: bool` 改为 `context.source == "service_chat"` 时写 `skip_sections=["范围判定"]`；其它 source 不写该 key。
- **`tests/agents/endpoints/test_chat_agent_scope_policy.py`** — 断言从 `bypass_scope_policy` 布尔翻转为 `skip_sections` 列表；新增用例覆盖"未知 heading 静默忽略"、"空 `skip_sections` 等价于不裁"。
- **`tests/api/chat/test_service_chat.py`** — 全面刷新：删除所有 token 鉴权 / `model_allow` 白名单相关用例；所有骨架层 mock **改 patch 到 `open_chat`** 模块；补充 `test_lock_key_uses_external_user_id_verbatim` / `test_external_user_id_propagated_to_core` 验证 `user_id` 原样透传。

## rag 侧联动（本仓库承接的部分）

只覆盖 atticus 后端能查到的部分——rag 表 / 分发 / 前端 UI 不在本 sketch 范围。

- **`src/atticus/infra/rag_client.py`**（已提交）：
  - `RagClient.bind_wechat_bot(...)` — `POST rag/api/bot-agent/bind`
  - `RagClient.unbind_wechat_bot(...)` — `POST rag/api/bot-agent/unbind`
  - `RagClient.list_wechat_bots_by_agent(...)` — `GET rag/api/bot-agent/list?agentIdentifier=...`
  - `RagClientError` 统一封装 HTTP / JSON / 业务错误。
- **`src/atticus/api/agent/rag_binding_routes.py`**（已提交）：
  - `POST /atticus/agent/config/{name}/rag-bind` — 前端 UI 发起绑定；补 `applicant=current_user.mail`，`category` 固化为常量 `"atticus"`（`_ATTICUS_CATEGORY`），`agentIdentifier=name`；转 `RagClient.bind_wechat_bot`。
  - `POST /atticus/agent/config/{name}/rag-unbind` — 解绑（可选整条删除）。
  - `GET  /atticus/agent/config/{name}/rag-bindings` — 展示当前 agent 已绑定的机器人列表。
  - `RagClientError` → biz code 映射（`_rag_error_to_biz`），对 rag 侧的 400/404/timeout 都给业务侧一个具体 detail。
- **`src/atticus/infra/config_definitions.py::RAG_INTEGRATION_CONFIGS`**（已提交）：`rag_endpoint`（rag 服务对内 base URL，无鉴权 token）。
- **`src/atticus/main.py`**（已提交）：`app.include_router(rag_binding_router)` + `app.include_router(service_chat_router)`。

**tolerable inconsistency**：atticus 删/禁用 agent 时不强制同步 rag。运维流程建议在停用清单里加一条"如已绑定企微机器人，先在页面解绑"；漏了的话 rag 调 `/service-send` 会撞上 agent 存在性预检 → `PARAM_ERROR`，rag 侧对应 `AskService` fallback OpenSearch 或返"服务暂时下线"。可选阶段 3.5 加 rag 定时巡检 job（不在本仓库）。

## 联调 & 验证

- 单测：
  - `pytest tests/api/chat/test_service_chat.py -v` — endpoint 前置校验 + 骨架委托
  - `pytest tests/agents/endpoints/test_chat_agent_scope_policy.py -v` — prompt skip_sections
  - `pytest tests/api/chat/test_open_chat.py -v` — 保证 `/open-send` 重构后行为不变
- 本地起服务（`make server-local`）联调：
  ```bash
  curl -X POST http://localhost:8000/atticus/chat/service-send \
    -H "Content-Type: application/json" \
    -d '{"externalUserId":"wechat_user_001","question":"你好，介绍一下自己"}'
  # → body.traceId / body.sessionId 非空

  curl "http://localhost:8000/atticus/chat/session/pendingTrace?traceId=<t>"
  # → 早期 events 里有 tool_start / subagent_start, answered=false
  # → 一段时间后 answered=true, answer=完整答案
  ```
- 隔离验证：同 sessionId 不同 externalUserId 两条并发请求都能成功；同 externalUserId + sessionId 并发 → 第二条 `CONVERSATION_IN_PROGRESS`。
- 冻结验证：`freeze_user[wechat_user_001]=<msg>` → 后台任务立即落 msg，`pendingTrace` `answered=true` 拿到该文案。

## 风险与假设

- **风险 1（无 endpoint 鉴权）**：任何能触达 atticus 后端的调用方都能打 `/service-send`。当前依赖网关/反代做粗粒度访问控制；若未来需要 token 化，恢复删掉的 `chat_service_auth.py` + `chat_service_tokens` config 即可，`service_chat.py` 加一个 `Depends(verify_chat_service_token)` 就够。
- **风险 2（流式粒度）**：不 push `content_delta`，业务方看到的是工具进度事件 + 最终 answer；如联调后需要正文逐字，改 core 一行。
- **风险 3（Redis 双处 fail-open）**：send_lock / lifecycle_register 在 Redis 故障时会降级放行，理论上并发保护失效——沿用现有语义，可接受。
- **风险 4（无成本硬卡控）**：atticus 本无 token/cost 上限；若被高频调用会拉高 LLM 消耗。观测走 langfuse；应急靠 `chat_model_routing` 切便宜模型或 admin UI 冻结相关 rag 用户。
- **风险 5（rag ↔ atticus 最终一致）**：agent 存在性预检 + `AtticusAskService` fallback 已构成 fail-safe 链路。rag 侧巡检 job（在 rag 仓库）是加分项，不阻塞本仓库。
