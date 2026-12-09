import { assign, customGet, customPost } from '@yqg/resource';

/**
 * External skill add/refresh endpoints（设计 §9.3）。
 *
 * 调用方式：
 *   const res = await ExternalSkillResource.add({ item_id, mcp_servers });
 *   const res = await ExternalSkillResource.refresh({ item_id, current_commit_sha, mcp_servers });
 *
 * 后端约定（详见 `src/atticus/api/agent/external_skill_routes.py`）：
 * - 成功：`{ status: { code: 0 }, body: { item_id, commit_sha, name, description, mcp_tools,
 *           mcp_servers_snapshot, oss_uri, body_size, warnings, already_latest } }`
 * - 失败：`{ status: { code: 1, message }, body: { code, message, detail } }`
 *   ─ 前端按 `body.code` 渲染失败原因（脚本拦截 / 体积超限 / plaza 404 等）。
 */
export default assign({
  urlPrefix: '/atticus/agent/config/skill',

  add: customPost('add'),
  refresh: customPost('refresh'),

  /** 拉取指定版本 SKILL.md 全文（供卡片展开详情）。
   *
   *  调用：``ExternalSkillResource.getContent({ params: { item_id, commit_sha } })``
   *  成功：``body: { content, name, description, mcp_tools, body_size, oss_uri, ... }``
   *  失败：``status.code != 0`` + ``body.{code,message}``（version_not_found / oss_miss / ...）。
   */
  getContent: customGet('content'),
});
