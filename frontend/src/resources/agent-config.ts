import { assign, customGet, customPost, customPut, customDelete } from '@yqg/resource';

export default assign({
  urlPrefix: '/atticus/agent/config',

  list: customGet('list'),
  get: customGet('get/:configId'),
  create: customPost('create'),
  update: customPut('update/:configId'),
  delete: customDelete('delete/:configId'),
  types: customGet('types'),
  systemEditors: customGet('system-editors'),
  builtinMcps: customGet('builtin-mcps'),
  validate: customPost('validate'),
});
