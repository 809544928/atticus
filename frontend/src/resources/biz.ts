import { assign, customGet, customPost } from '@yqg/resource';

export default assign({
  urlPrefix: '/atticus/biz',

  listBizNames: customGet('listBizNames'),

  submitFeedback: customPost('feedback'),

  // Data source discovery
  listDatasourceTypes: customGet('datasource/types'),

  listAvailableDatasources: customGet('datasource/available'),

  discoverDatabases: customPost('datasource/databases'),

  discoverTables: customPost('datasource/tables'),

  discoverColumns: customPost('datasource/columns'),

  discoverRetentionPolicies: customPost('datasource/retention-policies'),

  // MCP 服务列表（后端代理 ai-hub，透传 Cookie）
  getMcpServerPage: customGet('mcp/server/page'),

  // External Skill 列表（后端代理 ai-hub plaza skills，透传 Cookie）
  getSkillPage: customGet('skill/page'),
});
