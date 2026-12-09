import dayjs from 'dayjs';

import type { Priority, TicketEventKind } from './types';

export function relTime(dateStr?: string | null): string {
  if (!dateStr) return '';
  const d = dayjs(dateStr);
  if (!d.isValid()) return '';
  const now = dayjs();
  const diffMin = now.diff(d, 'minute');
  if (diffMin < 1) return '刚刚';
  if (diffMin < 60) return `${diffMin} 分钟前`;
  const diffH = now.diff(d, 'hour');
  if (diffH < 24) return `${diffH} 小时前`;
  const diffD = now.diff(d, 'day');
  if (diffD < 30) return `${diffD} 天前`;
  return d.format('YYYY-MM-DD');
}

export function clock(dateStr?: string | null): string {
  if (!dateStr) return '';
  const d = dayjs(dateStr);
  return d.isValid() ? d.format('HH:mm:ss') : '';
}

export function hm(dateStr?: string | null): string {
  if (!dateStr) return '';
  const d = dayjs(dateStr);
  return d.isValid() ? d.format('HH:mm') : '';
}

export function prioClass(p?: Priority | string): string {
  return `prio ${(p || 'P3').toLowerCase()}`;
}

const SOURCE_LABELS: Record<string, string> = { 'atticus.page': '手动创建' };

export function sourceLabel(s?: string | null): string {
  return s ? SOURCE_LABELS[s] || s : '';
}

const AVATAR_COLORS = [
  'linear-gradient(135deg,#FF9500,#FF3B30)',
  'linear-gradient(135deg,#007AFF,#53DBC9)',
  'linear-gradient(135deg,#34C759,#53DBC9)',
  '#8A8A8E',
];

export function avatarBg(name?: string | null, isMine = false): string {
  if (isMine) return 'linear-gradient(135deg,#6C5CE7,#8B7BF0)';
  if (!name) return '#8A8A8E';
  let h = 0;
  for (let i = 0; i < name.length; i += 1) h = (h * 31 + name.charCodeAt(i)) % AVATAR_COLORS.length;
  return AVATAR_COLORS[h];
}

export function avatarText(name?: string | null, isMine = false): string {
  if (isMine) return '我';
  if (!name) return '—';
  return shortOwnerName(name).charAt(0);
}

/** 负责人列展示名兜底：若是邮箱则截到 @ 前。 */
export function shortOwnerName(name?: string | null): string {
  const s = (name || '').trim();
  const at = s.indexOf('@');
  return at > 0 ? s.slice(0, at) : s;
}

/** 事件配色 token：pill 背景 / pill 文字 / 时间线左缘三处共用。 */
type EventStyle = { pillBg: string; pillFg: string; edge: string };
const tone = (bg: string, c: string): EventStyle => ({ pillBg: bg, pillFg: c, edge: c });
const TONE = {
  primary: tone('var(--color-primary-light)', 'var(--color-primary)'),
  info: tone('rgba(0,122,255,.12)', 'var(--color-info)'),
  success: tone('rgba(52,199,89,.14)', 'var(--color-success)'),
  warning: tone('rgba(255,149,0,.14)', 'var(--color-warning)'),
  verify: tone('rgba(0,180,166,.14)', 'var(--color-verify)'),
  error: tone('rgba(255,59,48,.12)', 'var(--color-error)'),
  purple: tone('rgba(108,92,231,.14)', '#6C5CE7'),
};

export const EVENT_STYLES: Record<string, EventStyle> = {
  created: TONE.primary, edited: TONE.purple, agent_started: TONE.primary,
  analysis: TONE.info, transition: TONE.info, verify: TONE.verify,
  notified: TONE.success, comment: TONE.warning, writeback: TONE.primary,
  agent_failed: TONE.error,
};

export const eventStyle = (kind: string) => EVENT_STYLES[kind] || EVENT_STYLES.created;

const EVENT_LABELS: Record<string, string> = {
  created: '工单创建', edited: '工单编辑', agent_started: '分析 Agent 已拉起',
  analysis: '分析完成', notified: '已通知', comment: '备注', transition: '状态流转',
  verify: 'POST CHECK', writeback: '回写', agent_failed: 'Agent 异常',
};
export const eventLabel = (kind: TicketEventKind | string) => EVENT_LABELS[kind] || kind;
