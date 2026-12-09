import AlertAnalysisResource from '@/resources/alert-analysis';
import { pinyin } from 'pinyin-pro';

export interface EmployeeOption {
  id: string;
  name: string;
  department?: string;
  mail?: string;
}

export interface EmployeeSelectOption {
  label: string;
  value: string;
  /** 拼音等扩展搜索字段，不用于展示 */
  searchText?: string;
}

/** 姓名拼音（全拼 + 首字母），用于本地下拉搜索 */
export function buildEmployeeNameSearchText(name: string): string {
  const n = plainEmployeeName(name).trim();
  if (!n) return '';
  const full = pinyin(n, { toneType: 'none', type: 'array' }).join('');
  const initials = pinyin(n, { pattern: 'first', toneType: 'none', type: 'array' }).join('');
  if (!full && !initials) return '';
  return [full, initials].filter(Boolean).join(' ');
}

/** 姓名 / 邮箱 / 工号 + 拼音，供 Select filter 匹配 */
export function employeeOptionSearchText(e: EmployeeOption): string {
  const n = normalizeEmployeeOption(e);
  return [n.name, n.mail, n.id, buildEmployeeNameSearchText(n.name)].filter(Boolean).join(' ');
}

/** 从旧版 "姓名 - (部门 邮箱)" 格式解析元数据 */
export function parseLegacyEmployeeMeta(name: string): {
  name: string;
  department?: string;
  mail?: string;
} {
  const n = (name || '').trim();
  const m = n.match(/^(.+?)\s*-\s*\((.+)\)\s*$/);
  if (!m) return { name: n };
  const inner = m[2].trim();
  const tokens = inner.split(/\s+/).filter(Boolean);
  const mail = tokens.find((t) => t.includes('@'));
  const department = tokens.filter((t) => t !== mail).join(' ').trim();
  return {
    name: m[1].trim(),
    department: department || undefined,
    mail,
  };
}

export function plainEmployeeName(name: string): string {
  return parseLegacyEmployeeMeta(name).name;
}

/** 规范化员工条目（姓名、部门、邮箱） */
export function normalizeEmployeeOption(row: EmployeeOption): EmployeeOption {
  const legacy = parseLegacyEmployeeMeta(row.name);
  const department = (row.department || legacy.department || '').trim();
  const mail = (row.mail || legacy.mail || '').trim();
  return {
    ...row,
    name: legacy.name || row.name,
    department: department || undefined,
    mail: mail || undefined,
  };
}

/** 下拉与已选标签展示：姓名 · 部门 · 邮箱（与巡检可操作成员一致） */
export function formatEmployeeOptionLabel(e: EmployeeOption): string {
  const n = normalizeEmployeeOption(e);
  const parts = [n.name, n.department, n.mail].filter(Boolean);
  return parts.length > 0 ? parts.join(' · ') : '—';
}

/** 存邮箱的多选下拉选项（巡检通知人 / 评测审核人员等） */
export function buildEmployeeMailSelectOptions(
  employees: EmployeeOption[],
): EmployeeSelectOption[] {
  return employees
    .map((row) => normalizeEmployeeOption(row))
    .filter((e) => !!e.mail)
    .map((e) => ({
      value: e.mail as string,
      label: formatEmployeeOptionLabel(e),
      searchText: employeeOptionSearchText(e),
    }));
}

/** 创建人筛选等：姓名 · 邮箱（不含部门） */
export function buildEmployeeNameMailSelectOptions(
  employees: EmployeeOption[],
): EmployeeSelectOption[] {
  return employees
    .map((row) => normalizeEmployeeOption(row))
    .filter((e) => !!e.mail)
    .map((e) => ({
      value: e.mail as string,
      label: [e.name, e.mail].filter(Boolean).join(' · '),
      searchText: employeeOptionSearchText(e),
    }));
}

export function employeeLabelByMail(
  employees: EmployeeOption[],
  mail: string,
): string {
  const emp = employees.map((row) => normalizeEmployeeOption(row)).find((e) => e.mail === mail);
  return emp ? formatEmployeeOptionLabel(emp) : mail;
}

/** 已选标签仅展示姓名 */
export function employeeNameByMail(employees: EmployeeOption[], mail: string): string {
  const emp = employees.map((row) => normalizeEmployeeOption(row)).find((e) => e.mail === mail);
  return emp?.name || mail;
}

export function filterEmployeeSelectOption(input: string, option: unknown): boolean {
  const kw = input.trim().toLowerCase();
  if (!kw) return true;
  const o = option as EmployeeSelectOption | undefined;
  const haystack = `${o?.label ?? ''} ${o?.value ?? ''} ${o?.searchText ?? ''}`.toLowerCase();
  if (haystack.includes(kw)) return true;
  // 兼容未挂 searchText 的少量自定义选项
  if (!o?.searchText) {
    const namePart = (o?.label ?? '').split(' · ')[0]?.trim();
    if (namePart) {
      return buildEmployeeNameSearchText(namePart).toLowerCase().includes(kw);
    }
  }
  return false;
}

const CACHE_TTL = 5 * 60 * 1000; // 5 minutes

let cachedData: EmployeeOption[] | null = null;
let cacheTime = 0;
let inflightPromise: Promise<EmployeeOption[]> | null = null;

export async function fetchEmployeesCached(): Promise<EmployeeOption[]> {
  if (cachedData && Date.now() - cacheTime < CACHE_TTL) {
    return cachedData;
  }
  if (inflightPromise) {
    return inflightPromise;
  }
  inflightPromise = (async () => {
    try {
      const res = await AlertAnalysisResource.listEmployees({ hideLoading: true });
      const body = res?.data?.body ?? res?.data ?? {};
      const raw: EmployeeOption[] = Array.isArray(body.data) ? body.data : [];
      cachedData = raw.map((row) => normalizeEmployeeOption(row));
      cacheTime = Date.now();
      return cachedData;
    } catch {
      return cachedData ?? [];
    } finally {
      inflightPromise = null;
    }
  })();
  return inflightPromise;
}

/** 清除缓存（接口字段变更后便于立即刷新） */
export function clearEmployeeCache(): void {
  cachedData = null;
  cacheTime = 0;
}
