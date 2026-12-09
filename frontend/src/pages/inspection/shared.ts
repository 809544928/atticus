/* ──────────────────── Types ──────────────────── */

export interface InspectionTask {
  id: string;
  name: string;
  instruction: string;
  agentName: string;
  /** llm_model_config 中的模型 key，空则服务端默认 */
  model?: string;
  notifyGroup: string;
  notifyPersons?: string[];
  notifyWebhooks?: string[];
  cron: string;
  enabled: boolean;
  feishuOutputWikiLink?: string;
  operators?: string[];
  yjobJobId?: number;
  yjobJobUrl?: string;
  createdAt?: string;
  updatedAt?: string;
  createdBy?: string;
  updatedBy?: string;
  /** 自动反馈（同版本自动反馈）开关；劣化保护触发时会被系统置 false。 */
  autoAdoptionEnabled?: boolean;
  /** 自动反馈元信息（恢复人与时间、暂停原因） */
  autoAdoptionMeta?: {
    operatedAt?: string;
    operatedBy?: string;
  };
  burstConfig?: {
    enabled: boolean;
    intervalMinutes?: number;
    durationMinutes?: number;
    cron?: string;
    yjobJobId?: number;
  };
  burstState?: {
    active: boolean;
    startedAt?: string;
    expiresAt?: string;
    triggeredBy?: string;
    executedCount: number;
  };
}

/* ──────────────────── Cron helpers ──────────────────── */

export const CRON_PRESETS: Array<{ label: string; value: string; desc: string }> = [
  { label: '每分钟', value: '0 * * * * ?', desc: '每分钟执行' },
  { label: '每 5 分钟', value: '0 0/5 * * * ?', desc: '每 5 分钟执行' },
  { label: '每 10 分钟', value: '0 0/10 * * * ?', desc: '每 10 分钟执行' },
  { label: '每 15 分钟', value: '0 0/15 * * * ?', desc: '每 15 分钟执行' },
  { label: '每 30 分钟', value: '0 0/30 * * * ?', desc: '每 30 分钟执行' },
  { label: '每小时', value: '0 0 * * * ?', desc: '每小时整点执行' },
  { label: '每 2 小时', value: '0 0 0/2 * * ?', desc: '每 2 小时执行' },
  { label: '每 4 小时', value: '0 0 0/4 * * ?', desc: '每 4 小时执行' },
  { label: '每 6 小时', value: '0 0 0/6 * * ?', desc: '每 6 小时执行' },
  { label: '每天 00:00', value: '0 0 0 * * ?', desc: '每天凌晨 0 点' },
  { label: '每天 08:00', value: '0 0 8 * * ?', desc: '每天早上 8 点' },
  { label: '每天 09:00', value: '0 0 9 * * ?', desc: '每天早上 9 点' },
  { label: '每天 12:00', value: '0 0 12 * * ?', desc: '每天中午 12 点' },
  { label: '每天 18:00', value: '0 0 18 * * ?', desc: '每天下午 6 点' },
  { label: '工作日 09:00', value: '0 0 9 ? * MON-FRI', desc: '周一至周五早 9 点' },
  { label: '每周一 09:00', value: '0 0 9 ? * MON', desc: '每周一早 9 点' },
];

export const AGENT_COLORS: Record<string, string> = {
  default: 'blue',
  apm: 'cyan',
  log: 'orange',
  biz: 'purple',
  feishu: 'green',
};

export function agentColor(name: string): string {
  return AGENT_COLORS[name?.toLowerCase() ?? ''] ?? 'geekblue';
}

export function fmtTime(t?: string): string {
  if (!t) return '—';
  try { return new Date(t).toLocaleString('zh-CN'); } catch { return t; }
}

export function isOnTheHourCron(cron?: string): boolean {
  if (!cron?.trim()) return false;
  const parts = cron.trim().split(/\s+/);
  if (parts.length < 6) return false;
  return parts[0] === '0' && parts[1] === '0';
}

