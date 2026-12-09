import { assign, customGet, customPost } from '@yqg/resource';

/**
 * 企业微信机器人绑定接口（`src/atticus/api/agent/rag_binding_routes.py`）。
 *
 * 走 chidori SSO；后端做以下处理：
 * - 前端凭 cookie 调 `POST /rag-bind`，后端补 `applicant=current_user.mail` 后转发 rag `/api/bot-agent/bind`
 * - `POST /rag-unbind` 同理，`delete_bot=true` 时连凭证一起删（避免残留死凭证）
 * - `GET /rag-bindings` 供编辑页回显；rag 侧 list 抖动时后端会返 `BIZ_RAG_UNAVAILABLE`，
 *   前端 `use-wechat-bot-binding.tsx` 会据此降级为空数组、不弹 warning
 *
 * 响应契约（对齐 atticus 全局 `{status, body}` 包装）：
 * - HTTP 始终 200；成功 `status.code == 0`，失败 `status.code != 0` 且 `detail` 可读
 * - 成功 body:
 *   - bind:   `{ bot_code, callback_url, record }`
 *   - unbind: `{ ok: true }`
 *   - list:   `{ bindings: [ { botCode, agentIdentifier, provider, ... } ] }`
 * - 常见业务码（保持与后端 `rag_binding_routes.py` 同步）：
 *   - 10001 PARAM_ERROR（agent_name/bot_code 非法 / agent 不存在等）
 *   - 10030 AGENT_BOT_ALREADY_BOUND（1:1 冲突）
 *   - 10031 RAG_UNAVAILABLE（rag 5xx / 未配置 rag_endpoint）
 */
export default assign({
  urlPrefix: '/atticus/agent/config',

  listBindings: customGet(':agentName/rag-bindings'),
  bind: customPost(':agentName/rag-bind'),
  unbind: customPost(':agentName/rag-unbind'),
});
