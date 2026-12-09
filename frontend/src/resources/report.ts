import { assign, customGet, customPost } from '@yqg/resource';

export default assign({
  urlPrefix: '/atticus/reports',

  listVersions: customGet('versions'),

  getDetail: customGet(':reportId'),

  reportFeedback: customPost(':reportId/feedback'),
});
