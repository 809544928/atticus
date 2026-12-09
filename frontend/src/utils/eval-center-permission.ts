import { fetchCurrentUser } from '@/utils/user-cache';
import { fetchViewers } from '@/utils/viewers-cache';

/** 当前用户是否在配置中心 `eval_center_viewers` 工号列表内。
 *  列表包含 "ALL"（不区分大小写）时对所有已登录用户开放。 */
export async function userCanViewEvalCenter(): Promise<boolean> {
  try {
    const [user, viewers] = await Promise.all([
      fetchCurrentUser(),
      fetchViewers(),
    ]);
    const employeeNumber = (user?.employeeNumber ?? '').toString().trim();
    if (!employeeNumber) return false;
    if (viewers.eval_center.some((id: string) => (id || '').trim().toUpperCase() === 'ALL')) return true;
    return viewers.eval_center.some((id: string) => (id || '').trim() === employeeNumber);
  } catch {
    return false;
  }
}
