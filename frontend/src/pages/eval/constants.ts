import LifesaverResource from '@/resources/lifesaver';

/** 采样策略展示名（与创建页选项一致） */
export const SAMPLER_STRATEGY_LABELS: Record<string, string> = {
  all: '全量',
  random: '随机',
  stratified: '分组均衡',
  failure_biased: '失败偏向',
};

// ── Datasource display mapping (shared across list / detail / form) ──

export interface DatasourceDisplayInfo {
  value: string;
  label: string;
  color: string;
}

const DATASOURCE_COLOR_PALETTE = ['blue', 'purple', 'green', 'cyan', 'orange', 'magenta', 'geekblue'];

let _datasourceCache: DatasourceDisplayInfo[] | null = null;

export async function loadDatasourceDisplayMap(): Promise<DatasourceDisplayInfo[]> {
  if (_datasourceCache) return _datasourceCache;
  try {
    const res = await LifesaverResource.getAllOptions();
    const body = (res as any)?.data?.body ?? {};
    _datasourceCache = ((body.datasources ?? []) as any[]).map((o, idx) => ({
      value: o.value,
      label: o.label || o.value,
      color: DATASOURCE_COLOR_PALETTE[idx % DATASOURCE_COLOR_PALETTE.length],
    }));
  } catch {
    _datasourceCache = [];
  }
  return _datasourceCache;
}

export function matchDatasourceDisplay(
  raw: string,
  map: DatasourceDisplayInfo[],
): DatasourceDisplayInfo | undefined {
  return map.find((d) => d.value === raw);
}

/** Read a persisted filter/sort value from localStorage (safe, never throws). */
export function loadPersistedValue(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

/** Persist a filter/sort value to localStorage; ``null``/``''`` clears it. */
export function savePersistedValue(key: string, value: string | null | undefined): void {
  try {
    if (value === null || value === undefined || value === '') {
      localStorage.removeItem(key);
    } else {
      localStorage.setItem(key, value);
    }
  } catch {
    /* storage unavailable (private mode / quota) — degrade silently */
  }
}

export function formatDateTimeMinute(value: string | Date | null | undefined): string {
  if (!value) return '—';
  try {
    return new Date(value).toLocaleString('zh-CN', {
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    });
  } catch {
    return '—';
  }
}