// Quartz DOW: 1=SUN … 7=SAT  →  display name
const QDOW_NAMES: Record<string, string> = {
  '1': '周日', '2': '周一', '3': '周二', '4': '周三',
  '5': '周四', '6': '周五', '7': '周六',
  SUN: '周日', MON: '周一', TUE: '周二', WED: '周三',
  THU: '周四', FRI: '周五', SAT: '周六',
};

function quartzDowToJs(q: number): number { return q === 7 ? 6 : q - 1; }

const QMON_TO_NUM: Record<string, number> = {
  JAN: 0, FEB: 1, MAR: 2, APR: 3, MAY: 4, JUN: 5,
  JUL: 6, AUG: 7, SEP: 8, OCT: 9, NOV: 10, DEC: 11,
};
const QDOW_TO_NUM: Record<string, number> = {
  SUN: 1, MON: 2, TUE: 3, WED: 4, THU: 5, FRI: 6, SAT: 7,
};

function replaceAlpha(s: string, map: Record<string, number>): string {
  return s.replace(/[A-Z]{3}/gi, (m) => {
    const v = map[m.toUpperCase()];
    return v !== undefined ? String(v) : m;
  });
}

function expandField(field: string, min: number, max: number): number[] | null {
  if (field === '?' || field === '*') return null;
  const result = new Set<number>();
  for (const part of field.split(',')) {
    if (part.includes('/')) {
      const [rangePart, stepStr] = part.split('/');
      const step = parseInt(stepStr, 10);
      if (isNaN(step) || step <= 0) return null;
      let start = min;
      if (rangePart !== '*' && rangePart !== '') {
        start = parseInt(rangePart, 10);
        if (isNaN(start)) return null;
      }
      for (let v = start; v <= max; v += step) result.add(v);
    } else if (part.includes('-')) {
      const [a, b] = part.split('-').map(Number);
      if (isNaN(a) || isNaN(b)) return null;
      if (a <= b) { for (let v = a; v <= b; v++) result.add(v); }
      else { for (let v = a; v <= max; v++) result.add(v); for (let v = min; v <= b; v++) result.add(v); }
    } else {
      const v = parseInt(part, 10);
      if (!isNaN(v)) result.add(v);
    }
  }
  return result.size > 0 ? [...result].sort((a, b) => a - b) : null;
}

