import Resource, { customGet } from '@yqg/resource';

declare const __STAGE__: string;

const getParams = () => ({
  redirectUrl: window.location.href,
});

const ChidoriWeb = new Resource();
Object.assign(ChidoriWeb, {
  urlPrefix:
    __STAGE__ === 'prod'
      ? 'https://chidori-admin.yangqianguan.com'
      : 'https://chidori-admin-test.yangqianguan.com',

  goLogin: customGet({
    url: 'SSO/login',
    targetSelf: true,
  }).bind(ChidoriWeb, { params: getParams() }),

  goModifyPassword: customGet({
    url: 'modify-password',
    targetSelf: true,
  }).bind(ChidoriWeb, { params: getParams() }),
});

export default ChidoriWeb;
