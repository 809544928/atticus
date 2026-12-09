---
type: flow
summary: POST /atticus/chat/send 业务流程：source 路由与 ticket 归属、管理员模式鉴权、讨论会话 checkpoint 继承、chat_model_routing 模型路由、图片预取为 base64
sources:
- src/atticus/api/chat/chat.py#send_message()
- src/atticus/api/chat/chat.py#_resolve_chat_model()
- src/atticus/api/chat/chat.py#_resolve_image_urls()
- src/atticus/api/chat/chat.py#upload_image()
links:
- api/agent-async-run-flow.md
hash: dbea9a3d54318ac7f015c5b53e8bde97e91c2c514fe463fca36bc35d5689a455
---
## Actors & 触发

- **Actor**：登录用户（console 主对话）、各业务页面（告警/巡检/质量风险讨论、SOP / 巡检 / Agent harness 试运行）。
- **触发**：`POST /atticus/chat/send`，鉴权依赖 `get_current_user`。请求体的 `source` 字段决定整条流程的分支。

底层的"提交即返回 + 轮询"机制见 [[api/agent-async-run-flow]]；本卡聚焦 `/send` 入口侧的业务分支与约束。

## Source 路由

`source`（小写后）映射到 `log_source`，并决定 ticket 归属与上下文注入：

| 入参 source | log_source | ticket_id | 额外行为 |
| --- | --- | --- | --- |
| `alert_discuss` (+ticketId) | `alert_discuss` | 来自请求 | 无 session 时继承告警报告会话 |
| `inspection_discuss` (+ticketId) | `inspection_discuss` | 来自请求 | 无 session 时继承巡检报告会话 |
| `quality_risk_discuss` (+ticketId) | `quality_risk_discuss` | 来自请求 | 无 session 时继承质量风险报告会话 |
| `inspection_harness` | `inspection_harness` | 无 | 注入 `from_scene` / `inspection_instruction` |
| `sop_harness` | `sop_harness` | 无 | 注入 `sop_link` / `from_scene`；`harnessMode=inspection` 时改判为 `inspection_harness` |
| `agent_harness` | `agent_harness` | 无 | 注入 harness 模式/快照/目标字段，并透传用户 Cookie 到 context |
| 其它（默认） | `chat_send` | 无 | 走管理员模式鉴权 |

`agent_harness` 的 `upstream_cookie` 取 `X-Prod-Admin-Cookie` 或 `cookie` 头，仅存活于 request context，不进 DB / 日志，供 harness 工具调用需要用户身份的上游服务（如 ai-hub）。

## 权限与校验分支

- **参数**：`question` 与 `imageUrls` 至少一项非空，否则 `PARAM_ERROR`。
- **管理员模式**：仅 `chat_send`（console 主对话）要求 `employee_number` 在 `admin_mode_users` 白名单内，否则 `PERMISSION_DENIED`。其它 source 由各业务页面自己管控，不受此限制。
- **风控**：用户冻结 / Agent 禁用的检查在背景任务内执行（见 [[api/agent-async-run-flow]]），命中时把提示写成 answer 并结束流，不抛错给入口。

## 讨论会话继承

当 `*_discuss` 且未显式传 `sessionId` 时（`needs_session_inherit`）：按 source 取对应 `report_type`（`inspection` / `quality_risk` / `alert_report`）从 `ReportStore.get_latest_report(ticket_id)` 取最新报告 → 生成新 `session_id` → 若报告带 `session_id` 则 `copy_checkpoint_to_thread(inherit_from, new_session)` 把原会话 checkpoint 拷到新线程，使讨论延续报告生成时的上下文。报告 id 作为 `initial_report_id` 进 metadata。

## 模型路由

`req.model` 优先；为空时 `_resolve_chat_model(log_source)` 从 `chat_model_routing`（JSON 映射）按 source 取，再退到 `default` 键。解析出的 model 名进 `log_metadata`，并传给背景任务。

## 图片处理

`upload-image` 端点把图片传 OSS 返回 presigned URL（jpg/png/gif/webp，≤10MB）。背景任务执行前 `_resolve_image_urls` 把 OSS URL 预取为 base64 data URI——部分 provider（如 Bedrock Converse）要求内联图片而非 URL 引用；下载失败则回退原 URL。