export function cronToHuman(cron?: string): string {
  if (!cron || !cron.trim()) return '—';
  const preset = CRON_PRESETS.find((p) => p.value === cron.trim());
  if (preset) return preset.desc;

  const parts = cron.trim().split(/\s+/);
  if (parts.length < 6) return cron;
  const [sec, min, hour, dom, _mon, dow] = parts;

  const isWild = (v: string) => v === '*' || v === '?';
  const isFixed = (v: string) => /^\d+$/.test(v);
  const isStep = (v: string) => v.includes('/');
  const pad2 = (v: string) => v.padStart(2, '0');
  const dowName = (v: string) => QDOW_NAMES[v.toUpperCase()] ?? v;

  const pieces: string[] = [];

  if (!isWild(dow)) {
    const raw = dow.toUpperCase();
    if (raw === 'L') {
      pieces.push('每周六');
    } else if (raw.endsWith('L')) {
      pieces.push(`每月最后一个${dowName(raw.replace('L', ''))}`);
    } else if (raw.includes('#')) {
      const [d, n] = raw.split('#');
      const ordinal = ['', '第一', '第二', '第三', '第四', '第五'][parseInt(n, 10)] ?? `第${n}`;
      pieces.push(`每月${ordinal}个${dowName(d)}`);
    } else {
      const mapped = raw.split(',').map((d) => {
        if (d.includes('-')) {
          const [a, b] = d.split('-');
          return `${dowName(a)}至${dowName(b)}`;
        }
        return dowName(d);
      });
      pieces.push(mapped.join('、'));
    }
  } else if (!isWild(dom)) {
    const raw = dom.toUpperCase();
    if (raw === 'L') {
      pieces.push('每月最后一天');
    } else if (raw === 'LW') {
      pieces.push('每月最后一个工作日');
    } else if (raw.startsWith('L-')) {
      pieces.push(`每月倒数第 ${raw.slice(2)} 天`);
    } else if (raw.endsWith('W')) {
      pieces.push(`每月 ${raw.replace('W', '')} 日最近工作日`);
    } else if (isStep(dom)) {
      pieces.push(`每 ${dom.split('/')[1]} 天`);
    } else {
      pieces.push(`每月 ${dom} 日`);
    }
  } else {
    pieces.push('每天');
  }

  if (isWild(hour)) {
    pieces.push('每小时');
  } else if (isStep(hour)) {
    const [start, step] = hour.split('/');
    pieces.push(`每 ${step} 小时${start !== '0' && start !== '*' ? `（从 ${start} 时起）` : ''}`);
  } else if (hour.includes(',')) {
    pieces.push(`${hour} 时`);
  } else if (hour.includes('-')) {
    pieces.push(`${hour} 时`);
  }

  if (isWild(min)) {
    pieces.push('每分钟');
  } else if (isStep(min)) {
    const [start, step] = min.split('/');
    pieces.push(`每 ${step} 分钟${start !== '0' && start !== '*' ? `（从第 ${start} 分起）` : ''}`);
  }

  if (isFixed(hour) && isFixed(min)) {
    const timeParts = [pad2(hour), pad2(min)];
    if (isFixed(sec) && sec !== '0') timeParts.push(pad2(sec));
    pieces.push(timeParts.join(':'));
  } else {
    if (isFixed(hour) && !isFixed(min)) pieces.push(`${pad2(hour)} 时`);
    if (isFixed(min) && !isFixed(hour)) pieces.push(`${pad2(min)} 分`);
    if (isFixed(sec) && sec !== '0') pieces.push(`${pad2(sec)} 秒`);
  }

  return pieces.join(' ');
}

