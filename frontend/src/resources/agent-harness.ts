import { assign, customGet, customPost } from '@yqg/resource';

/**
 * Agent Harness 助填能力对应的 API。
 *
 * - validate：保存前调用，返回三档 issues（auto_fixed / severe / warning）；
 *   前端按 severity 决定合并 patch、阻塞、或弹 confirm。
 *
 * 挂在 /atticus/agent/config 下，单独抽出以便 harness 模块直接消费。
 */
export default assign({
  urlPrefix: '/atticus/agent/config',

  validate: customPost('validate'),
});
