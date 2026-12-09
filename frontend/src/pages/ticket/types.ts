/**
 * 工单系统前端类型，与后端 ticket_schemas / ticket_models 严格对齐。
 * status 枚举值、事件 kind、verify 字段名以后端为准。
 */

export type TicketStatus = 'pending_analysis' | 'pending_confirm' | 'pending_verify' | 'closed';
export type Priority = 'P0' | 'P1' | 'P2' | 'P3';
export type TicketEventKind =
  | 'created'
  | 'edited'
  | 'transition'
  | 'agent_started'
  | 'agent_failed'
  | 'analysis'
  | 'verify'
  | 'notified'
  | 'writeback'
  | 'comment';

export interface VerifyProgress {
  consecutivePass: number;
  consecutiveRequired: number;
  runsExecuted: number;
  maxRuns: number;
  nextRunAt?: string;
  lastResult?: string | null;
}

export interface TicketListItem {
  ticketId: string;
  title: string;
  description: string;
  source: string;
  priority: Priority;
  status: TicketStatus;
  labels: string[];
  ownerName?: string | null;
  ownerEmail?: string | null;
  /** 我是负责人或创建者（用于「我的工单」筛选 / 删除权限） */
  isMine: boolean;
  /** 仅负责人=我（用于负责人列头像与「我」标签） */
  ownerIsMe: boolean;
  notifyGroup?: string | null;
  notifyPersons?: string[];
  occurredAt?: string | null;
  createdAt?: string | null;
  updatedAt?: string | null;
  verifyState?: VerifyProgress | null;
  /** 分析失败标记：status 仍为 pending_analysis，但前端展示成「分析失败」+ 醒目的重新分析入口 */
  analysisFailed?: boolean;
  analysisFailedError?: string | null;
}

export interface TicketEventItem {
  eventId: string;
  kind: TicketEventKind;
  actor: string;
  payload: Record<string, any>;
  createdAt?: string | null;
  /** 仅 analysis / verify 事件：关联 reports 集合的 report_id，用于调用 /reports/{id}/feedback */
  reportId?: string | null;
  /** 反馈状态：useful / not_useful / null（未反馈） */
  reportFeedback?: string | null;
  /** 报告全文（来自 reports 集合，仅 analysis / verify 事件填充） */
  reportContent?: string | null;
}

export interface AnalysisVersion {
  eventId: string;
  report: string;
  meta: Record<string, any>;
  createdAt?: string | null;
  reportId?: string | null;
  reportFeedback?: string | null;
}

export interface TicketDetailItem extends TicketListItem {
  sop?: string | null;
  sourceMeta: Record<string, any>;
  events: TicketEventItem[];
  analysisVersions: AnalysisVersion[];
  effectiveAnalysisEventId?: string | null;
  /** 以下三项用于「编辑工单」表单预填 */
  verifyPlan: Record<string, any>;
  agentName?: string | null;
  occurredEndAt?: string | null;
}

export interface TicketListResponseBody {
  data: TicketListItem[];
  total: number;
  page: number;
  pageSize: number;
  counts: Record<string, number>;
}

/** KPI / 状态色板。label 用于列表/KPI/StatusPipeline；ActionZone 用自己的「动作语」展示，无需对齐。 */
export const STATUS_META: Record<
  TicketStatus,
  { label: string; cls: string; token: string }
> = {
  pending_analysis: { label: '分析中', cls: 's-analysis', token: '--color-info' },
  pending_confirm: { label: '待确认', cls: 's-confirm', token: '--color-warning' },
  pending_verify: { label: '验证中', cls: 's-verify', token: '--color-verify' },
  closed: { label: '已关闭', cls: 's-closed', token: '--color-success' },
};

/** 「分析失败」展示：status 仍是 pending_analysis 但 analysisFailed=true。 */
export const ANALYSIS_FAILED_META = {
  label: '分析失败',
  cls: 's-failed',
  token: '--color-error',
};

/** 取实际展示 meta：分析失败优先覆盖 pending_analysis 的默认「分析中」。 */
export function statusMeta(t: TicketListItem) {
  if (t.status === 'pending_analysis' && t.analysisFailed) return ANALYSIS_FAILED_META;
  return STATUS_META[t.status];
}

export const PRIORITY_LIST: Priority[] = ['P0', 'P1', 'P2', 'P3'];
