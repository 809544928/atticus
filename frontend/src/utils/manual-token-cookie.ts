/**
 * 手动配置的「生产 Admin Cookie」：用于非生产环境请求后端时透传到上游（如 Rhino）。
 * 前端在请求拦截器中自动带上，后端通过 X-Prod-Admin-Cookie 读取。
 */

const STORAGE_KEY = 'atticus.prod_admin_cookie';

/** 与后端 HEADER_PROD_ADMIN_COOKIE 一致 */
export const HEADER_PROD_ADMIN_COOKIE = 'X-Prod-Admin-Cookie';

/** 是否在右上角展示 Cookie 设置入口（仅本地和测试环境展示） */
export const SHOW_ALERT_COOKIE_SETTING = (() => {
  if (typeof window === 'undefined') return false;
  const host = window.location.hostname;
  return host === 'localhost' || host === '127.0.0.1' || host === 'test-atticus-admin.yangqianguan.com';
})();

export function getStoredAlertAdminCookie(): string {
  if (typeof localStorage === 'undefined') return '';
  try {
    return localStorage.getItem(STORAGE_KEY) ?? '';
  } catch {
    return '';
  }
}

export function setStoredAlertAdminCookie(value: string): void {
  try {
    if (value) {
      localStorage.setItem(STORAGE_KEY, value);
    } else {
      localStorage.removeItem(STORAGE_KEY);
    }
  } catch {
    // ignore
  }
}

/**
 * 返回要附加到请求头上的 Cookie 键值对（若有存储值）。
 * 用于单次请求覆盖或未走拦截器时的兼容；常规请求由拦截器统一带上。
 */
export function getAlertAdminHeaders(): Record<string, string> {
  const val = getStoredAlertAdminCookie();
  if (!val || !val.trim()) return {};
  return { [HEADER_PROD_ADMIN_COOKIE]: val.trim() };
}
