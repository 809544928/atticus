import ChidoriWeb from '@/resources/chidori-web';
import { axios } from '@yqg/resource';
import { message } from 'ant-design-vue';
import { computed, reactive } from 'vue';
import {
  getStoredAlertAdminCookie,
  HEADER_PROD_ADMIN_COOKIE,
} from '@/utils/manual-token-cookie';
import {
  YQG_STATUS_CODE_CHIDORI_NOT_LOGIN,
  YQG_STATUS_CODE_CHIDORI_SESSION_EXPIRED,
  YQG_STATUS_CODE_SSO_NOT_LOGIN,
  YQG_STATUS_CODE_SUCCESS,
} from './constant/status-code';
import { getRegion } from './use-region';

export const state = reactive({
  reqCount: 0,
});

export const loading = computed(() => state.reqCount > 0);

export const useInterceptor = () => {
  axios.interceptors.request.use(
    (req: any) => {
      if (!req.hideLoading) {
        state.reqCount += 1;
      }

      // 添加 fintopia-region 请求头
      req.headers = req.headers || {};
      req.headers['fintopia-region'] = getRegion();

      // 若有手动配置的 Prod Admin Cookie，自动带上（不覆盖已有）
      const storedCookie = getStoredAlertAdminCookie()?.trim();
      if (storedCookie) {
        const existing = req.headers[HEADER_PROD_ADMIN_COOKIE];
        if (existing === undefined || existing === null || existing === '') {
          req.headers[HEADER_PROD_ADMIN_COOKIE] = storedCookie;
        }
      }

      return req;
    },
    (err) => {
      state.reqCount += 1;

      return Promise.reject(err);
    },
  );
  axios.interceptors.response.use(
    (res: any) => {
      const {
        data: { status: { code, type, detail } = { code: '', type: '', detail: '' } },
        config: { hideLoading, responseType },
      } = res;
      if (!hideLoading) {
        state.reqCount -= 1;
      }

      if (responseType === 'blob') {
        return res;
      }

      switch (code) {
        case YQG_STATUS_CODE_SUCCESS: {
          return Promise.resolve(res);
        }

        case YQG_STATUS_CODE_CHIDORI_SESSION_EXPIRED:
        case YQG_STATUS_CODE_SSO_NOT_LOGIN:
        case YQG_STATUS_CODE_CHIDORI_NOT_LOGIN: {
          message.error('请重新登录');
          ChidoriWeb.goLogin();
          break;
        }

        default: {
          if (!hideLoading) {
            // 截断超长错误正文：避免后端偶发 dump 整段 Pydantic / traceback 文本
            // 时，message.error 在屏幕顶部弹一个跨屏红 banner（极差的体验）。
            // 截到 160 字够看出大概；要详情用户去 DevTools 看完整 response。
            const raw = String(type || detail || '未知错误');
            const content = raw.length > 160 ? raw.slice(0, 160) + '…' : raw;
            message.error(content);
          }
        }
      }

      return Promise.reject(res);
    },
    (error) => {
      // @ts-ignore
      const { response: { config: { hideLoading } = {} } = {}, isAxiosError } =
        error;
      if (!hideLoading && !isAxiosError) {
        state.reqCount -= 1;
        const raw = String(error?.message || '未知错误');
        const content = raw.length > 160 ? raw.slice(0, 160) + '…' : raw;
        message.error(content);
      }

      return Promise.reject(error.response || error);
    },
  );
};
