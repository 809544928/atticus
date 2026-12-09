import { assign, customGet } from '@yqg/resource';

export default assign({
  urlPrefix: '/atticus/user',

  fetch: customGet('me'),

  logout: customGet({ url: '/chidori/admin/user/logout' }),
});
