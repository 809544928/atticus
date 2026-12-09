/** ai-hub MCP 列表 / Plaza Skill 列表的共享类型定义。 */

export interface McpServerListItem {
  serverInfo: {
    mcpServerId: string;
    title: string;
    name: string;
    description?: string;
    type?: string;
  };
  authInfo: {
    status?: string;
    serverConfig?: string | null;
  };
}

export interface SkillListItem {
  itemId: string;
  name: string;
  description?: string;
  resourceType?: string;
  permissionStatus?: string;
  authors?: string[];
  repositoryName?: string;
  /** ai-hub 详情接口才会带 ─ 仅用作显示「README 预览」时使用，前端不依赖。 */
  readmeContent?: string;
}

/** 外部 skill 引用（与后端 ExternalSkillRef 对应；存到 agent_config.external_skills）。 */
export interface ExternalSkillRef {
  item_id: string;
  commit_sha: string;
  name: string;
  description: string;
  /** add 时的 mcp_servers snapshot；保留供历史回看，不再参与校验决策。 */
  mcp_servers_snapshot: string[];
  /** 该 skill 声明依赖的 MCP 工具列表，前端用来渲染关联度徽章。 */
  mcp_tools?: string[];
  /** add / refresh 成功时由后端返回的体积；前端仅用于回显。 */
  body_size?: number;
  /** 异步 LLM 校验状态：verifying / verified / rejected。缺省视为 verified。 */
  verification_status?: 'verifying' | 'verified' | 'rejected';
  /** rejected 时的失败说明（中文短句，供徽章 hover / 详情 Modal 展示）。 */
  verification_reason?: string;
  /** LLM 报出的内容问题列表（运营复盘用，前端不必逐条展示）。 */
  verification_issues?: Array<{ type: string; evidence?: string; line?: number }>;
  /** LLM 判定的 tool→server 映射（成功匹配的依赖关系）。 */
  mcp_resolved?: Array<{ tool: string; server: string }>;
  /** LLM 判定未找到提供方的 server 名列表。 */
  mcp_missing?: string[];
  /** 最近一次校验完成时间（ISO 字符串，仅展示）。 */
  verified_at?: string;
}