export function getNextCronTime(cron?: string, after?: Date): Date | null {
  if (!cron?.trim()) return null;
  const parts = cron.trim().toUpperCase().split(/\s+/);
  if (parts.length < 6) return null;

  const secField = parts[0];
  const minField = parts[1];
  const hourField = parts[2];
  const domField = replaceAlpha(parts[3], {});
  const monField = replaceAlpha(parts[4], QMON_TO_NUM);
  const dowField = replaceAlpha(parts[5], QDOW_TO_NUM);

  const secs = expandField(secField, 0, 59) ?? [...Array(60).keys()];
  const mins = expandField(minField, 0, 59) ?? [...Array(60).keys()];
  const hours = expandField(hourField, 0, 23) ?? [...Array(24).keys()];
  const jsMonths = expandField(monField, 0, 11) ?? [...Array(12).keys()];

  const hasDow = dowField !== '?' && dowField !== '*';
  const hasDom = domField !== '?' && domField !== '*';
  let dowSet: number[] | null = null;
  let domSet: number[] | null = null;

  if (hasDow) {
    const raw = expandField(dowField, 1, 7);
    if (raw) {
      dowSet = [...new Set(raw.map(quartzDowToJs))].sort((a, b) => a - b);
    }
  }
  if (hasDom) {
    if (/[LW#]/.test(domField)) {
      domSet = null;
    } else {
      domSet = expandField(domField, 1, 31);
    }
  }

  const start = after ?? new Date();
  const d = new Date(start.getTime() + 1000);
  d.setMilliseconds(0);

  const limit = new Date(start.getTime() + 2 * 365 * 24 * 3600 * 1000);

  while (d < limit) {
    const mo = d.getMonth();
    if (!jsMonths.includes(mo)) {
      const nextMo = jsMonths.find((m) => m > mo);
      if (nextMo !== undefined) { d.setMonth(nextMo, 1); d.setHours(0, 0, 0, 0); }
      else { d.setFullYear(d.getFullYear() + 1, jsMonths[0], 1); d.setHours(0, 0, 0, 0); }
      continue;
    }

    const day = d.getDate();
    const jsDay = d.getDay();

    let dayOk = true;
    if (dowSet && !dowSet.includes(jsDay)) dayOk = false;
    if (domSet && !domSet.includes(day)) dayOk = false;
    if (!dayOk) {
      d.setDate(day + 1); d.setHours(0, 0, 0, 0);
      continue;
    }

    const hr = d.getHours();
    const nextHr = hours.find((h) => h >= hr);
    if (nextHr === undefined) {
      d.setDate(day + 1); d.setHours(0, 0, 0, 0);
      continue;
    }
    if (nextHr > hr) { d.setHours(nextHr, 0, 0, 0); }

    const curHr = d.getHours();
    if (!hours.includes(curHr)) {
      d.setDate(d.getDate() + 1); d.setHours(0, 0, 0, 0);
      continue;
    }

    const mn = d.getMinutes();
    const nextMn = mins.find((m) => m >= mn);
    if (nextMn === undefined) {
      const nxH = hours.find((h) => h > curHr);
      if (nxH !== undefined) { d.setHours(nxH, mins[0], 0, 0); continue; }
      d.setDate(d.getDate() + 1); d.setHours(0, 0, 0, 0);
      continue;
    }
    if (nextMn > mn) { d.setMinutes(nextMn, 0, 0); }

    const curMn = d.getMinutes();
    if (!mins.includes(curMn)) {
      const nxMn = mins.find((m) => m > curMn);
      if (nxMn !== undefined) { d.setMinutes(nxMn, 0, 0); continue; }
      const nxH2 = hours.find((h) => h > d.getHours());
      if (nxH2 !== undefined) { d.setHours(nxH2, mins[0], 0, 0); continue; }
      d.setDate(d.getDate() + 1); d.setHours(0, 0, 0, 0);
      continue;
    }

    const sc = d.getSeconds();
    const nextSc = secs.find((s) => s >= sc);
    if (nextSc === undefined) {
      const nxMn2 = mins.find((m) => m > curMn);
      if (nxMn2 !== undefined) { d.setMinutes(nxMn2, secs[0], 0); continue; }
      const nxH3 = hours.find((h) => h > d.getHours());
      if (nxH3 !== undefined) { d.setHours(nxH3, mins[0], secs[0], 0); continue; }
      d.setDate(d.getDate() + 1); d.setHours(0, 0, 0, 0);
      continue;
    }
    d.setSeconds(nextSc, 0);

    if (
      jsMonths.includes(d.getMonth()) &&
      hours.includes(d.getHours()) &&
      mins.includes(d.getMinutes()) &&
      secs.includes(d.getSeconds()) &&
      (!dowSet || dowSet.includes(d.getDay())) &&
      (!domSet || domSet.includes(d.getDate()))
    ) {
      return d;
    }

    d.setSeconds(d.getSeconds() + 1);
  }
  return null;
}

/* ──────────────────── Options-based helpers（纯函数，从 setup 闭包改造） ──────────────────── */

export function modelDisplayLabel(
  modelOptions: Array<{ label: string; value: string }>,
  key?: string,
): string {
  if (!key) return '默认';
  const found = modelOptions.find((o) => o.value === key);
  return found ? found.label : key;
}

export function groupName(
  groupOptions: Array<{ id: string; name: string }>,
  groupsLoading: boolean,
  id?: string,
): string {
  if (!id) return '—';
  const found = groupOptions.find((g) => g.id === id);
  if (found) return found.name;
  return groupsLoading ? '' : id;
}

export function personName(
  employeeOptions: Array<{ id: string; name: string }>,
  id?: string,
): string {
  return employeeOptions.find((e) => e.id === id)?.name ?? id ?? '—';
}
