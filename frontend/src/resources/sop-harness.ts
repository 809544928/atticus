import { assign, customGet, customPost } from '@yqg/resource';

export default assign({
  urlPrefix: '/atticus/sop',

  getAgentTools: customGet('agent-tools'),

  writeToFeishu: customPost('write-feishu'),
});
