import {
  CheckCircleOutlined,
  CheckOutlined,
  ClockCircleOutlined,
  CommentOutlined,
  CopyOutlined,
  DashboardOutlined,
  DownOutlined,
  FilterOutlined,
  LikeFilled,
  LikeOutlined,
  LoadingOutlined,
  ReloadOutlined,
  RightOutlined,
  SendOutlined,
  ShareAltOutlined,
} from '@ant-design/icons-vue';
import {
  Button,
  Card,
  Col,
  DatePicker,
  Drawer,
  Dropdown,
  Empty,
  Input,
  Menu,
  message,
  Modal,
  Row,
  Select,
  Space,
  Spin,
  Statistic,
  Table,
  Tabs,
  Tag,
  Tooltip,
  Popover,
} from 'ant-design-vue';
import type { CSSProperties } from 'vue';
import { computed, defineComponent, nextTick, onMounted, onUnmounted, ref, watch } from 'vue';

import { Marked } from 'marked';

import BizResource from '@/resources/biz';
import { ChatInput } from '@/components/ChatInput';
import DashboardResource, { QualityRiskResource, ModelRoutingResource } from '@/resources/dashboard';
import ChatResource from '@/resources/chat';
import { fetchCurrentUser } from '@/utils/user-cache';
import { fetchViewers } from '@/utils/viewers-cache';

import type { StreamEventDTO, ToolCall } from '@/pages/console/types';

import { use } from 'echarts/core';
import { CanvasRenderer } from 'echarts/renderers';
import { LineChart, BarChart, PieChart, ScatterChart } from 'echarts/charts';
import {
  TitleComponent,
  TooltipComponent,
  LegendComponent,
  GridComponent,
  MarkLineComponent,
} from 'echarts/components';
import VChart from 'vue-echarts';

use([
  CanvasRenderer,
  LineChart,
  BarChart,
  PieChart,
  ScatterChart,
  TitleComponent,
  TooltipComponent,
  LegendComponent,
  GridComponent,
  MarkLineComponent,
]);

import { normalizeThematicBreaks, useDoubleTildeStrikethroughOnly } from '@/utils/markedGfm';

const _marked = new Marked({ breaks: true, gfm: true });
useDoubleTildeStrikethroughOnly(_marked);

function _renderMarkdown(md: string): string {
  const html = _marked.parse(normalizeThematicBreaks(md));
  return typeof html === 'string' ? html : '';
}

/* ──────────────────── Styles ──────────────────── */

const S: Record<string, CSSProperties> = {
  page: {
    display: 'flex',
    flexDirection: 'column',
    height: 'calc(100vh - 64px)',
    backgroundColor: '#f0f2f5',
    overflow: 'auto',
  },
  toolbar: {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    padding: '12px 24px',
    backgroundColor: '#fff',
    borderBottom: '1px solid #f0f0f0',
    flexShrink: 0,
  },
  toolbarLeft: {
    display: 'flex',
    alignItems: 'center',
    gap: '16px',
  },
  title: {
    fontSize: '18px',
    fontWeight: 600,
    margin: 0,
  },
  content: {
    flex: 1,
    padding: '16px 24px',
    overflow: 'auto',
  },
  sectionTitle: {
    fontSize: '14px',
    fontWeight: 600,
    color: '#666',
    margin: '16px 0 12px 0',
    paddingLeft: '4px',
    borderLeft: '3px solid #8daaf9',
  },
  statCard: {
    borderRadius: '8px',
    height: '100%',
  },
  chartCard: {
    borderRadius: '8px',
    marginTop: '16px',
  },
  chartContainer: {
    height: '320px',
  },
  rankList: {
    maxHeight: '320px',
    overflow: 'auto',
  },
  rankItem: {
    display: 'flex',
    justifyContent: 'space-between',
    alignItems: 'center',
    padding: '8px 0',
    borderBottom: '1px solid #f5f5f5',
  },
  rankIndex: {
    display: 'inline-flex',
    alignItems: 'center',
    justifyContent: 'center',
    width: '24px',
    height: '24px',
    borderRadius: '50%',
    fontSize: '12px',
    fontWeight: 600,
    marginRight: '8px',
  },
  emptyWrap: {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    height: '200px',
  },
  qrDiscussMsgUser: {
    alignSelf: 'flex-end',
    maxWidth: '85%',
    padding: '12px 16px',
    borderRadius: '14px',
    backgroundColor: 'rgba(108, 92, 231, 0.1)',
    fontSize: '14px',
    lineHeight: 1.5,
    border: '1px solid rgba(108, 92, 231, 0.2)',
  },
  qrDiscussMsgBot: {
    alignSelf: 'flex-start',
    maxWidth: '85%',
    padding: '12px 16px',
    borderRadius: '14px',
    backgroundColor: 'rgba(248, 250, 252, 0.95)',
    fontSize: '14px',
    lineHeight: 1.5,
    border: '1px solid rgba(148, 163, 184, 0.15)',
    boxShadow: '0 1px 2px rgba(0,0,0,0.03)',
  },
  qrThinkingWrapper: {
    marginBottom: '8px',
    padding: '8px 12px',
    borderLeft: '2px solid var(--color-primary, #6c5ce7)',
    borderRadius: '0 4px 4px 0',
    fontSize: '13px',
    lineHeight: 1.5,
    userSelect: 'none' as const,
  },
  qrThinkingSummary: {
    display: 'flex',
    alignItems: 'flex-start',
    gap: '6px',
  },
  qrThinkingIcon: {
    width: '16px',
    height: '16px',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    flexShrink: 0,
    marginTop: '1px',
  },
  qrThinkingText: {
    flex: 1,
    color: 'rgba(0,0,0,0.85)',
    fontWeight: '500',
    fontSize: '12px',
    overflow: 'hidden',
    textOverflow: 'ellipsis',
    display: '-webkit-box',
    WebkitLineClamp: 2,
    WebkitBoxOrient: 'vertical' as const,
  },
  qrThinkingExpand: {
    flexShrink: 0,
    fontSize: '10px',
    color: '#8c8c8c',
  },
  qrThinkingStatus: {
    fontSize: '11px',
    color: '#8c8c8c',
    paddingLeft: '22px',
    marginTop: '2px',
  },
  qrThinkingDetails: {
    marginTop: '6px',
    paddingTop: '6px',
    paddingLeft: '22px',
    borderTop: '1px solid #f0f0f0',
  },
  qrThinkingDetailItem: {
    display: 'flex',
    alignItems: 'center',
    gap: '6px',
    padding: '2px 0',
    fontSize: '11px',
    color: '#8c8c8c',
  },
  qrThinkingToolName: {
    fontFamily: 'monospace',
    fontSize: '11px',
    fontWeight: '500',
    color: 'rgba(0,0,0,0.85)',
  },
  metricValue: {
    fontSize: '26px',
    fontWeight: 600,
    lineHeight: '1.2',
  },
  metricLabel: {
    fontSize: '13px',
    color: '#8c8c8c',
    marginBottom: '8px',
  },
};

/* ──────────────────── Time range presets ──────────────────── */

interface RangeOption {
  key: string;
  label: string;
  shortLabel: string;
}

const RANGE_OPTIONS: RangeOption[] = [
  { key: '5m',  label: '近 5 分钟',  shortLabel: '5m' },
  { key: '30m', label: '近 30 分钟', shortLabel: '30m' },
  { key: '1h',  label: '近 1 小时',  shortLabel: '1h' },
  { key: '3h',  label: '近 3 小时',  shortLabel: '3h' },
  { key: '1d',  label: '近 1 天',    shortLabel: '1d' },
  { key: '7d',  label: '近 7 天',    shortLabel: '7d' },
  { key: '30d', label: '近 30 天',   shortLabel: '30d' },
  { key: 'custom', label: '自定义时间', shortLabel: '自定义' },
];

const CUSTOM_RANGE_MAX_DAYS = 35;
const MS_PER_DAY = 24 * 60 * 60 * 1000;

/* ──────────────────── Helpers ──────────────────── */

function toTimeMs(value: any): number {
  if (value?.valueOf) return Number(value.valueOf());
  const date = value?.toDate?.() ?? value;
  return new Date(date).getTime();
}

function isCustomRangeTooLong(dates: any): boolean {
  if (!Array.isArray(dates) || dates.length !== 2 || !dates[0] || !dates[1]) return false;
  const [start, end] = dates.map(toTimeMs);
  if (!Number.isFinite(start) || !Number.isFinite(end)) return false;
  return Math.abs(end - start) > CUSTOM_RANGE_MAX_DAYS * MS_PER_DAY;
}

function fmtNum(n: number | undefined | null): string {
  if (n == null) return '0';
  return n.toLocaleString();
}

function fmtRate(rate: number | undefined | null): string {
  if (rate == null) return '0%';
  return `${(rate * 100).toFixed(1)}%`;
}

function fmtLatency(ms: number | undefined | null): string {
  if (ms == null) return '-';
  const minutes = ms / 60000;
  if (minutes < 0.01) return '<0.01min';
  if (minutes < 1) return `${minutes.toFixed(2)}min`;
  return `${minutes.toFixed(1)}min`;
}

function fmtCost(cost: number | undefined | null): string {
  if (cost == null || cost === 0) return '$0';
  if (cost < 0.01) return `$${cost.toFixed(4)}`;
  return `$${cost.toFixed(2)}`;
}

function fmtTokens(n: number | undefined | null): string {
  if (n == null) return '0';
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}K`;
  return String(n);
}

/** API 返回的 ISO 时间统一按 Asia/Shanghai 展示（避免随浏览器本地时区偏移）。 */
function fmtDateTimeShanghai(iso: string | undefined | null): string {
  if (iso == null || iso === '') return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '—';
  return d.toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai' });
}

/* ──────────────────── Component ──────────────────── */

export default defineComponent({
  name: 'DashboardPage',
  setup() {
    const activeTab = ref('overview');
    const rangePreset = ref('1d');
    const customRange = ref<[any, any] | null>(null);
    const overviewLoading = ref(false);
    const trendsLoading = ref(false);
    const sourceDistLoading = ref(false);
    const agentStatsLoading = ref(false);
    const langfuseLoading = ref(false);
    const alertLoading = ref(false);
    const opsLoading = ref(false);

    const canViewQualityRisk = ref(false);
    const permissionLoaded = ref(false);
    const discussUnadoptedModalOpen = ref(false);

    function getQueryParams() {
      if (rangePreset.value === 'custom' && customRange.value) {
        const [s, e] = customRange.value;
        return {
          start: s?.toISOString?.() || s?.format?.('YYYY-MM-DDTHH:mm:ss[Z]') || String(s),
          end: e?.toISOString?.() || e?.format?.('YYYY-MM-DDTHH:mm:ss[Z]') || String(e),
        };
      }
      return { range_preset: rangePreset.value };
    }

    const currentRangeOption = computed(() =>
      RANGE_OPTIONS.find(o => o.key === rangePreset.value) || RANGE_OPTIONS[4],
    );

    const overview = ref<any>(null);
    const trends = ref<any[]>([]);
    const sourceDist = ref<any[]>([]);
    const agentStats = ref<any>(null);
    const alertStats = ref<any>(null);
    const inspectionStats = ref<any>(null);
    const langfuseMetrics = ref<any>(null);

    const alertGroups = ref<{ id: string; name: string }[]>([]);
    const alertServices = ref<string[]>([]);
    const alertGroupId = ref<string | undefined>(undefined);
    const alertServiceName = ref<string | undefined>(undefined);
    const alertFiltersLoading = ref(false);
    let alertFiltersLoaded = false;

    /** 告警规则排行：排序由后端完成，前端只做展示 */
    const ruleSortBy = ref<
      '' | 'analyze_count' | 'unique_tickets' | 'feedback_rate' | 'useful_feedback_rate' | 'adoption_rate' | 'first_adoption_rate' | 'avg_duration_ms'
    >('');
    const ruleSortOrder = ref<'asc' | 'desc'>('desc');
    const ruleRankData = ref<any[]>([]);
    const ruleRankLoading = ref(false);
    let ruleRankSeq = 0;

    /** 巡检任务采纳排行：后端全量排序后返回 Top10 */
    const inspAdoptTaskSortBy = ref<
      '' | 'run_count' | 'adoption_rate' | 'feedback_rate' | 'manual_feedback_rate' | 'first_adoption_rate' | 'scheduled_avg_duration_ms'
    >('');
    const inspAdoptTaskSortOrder = ref<'asc' | 'desc'>('desc');

    const qualityRiskScans = ref<any[]>([]);
    const qualityRiskScansLoading = ref(false);
    const qualityRiskThresholds = ref<any>(null);
    const qualityRiskKpis = ref<any>(null);
    const qualityRiskKpisLoading = ref(false);
    const qualityRiskErrors = ref<any>(null);
    const qualityRiskErrorsLoading = ref(false);

    const qrFilterBy = ref<'created_at' | 'scan_window'>('created_at');
    const qrRangePreset = ref('7d');
    const qrCustomRange = ref<[any, any] | null>(null);

    const modelRoutingSnapshot = ref<any>(null);
    const modelRoutingSummary = ref<any>(null);
    const modelRoutingTimeseries = ref<any>(null);
    const modelRoutingLoading = ref(false);

    function getQrQueryParams() {
      const base: Record<string, any> = { filter_by: qrFilterBy.value };
      if (qrRangePreset.value === 'custom' && qrCustomRange.value) {
        const [s, e] = qrCustomRange.value;
        base.start = s?.toISOString?.() || s?.format?.('YYYY-MM-DDTHH:mm:ss[Z]') || String(s);
        base.end = e?.toISOString?.() || e?.format?.('YYYY-MM-DDTHH:mm:ss[Z]') || String(e);
      } else {
        base.range_preset = qrRangePreset.value;
      }
      return base;
    }

    type QrDiscussMsg = {
      id: string;
      role: 'user' | 'assistant';
      content: string;
      timestamp?: Date;
      traceId?: string;
      isStreaming?: boolean;
      isSystemNotification?: boolean;
      toolCalls?: ToolCall[];
      imageUrls?: string[];
    };
    type QrDiscussSlot = {
      messages: QrDiscussMsg[];
      sessionId: string | null;
      hasHistory: boolean;
      pendingTraceId: string | null;
    };
    const qrDiscussOpen = ref(false);
    const qrDiscussDrawerWidth = ref(700);
    const qrDiscussTicketId = ref('');
    const qrDiscussSlot = ref<QrDiscussSlot>({ messages: [], sessionId: null, hasHistory: false, pendingTraceId: null });
    const qrDiscussHistoryLoading = ref(false);
    const qrDiscussSendLoading = ref(false);
    const qrDiscussInputValue = ref('');
    const qrDiscussImageUrls = ref<string[]>([]);
    const qrDiscussPollTimer = ref<ReturnType<typeof setInterval> | null>(null);
    const qrDiscussBodyRef = ref<HTMLElement | null>(null);
    const qrDiscussUserAtBottom = ref(true);
    const qrExpandedToolCalls = ref(new Set<string>());
    const qrDiscussFeedbackSet = ref(new Set<string>());
    const qrDiscussCopiedId = ref<string | null>(null);
    const qrDiscussFeedbackLoading = ref<string | null>(null);
    const QR_DISCUSS_POLL_MS = 4000;
    const QR_SCROLL_THRESHOLD = 80;

    function stopQrDiscussPolling() {
      if (qrDiscussPollTimer.value) {
        clearInterval(qrDiscussPollTimer.value);
        qrDiscussPollTimer.value = null;
      }
    }

    function onQrDiscussScroll() {
      const el = qrDiscussBodyRef.value;
      if (el) {
        qrDiscussUserAtBottom.value = el.scrollTop + el.clientHeight >= el.scrollHeight - QR_SCROLL_THRESHOLD;
      }
    }

    function scrollQrDiscussBottom(force = false) {
      if (!force && !qrDiscussUserAtBottom.value) return;
      nextTick(() => {
        const el = qrDiscussBodyRef.value;
        if (el) {
          el.scrollTop = el.scrollHeight;
          qrDiscussUserAtBottom.value = true;
        }
      });
    }

    const _mapEventsToToolCalls = (events: StreamEventDTO[]): ToolCall[] =>
      events.map(ev => ({
        id: ev.run_id || `${ev.type}-${Math.random()}`,
        tool: ev.tool || ev.agent || ev.type,
        status: (ev.type === 'tool_end' || ev.type === 'subagent_end') ? 'completed' as const : 'running' as const,
        inputSummary: ev.input_summary,
        parentId: ev.parent_id,
        agent: ev.agent,
        summary: ev.summary,
        isSubagent: ev.type === 'subagent_start' || ev.type === 'subagent_end',
        result: ev.result_preview,
      }));

    const _buildNestedToolCalls = (flat: ToolCall[]): ToolCall[] => {
      const map = new Map<string, ToolCall>();
      const roots: ToolCall[] = [];
      for (const tc of flat) {
        const existing = map.get(tc.id);
        if (existing) {
          Object.assign(existing, tc);
          if (tc.status === 'completed') existing.status = 'completed';
        } else {
          map.set(tc.id, { ...tc, children: [] });
        }
      }
      for (const tc of map.values()) {
        if (tc.parentId && map.has(tc.parentId)) map.get(tc.parentId)!.children!.push(tc);
        else roots.push(tc);
      }
      return roots;
    };

    const _countToolCalls = (toolCalls: ToolCall[]) => {
      let total = 0, completed = 0, runningTool = '';
      let anyRunning = false;
      for (const tc of toolCalls) {
        if (tc.isSubagent && tc.children) {
          for (const child of tc.children) {
            total++;
            if (child.status === 'completed') completed++;
            if (child.status === 'running') { runningTool = child.tool; anyRunning = true; }
          }
        } else if (!tc.isSubagent) {
          total++;
          if (tc.status === 'completed') completed++;
          if (tc.status === 'running') { runningTool = tc.tool; anyRunning = true; }
        }
      }
      return { total, completed, runningTool, anyRunning };
    };

    const _groupToolCalls = (toolCalls: ToolCall[]) => {
      const map = new Map<string, { count: number; status: string }>();
      const leaves: ToolCall[] = [];
      for (const tc of toolCalls) {
        if (tc.isSubagent && tc.children) leaves.push(...tc.children);
        else if (!tc.isSubagent) leaves.push(tc);
      }
      for (const tc of leaves) {
        const ex = map.get(tc.tool);
        if (ex) { ex.count++; if (tc.status === 'running') ex.status = 'running'; }
        else map.set(tc.tool, { count: 1, status: tc.status });
      }
      const groups: { tool: string; count: number; status: string }[] = [];
      map.forEach((info, tool) => groups.push({ tool, ...info }));
      return groups;
    };

    function startQrDiscussPolling(traceId: string) {
      stopQrDiscussPolling();
      qrDiscussPollTimer.value = setInterval(async () => {
        try {
          const res = await ChatResource.getPendingTrace({ params: { traceId }, hideLoading: true });
          const body = res?.data?.body ?? res?.data;
          const trace = body?.trace;
          if (!trace) return;

          const slot = qrDiscussSlot.value;
          const list = slot.messages;
          const lastIdx = list.length - 1;
          const lastMsg = lastIdx >= 0 ? list[lastIdx] : null;

          if (trace.answered && trace.answer != null) {
            stopQrDiscussPolling();
            if (lastMsg && lastMsg.role === 'assistant' && lastMsg.isStreaming) {
              let toolCalls = lastMsg.toolCalls;
              if (trace.events?.length) {
                const flat = _mapEventsToToolCalls(trace.events);
                toolCalls = _buildNestedToolCalls(flat);
                const markDone = (tcs: ToolCall[]) => { tcs.forEach(tc => { tc.status = 'completed'; if (tc.children?.length) markDone(tc.children); }); };
                markDone(toolCalls);
              }
              qrDiscussSlot.value = {
                ...slot,
                messages: [...list.slice(0, lastIdx), { ...lastMsg, content: trace.answer, isStreaming: false, toolCalls }],
                pendingTraceId: null,
              };
              scrollQrDiscussBottom();
            }
            return;
          }

          if (lastMsg && lastMsg.role === 'assistant' && trace.events?.length) {
            const flat = _mapEventsToToolCalls(trace.events);
            const toolCalls = _buildNestedToolCalls(flat);
            qrDiscussSlot.value = {
              ...slot,
              messages: [...list.slice(0, lastIdx), { ...lastMsg, toolCalls }],
            };
            scrollQrDiscussBottom();
          }
        } catch { /* keep polling */ }
      }, QR_DISCUSS_POLL_MS);
    }

    async function openQualityRiskDiscuss(ticketId: string) {
      if (!ticketId) return;
      qrDiscussTicketId.value = ticketId;
      const contentEl = document.querySelector('.ant-layout-content');
      if (contentEl) {
        qrDiscussDrawerWidth.value = Math.round(contentEl.clientWidth * 0.88);
      }
      qrDiscussOpen.value = true;
      qrDiscussSlot.value = { messages: [], sessionId: null, hasHistory: false, pendingTraceId: null };
      qrDiscussInputValue.value = '';
      qrDiscussImageUrls.value = [];
      qrDiscussUserAtBottom.value = true;
      stopQrDiscussPolling();
      qrDiscussHistoryLoading.value = true;
      try {
        const res = await ChatResource.getQualityRiskDiscussHistory({ params: { ticketId } });
        const body = res?.data?.body;
        const raw: any[] = body?.messages || [];
        const hasHistory = Array.isArray(raw) && raw.length > 0;
        let msgs: QrDiscussMsg[] = raw.map((m: any, idx: number) => ({
          id: m.traceId ? `${m.traceId}-${m.role}` : `qr-${idx}-${m.role}`,
          role: m.role,
          content: m.content || '',
          timestamp: m.timestamp ? new Date(m.timestamp) : undefined,
          traceId: m.traceId,
          isStreaming: false,
          isSystemNotification: m.isSystemNotification || false,
          imageUrls: m.imageUrls || undefined,
        }));
        let pendingTraceId: string | null = null;
        if (raw.length > 0) {
          const last = raw[raw.length - 1];
          if (last?.role === 'user' && last?.traceId) {
            pendingTraceId = last.traceId;
            msgs.push({
              id: `${pendingTraceId}-assistant`,
              role: 'assistant',
              content: '',
              timestamp: new Date(),
              traceId: pendingTraceId ?? undefined,
              isStreaming: true,
              toolCalls: [],
            });
          }
        }
        qrDiscussSlot.value = {
          messages: msgs,
          sessionId: hasHistory ? (body?.sessionId || (raw[0]?.session_id ?? null)) : null,
          hasHistory,
          pendingTraceId,
        };
        const nextFb = new Set(qrDiscussFeedbackSet.value);
        (raw as any[]).forEach((m: any) => { if (m.traceId && m.feedback) nextFb.add(m.traceId); });
        qrDiscussFeedbackSet.value = nextFb;
        if (pendingTraceId) startQrDiscussPolling(pendingTraceId);
        scrollQrDiscussBottom(true);
      } catch (e) {
        console.error('quality risk discuss history failed', e);
        qrDiscussSlot.value = { messages: [], sessionId: null, hasHistory: false, pendingTraceId: null };
      } finally {
        qrDiscussHistoryLoading.value = false;
      }
    }

    async function sendQrDiscussMessage() {
      const query = qrDiscussInputValue.value.trim();
      const currentImages = [...qrDiscussImageUrls.value];
      const tid = qrDiscussTicketId.value;
      const slot = qrDiscussSlot.value;
      if (!query && currentImages.length === 0) return;
      if (!tid || qrDiscussSendLoading.value || slot.pendingTraceId) return;
      qrDiscussSendLoading.value = true;
      qrDiscussInputValue.value = '';
      qrDiscussImageUrls.value = [];
      try {
        const sessionIdToSend = slot.hasHistory && slot.sessionId ? slot.sessionId : undefined;
        const payload: Record<string, any> = {
          question: query,
          ticketId: tid,
          source: 'quality_risk_discuss',
          sessionId: sessionIdToSend,
          agentName: 'langfuse-analyst',
        };
        if (currentImages.length > 0) payload.imageUrls = currentImages;
        const sendRes = await ChatResource.sendMessage(payload);
        const body = sendRes?.data?.body;
        if (!body?.traceId || !body?.sessionId) throw new Error('Invalid response');
        qrDiscussSlot.value = {
          messages: [
            ...slot.messages,
            { id: `${body.traceId}-user`, role: 'user', content: query, timestamp: new Date(), traceId: body.traceId, imageUrls: currentImages.length > 0 ? currentImages : undefined },
            { id: `${body.traceId}-asst`, role: 'assistant', content: '', timestamp: new Date(), traceId: body.traceId, isStreaming: true, toolCalls: [] },
          ],
          sessionId: body.sessionId,
          hasHistory: true,
          pendingTraceId: body.traceId,
        };
        startQrDiscussPolling(body.traceId);
        scrollQrDiscussBottom(true);
      } catch (e: any) {
        const status = e?.response?.data?.status;
        message.error(status?.code === 10003 ? '请等待当前对话完成后再发送' : '发送失败，请重试');
        qrDiscussInputValue.value = query;
        qrDiscussImageUrls.value = currentImages;
      } finally {
        qrDiscussSendLoading.value = false;
      }
    }

    async function copyQrDiscussMessage(msgId: string, content: string) {
      try {
        await navigator.clipboard.writeText(content);
        qrDiscussCopiedId.value = msgId;
        setTimeout(() => { if (qrDiscussCopiedId.value === msgId) qrDiscussCopiedId.value = null; }, 1500);
      } catch { message.error('复制失败'); }
    }

    async function submitQrDiscussFeedback(traceId: string) {
      if (qrDiscussFeedbackLoading.value) return;
      const isUseful = qrDiscussFeedbackSet.value.has(traceId);
      qrDiscussFeedbackLoading.value = traceId;
      try {
        await BizResource.submitFeedback({ traceId, feedback: isUseful ? 'none' : 'useful' });
        const next = new Set(qrDiscussFeedbackSet.value);
        if (isUseful) next.delete(traceId); else next.add(traceId);
        qrDiscussFeedbackSet.value = next;
      } catch { message.error('反馈提交失败'); }
      finally { qrDiscussFeedbackLoading.value = null; }
    }

    async function fetchDashboardPermission() {
      try {
        const [user, viewers] = await Promise.all([
          fetchCurrentUser(),
          fetchViewers(),
        ]);
        const employeeNumber = user?.employeeNumber ?? '';
        canViewQualityRisk.value =
          !!employeeNumber && viewers.quality_risk.some((id: string) => (id || '').trim() === employeeNumber);
      } catch {
        canViewQualityRisk.value = false;
      } finally {
        permissionLoaded.value = true;
      }
    }

    async function fetchOverview() {
      overviewLoading.value = true;
      try {
        const { data } = await DashboardResource.getOverview({ params: getQueryParams() });
        overview.value = data?.body;
      } catch (e) { console.error('Failed to fetch overview', e); }
      finally { overviewLoading.value = false; }
    }

    async function fetchTrends() {
      trendsLoading.value = true;
      try {
        const { data } = await DashboardResource.getTrends({ params: getQueryParams() });
        trends.value = data?.body?.data || [];
      } catch (e) { console.error('Failed to fetch trends', e); }
      finally { trendsLoading.value = false; }
    }

    async function fetchSourceDist() {
      sourceDistLoading.value = true;
      try {
        const { data } = await DashboardResource.getSourceDist({ params: getQueryParams() });
        sourceDist.value = data?.body?.data || [];
      } catch (e) { console.error('Failed to fetch source dist', e); }
      finally { sourceDistLoading.value = false; }
    }

    async function fetchAgentStats() {
      agentStatsLoading.value = true;
      try {
        const { data } = await DashboardResource.getAgentStats({ params: getQueryParams() });
        agentStats.value = data?.body;
      } catch (e) { console.error('Failed to fetch agent stats', e); }
      finally { agentStatsLoading.value = false; }
    }

    async function fetchAlertFilters() {
      if (alertFiltersLoaded) return;
      alertFiltersLoading.value = true;
      try {
        const { data } = await DashboardResource.getAlertFilterOptions();
        const body = data?.body || {};
        alertGroups.value = body.groups || [];
        alertServices.value = body.services || [];
        if (alertGroups.value.length > 0 || alertServices.value.length > 0) {
          alertFiltersLoaded = true;
        }
      } catch (e) { console.error('Failed to fetch alert filters', e); }
      finally { alertFiltersLoading.value = false; }
    }

    async function fetchAlertStats() {
      try {
        const params: any = { ...getQueryParams() };
        if (alertGroupId.value) params.group_id = alertGroupId.value;
        if (alertServiceName.value) params.service_name = alertServiceName.value;
        const { data } = await DashboardResource.getAlertStats({ params });
        alertStats.value = data?.body;
      } catch (e) { console.error('Failed to fetch alert stats', e); }
    }

    async function fetchAlertRuleRanking() {
      const seq = ++ruleRankSeq;
      ruleRankLoading.value = true;
      try {
        const params: any = { ...getQueryParams() };
        if (alertGroupId.value) params.group_id = alertGroupId.value;
        if (alertServiceName.value) params.service_name = alertServiceName.value;
        if (ruleSortBy.value) {
          params.sort_by = ruleSortBy.value;
          params.sort_order = ruleSortOrder.value;
        }
        const { data } = await DashboardResource.getAlertRuleRanking({ params });
        if (seq !== ruleRankSeq) return;
        ruleRankData.value = data?.body?.rule_ranking || [];
      } catch (e) { console.error('Failed to fetch alert rule ranking', e); }
      finally { if (seq === ruleRankSeq) ruleRankLoading.value = false; }
    }

    async function fetchInspectionStats() {
      try {
        const params: any = { ...getQueryParams() };
        if (inspAdoptTaskSortBy.value) {
          params.sort_by = inspAdoptTaskSortBy.value;
          params.sort_order = inspAdoptTaskSortOrder.value;
        }
        const { data } = await DashboardResource.getInspectionStats({ params });
        inspectionStats.value = data?.body;
      } catch (e) { console.error('Failed to fetch inspection stats', e); }
    }

    async function fetchLangfuseMetrics() {
      langfuseLoading.value = true;
      try {
        const { data } = await DashboardResource.getLangfuseMetrics({ params: getQueryParams() });
        langfuseMetrics.value = data?.body;
      } catch (e) { console.error('Failed to fetch langfuse metrics', e); }
      finally { langfuseLoading.value = false; }
    }

    async function fetchQualityRiskScans() {
      qualityRiskScansLoading.value = true;
      try {
        const { data } = await QualityRiskResource.getScans({
          params: { ...getQrQueryParams(), skip: 0, limit: 50 },
        });
        qualityRiskScans.value = data?.body?.scans || [];
      } catch (e) {
        console.error('Failed to fetch quality risk scans', e);
        qualityRiskScans.value = [];
      } finally {
        qualityRiskScansLoading.value = false;
      }
    }

    async function fetchQualityRiskThresholds() {
      if (qualityRiskThresholds.value) return;
      try {
        const { data } = await QualityRiskResource.getThresholds();
        qualityRiskThresholds.value = data?.body || null;
      } catch (e) {
        console.error('Failed to fetch quality risk thresholds', e);
      }
    }

    async function fetchQualityRiskKpis() {
      qualityRiskKpisLoading.value = true;
      try {
        const { data } = await QualityRiskResource.getLangfuseKpis({ params: getQueryParams() });
        qualityRiskKpis.value = data?.body || null;
      } catch (e) {
        console.error('Failed to fetch quality risk KPIs', e);
        qualityRiskKpis.value = null;
      } finally {
        qualityRiskKpisLoading.value = false;
      }
    }

    async function fetchQualityRiskErrors() {
      qualityRiskErrorsLoading.value = true;
      try {
        const { data } = await QualityRiskResource.getAgentErrors({ params: getQueryParams() });
        qualityRiskErrors.value = data?.body || null;
      } catch (e) {
        console.error('Failed to fetch quality risk agent errors', e);
        qualityRiskErrors.value = null;
      } finally {
        qualityRiskErrorsLoading.value = false;
      }
    }

    async function fetchModelRouting() {
      modelRoutingLoading.value = true;
      try {
        const [snapResp, summaryResp, tsResp] = await Promise.all([
          ModelRoutingResource.getSnapshot(),
          ModelRoutingResource.getSummary({ params: getQueryParams() }),
          ModelRoutingResource.getTimeseries({ params: getQueryParams() }),
        ]);
        modelRoutingSnapshot.value = snapResp?.data?.body || null;
        modelRoutingSummary.value = summaryResp?.data?.body || null;
        modelRoutingTimeseries.value = tsResp?.data?.body || null;
      } catch (e) {
        console.error('Failed to fetch model routing', e);
        modelRoutingSnapshot.value = null;
        modelRoutingSummary.value = null;
        modelRoutingTimeseries.value = null;
      } finally {
        modelRoutingLoading.value = false;
      }
    }

    const tabLoading = computed(() => {
      if (activeTab.value === 'overview') {
        return overviewLoading.value || trendsLoading.value
          || sourceDistLoading.value || agentStatsLoading.value || langfuseLoading.value;
      }
      if (activeTab.value === 'alert') return alertLoading.value;
      if (activeTab.value === 'quality_risk') {
        return qualityRiskScansLoading.value
          || qualityRiskKpisLoading.value
          || qualityRiskErrorsLoading.value;
      }
      if (activeTab.value === 'model_routing') return modelRoutingLoading.value;
      return opsLoading.value;
    });

    async function loadTabData() {
      switch (activeTab.value) {
        case 'overview':
          fetchOverview();
          fetchTrends();
          fetchSourceDist();
          fetchLangfuseMetrics();
          fetchAgentStats();
          break;
        case 'alert':
          alertLoading.value = true;
          ruleSortBy.value = '';
          ruleSortOrder.value = 'desc';
          Promise.all([fetchAlertFilters(), fetchAlertStats(), fetchAlertRuleRanking()])
            .finally(() => { alertLoading.value = false; });
          break;
        case 'ops':
          opsLoading.value = true;
          fetchInspectionStats()
            .finally(() => { opsLoading.value = false; });
          break;
        case 'quality_risk':
          if (!canViewQualityRisk.value) break;
          fetchQualityRiskScans();
          fetchQualityRiskThresholds();
          fetchQualityRiskKpis();
          fetchQualityRiskErrors();
          break;
        case 'model_routing':
          if (!canViewQualityRisk.value) break;
          fetchModelRouting();
          break;
      }
    }

    watch([activeTab, rangePreset, customRange], () => {
      if (!permissionLoaded.value) return;
      if (rangePreset.value === 'custom' && !customRange.value) return;
      loadTabData();
    });

    watch([qrFilterBy, qrRangePreset, qrCustomRange], () => {
      if (qrRangePreset.value === 'custom' && !qrCustomRange.value) return;
      if (activeTab.value === 'quality_risk' && canViewQualityRisk.value) {
        fetchQualityRiskScans();
      }
    });

    watch([alertGroupId, alertServiceName], () => {
      if (activeTab.value === 'alert') {
        fetchAlertStats();
        fetchAlertRuleRanking();
      }
    });

    onMounted(async () => {
      const urlTab = new URLSearchParams(window.location.search).get('tab');
      if (urlTab && ['overview', 'alert', 'ops', 'quality_risk', 'model_routing'].includes(urlTab)) {
        activeTab.value = urlTab;
      }
      await fetchDashboardPermission();
      if (
        (activeTab.value === 'quality_risk' || activeTab.value === 'model_routing')
        && !canViewQualityRisk.value
      ) {
        activeTab.value = 'overview';
        return;
      }
      loadTabData();
    });
    onUnmounted(() => {
      stopQrDiscussPolling();
    });

    /* ──────────── Chart options ──────────── */

    const COLORS = {
      blue: ['#4e7cf6', '#8daaf9'],
      green: ['#5dba6b', '#8fd69a'],
      orange: ['#f0874a', '#f5aa78'],
      purple: ['#8b6cc7', '#b199db'],
      cyan: ['#36b5b0', '#72cfcc'],
      pink: ['#d6568e', '#e68db3'],
      gold: ['#e8a735', '#f0c76b'],
      grey: ['#9ca3af', '#c4c9d1'],
    };

    function linearGradient(colors: string[], direction: 'vertical' | 'horizontal' = 'vertical', opacity?: number) {
      const isV = direction === 'vertical';
      const c0 = colors[0];
      const c1 = colors[1] || colors[0];
      if (opacity != null) {
        const hex = Math.round(opacity * 255).toString(16).padStart(2, '0');
        return { type: 'linear', x: 0, y: isV ? 1 : 0, x2: isV ? 0 : 1, y2: 0, colorStops: [{ offset: 0, color: `${c1}${hex}` }, { offset: 1, color: `${c0}${hex}` }] };
      }
      return { type: 'linear', x: 0, y: isV ? 1 : 0, x2: isV ? 0 : 1, y2: 0, colorStops: [{ offset: 0, color: c1 }, { offset: 1, color: c0 }] };
    }

    const TOOLTIP_BASE = {
      backgroundColor: 'rgba(255,255,255,0.96)',
      borderColor: '#e8e8e8',
      borderWidth: 1,
      textStyle: { color: '#333', fontSize: 13 },
      padding: [10, 14],
    };

    const trendChartOption = computed(() => {
      const labelMap: Record<string, { times: string[]; counts: number[] }> = {};
      const palette = [COLORS.blue, COLORS.purple, COLORS.cyan, COLORS.orange, COLORS.green, COLORS.pink];
      for (const p of trends.value) {
        const label = p.source_label || p.source || '未知';
        if (!labelMap[label]) labelMap[label] = { times: [], counts: [] };
        labelMap[label].times.push(
          new Date(p.time_bucket).toLocaleString('zh-CN', {
            hour: '2-digit', minute: '2-digit', month: '2-digit', day: '2-digit',
          }),
        );
        labelMap[label].counts.push(p.request_count);
      }
      const series = Object.entries(labelMap).map(([name, d], i) => {
        const c = palette[i % palette.length];
        return {
          name,
          type: 'line' as const,
          smooth: true,
          data: d.counts,
          showSymbol: false,
          lineStyle: { width: 2.5 },
          areaStyle: { color: linearGradient([`${c[0]}25`, `${c[0]}05`]) },
          itemStyle: { color: c[0] },
          emphasis: { lineStyle: { width: 3.5 }, focus: 'series' as const },
        };
      });
      const xData = series.length > 0 ? labelMap[Object.keys(labelMap)[0]].times : [];
      return {
        tooltip: { ...TOOLTIP_BASE, trigger: 'axis' as const },
        legend: { bottom: 0, icon: 'roundRect', itemWidth: 14, itemHeight: 8, textStyle: { fontSize: 12 } },
        grid: { left: '3%', right: '4%', bottom: '14%', top: '8%', containLabel: true },
        xAxis: { type: 'category' as const, data: xData, boundaryGap: false, axisLine: { lineStyle: { color: '#e8e8e8' } }, axisLabel: { color: '#8c8c8c', fontSize: 11 } },
        yAxis: { type: 'value' as const, minInterval: 1, splitLine: { lineStyle: { color: '#f5f5f5', type: 'dashed' as const } }, axisLabel: { color: '#8c8c8c', fontSize: 11 } },
        series,
      };
    });

    const sourceDistChartOption = computed(() => {
      const palette = [COLORS.blue[0], COLORS.purple[0], COLORS.cyan[0], COLORS.orange[0], COLORS.green[0], COLORS.pink[0], COLORS.gold[0], '#5b7cc4'];
      const mergedByLabel = new Map<string, number>();
      for (const d of sourceDist.value) {
        const name = d.source_label || d.source || '未知';
        mergedByLabel.set(name, (mergedByLabel.get(name) ?? 0) + (d.count ?? 0));
      }
      const data = [...mergedByLabel.entries()]
        .sort((a, b) => b[1] - a[1])
        .map(([name, value], i) => ({
          name,
          value,
          itemStyle: { color: palette[i % palette.length] },
        }));
      return {
        tooltip: { ...TOOLTIP_BASE, trigger: 'item' as const, formatter: (p: any) => `<b>${p.name}</b><br/>${p.value} 次 (${p.percent}%)` },
        legend: { bottom: 0, icon: 'circle', itemWidth: 10, textStyle: { fontSize: 12 } },
        series: [{
          type: 'pie' as const,
          radius: ['42%', '72%'],
          center: ['50%', '46%'],
          avoidLabelOverlap: true,
          itemStyle: { borderRadius: 8, borderColor: '#fff', borderWidth: 3 },
          label: { show: true, formatter: '{b}: {c}', fontSize: 12, color: '#595959' },
          labelLine: { length: 12, length2: 16 },
          emphasis: { scaleSize: 8, label: { fontSize: 14, fontWeight: 'bold' as const } },
          data,
        }],
      };
    });

    const agentRankChartOption = computed(() => {
      const ranking = agentStats.value?.agent_ranking || [];
      const reversed = [...ranking].reverse();
      const names = reversed.map((r: any) => r.agent_name);
      const counts = reversed.map((r: any) => r.request_count);
      const meta = reversed.map((r: any) => ({
        users: r.unique_users ?? 0,
        duration: r.avg_duration_ms,
        rate: r.feedback_rate ?? 0,
      }));
      const maxVal = Math.max(...counts, 1);
      return {
        tooltip: {
          ...TOOLTIP_BASE,
          trigger: 'axis' as const,
          formatter: (params: any) => {
            const idx = params?.[0]?.dataIndex;
            if (idx == null) return '';
            const m = meta[idx];
            let html = `<b style="font-size:14px">${names[idx]}</b><br/><span style="color:${COLORS.blue[0]}">●</span> 调用 <b>${counts[idx]}</b> 次 / ${m.users} 用户`;
            if (m.duration != null) html += `<br/><span style="color:${COLORS.cyan[0]}">●</span> 平均耗时 ${fmtLatency(m.duration)}`;
            if (m.rate > 0) html += `<br/><span style="color:${COLORS.green[0]}">●</span> 反馈率 ${fmtRate(m.rate)}`;
            return html;
          },
        },
        grid: { left: '3%', right: '10%', bottom: '3%', top: '4%', containLabel: true },
        xAxis: { type: 'value' as const, splitLine: { lineStyle: { color: '#f5f5f5', type: 'dashed' as const } }, axisLabel: { color: '#8c8c8c' } },
        yAxis: { type: 'category' as const, data: names, axisLine: { show: false }, axisTick: { show: false }, axisLabel: { color: '#595959', fontSize: 12 } },
        series: [{
          type: 'bar' as const,
          barMaxWidth: 24,
          data: counts.map((v: number) => ({
            value: v,
            itemStyle: {
              borderRadius: [0, 6, 6, 0],
              color: linearGradient(COLORS.blue, 'horizontal', 0.75),
              shadowColor: `${COLORS.blue[0]}15`,
              shadowBlur: 4,
              shadowOffsetX: 2,
            },
            label: { show: true, position: 'right' as const, color: '#8c8c8c', fontSize: 11, formatter: `${v}` },
          })),
          backgroundStyle: { color: '#f7f8fa', borderRadius: [0, 6, 6, 0] },
          showBackground: true,
        }],
      };
    });

    const modelDistChartOption = computed(() => {
      const dist = langfuseMetrics.value?.model_distribution || [];
      const palette = [COLORS.purple[0], COLORS.blue[0], COLORS.cyan[0], COLORS.green[0], COLORS.gold[0], COLORS.pink[0], COLORS.orange[0]];
      const data = dist.map((d: any, i: number) => ({ name: d.model, value: d.tokens, itemStyle: { color: palette[i % palette.length] } }));
      return {
        tooltip: { ...TOOLTIP_BASE, trigger: 'item' as const, formatter: (p: any) => `<b>${p.name}</b><br/>${fmtTokens(p.value)} tokens (${p.percent}%)` },
        legend: { bottom: 0, type: 'scroll' as const, icon: 'circle', itemWidth: 10, textStyle: { fontSize: 12 } },
        series: [{
          type: 'pie' as const,
          radius: ['42%', '72%'],
          center: ['50%', '46%'],
          itemStyle: { borderRadius: 8, borderColor: '#fff', borderWidth: 3 },
          label: { show: true, formatter: '{b}: {d}%', fontSize: 12, color: '#595959' },
          labelLine: { length: 12, length2: 16 },
          emphasis: { scaleSize: 8, label: { fontSize: 14, fontWeight: 'bold' as const } },
          data,
        }],
      };
    });

    const alertTrendChartOption = computed(() => {
      const trendData = alertStats.value?.trend || [];
      const times: string[] = [];
      const analyzeData: number[] = [];
      const discussData: number[] = [];

      for (const p of trendData) {
        times.push(
          new Date(p.time_bucket).toLocaleString('zh-CN', {
            hour: '2-digit', minute: '2-digit', month: '2-digit', day: '2-digit',
          }),
        );
        analyzeData.push(p.analyze_count || 0);
        discussData.push(p.discuss_count || 0);
      }
      const seriesCfg = [
        { name: '首次分析', data: analyzeData, color: COLORS.blue },
        { name: '讨论', data: discussData, color: COLORS.cyan },
      ];
      return {
        tooltip: { ...TOOLTIP_BASE, trigger: 'axis' as const },
        legend: { bottom: 0, icon: 'roundRect', itemWidth: 14, itemHeight: 8, textStyle: { fontSize: 12 } },
        grid: { left: '3%', right: '4%', bottom: '14%', top: '8%', containLabel: true },
        xAxis: { type: 'category' as const, data: times, boundaryGap: false, axisLine: { lineStyle: { color: '#e8e8e8' } }, axisLabel: { color: '#8c8c8c', fontSize: 11 } },
        yAxis: { type: 'value' as const, minInterval: 1, splitLine: { lineStyle: { color: '#f5f5f5', type: 'dashed' as const } }, axisLabel: { color: '#8c8c8c', fontSize: 11 } },
        series: seriesCfg.map(s => ({
          name: s.name,
          type: 'line' as const,
          smooth: true,
          showSymbol: false,
          lineStyle: { width: 2.5 },
          data: s.data,
          itemStyle: { color: s.color[0] },
          areaStyle: { color: linearGradient([`${s.color[0]}22`, `${s.color[0]}05`]) },
          emphasis: { lineStyle: { width: 3.5 }, focus: 'series' as const },
        })),
      };
    });

    const alertAgentChartOption = computed(() => {
      const ranking = alertStats.value?.agent_ranking || [];
      const reversed = [...ranking].reverse();
      const names = reversed.map((r: any) => r.agent_name);
      const counts = reversed.map((r: any) => r.analyze_count);
      const durations = reversed.map((r: any) => r.avg_duration_ms);
      return {
        tooltip: {
          ...TOOLTIP_BASE,
          trigger: 'axis' as const,
          formatter: (params: any) => {
            const idx = params?.[0]?.dataIndex;
            if (idx == null) return '';
            const dur = durations[idx];
            let html = `<b style="font-size:14px">${names[idx]}</b><br/><span style="color:${COLORS.purple[0]}">●</span> 分析 <b>${counts[idx]}</b> 次`;
            if (dur != null) html += `<br/><span style="color:${COLORS.cyan[0]}">●</span> 平均耗时 ${fmtLatency(dur)}`;
            return html;
          },
        },
        grid: { left: '3%', right: '10%', bottom: '3%', top: '4%', containLabel: true },
        xAxis: { type: 'value' as const, splitLine: { lineStyle: { color: '#f5f5f5', type: 'dashed' as const } }, axisLabel: { color: '#8c8c8c' } },
        yAxis: { type: 'category' as const, data: names, axisLine: { show: false }, axisTick: { show: false }, axisLabel: { color: '#595959', fontSize: 12 } },
        series: [{
          type: 'bar' as const,
          barMaxWidth: 24,
          showBackground: true,
          backgroundStyle: { color: '#f7f8fa', borderRadius: [0, 6, 6, 0] },
          data: counts.map((v: number) => ({
            value: v,
            itemStyle: {
              borderRadius: [0, 6, 6, 0],
              color: linearGradient(COLORS.purple, 'horizontal', 0.75),
              shadowColor: `${COLORS.purple[0]}15`,
              shadowBlur: 4,
              shadowOffsetX: 2,
            },
            label: { show: true, position: 'right' as const, color: '#8c8c8c', fontSize: 11, formatter: `${v}` },
          })),
        }],
      };
    });

    /** 告警规则排行：排序由后端完成，前端直接展示 */
    const ruleRankTableRows = computed(() => ruleRankData.value);

    const alertAppFeedbackChartOption = computed(() => {
      const ranking = alertStats.value?.app_feedback_ranking || [];
      if (ranking.length === 0) return null;
      const reversed = [...ranking].reverse();
      const names = reversed.map((r: any) => r.app_name);
      return {
        tooltip: {
          ...TOOLTIP_BASE,
          trigger: 'axis' as const,
          formatter: (params: any) => {
            const idx = params?.[0]?.dataIndex;
            if (idx == null) return '';
            const item = reversed[idx];
            return `<b style="font-size:14px">${item.app_name}</b><br/>`
              + `<span style="color:${COLORS.green[0]}">●</span> 反馈有用 <b>${item.useful}</b><br/>`
              + `<span style="color:${COLORS.blue[0]}">●</span> 总反馈数 <b>${item.feedback}</b><br/>`
              + `总报告 ${item.total} · 反馈率 <b>${fmtRate(item.feedback_rate)}</b> · 有用率 <b>${fmtRate(item.useful_rate)}</b>`;
          },
        },
        legend: { bottom: 0, icon: 'roundRect', itemWidth: 14, itemHeight: 8, textStyle: { fontSize: 12 } },
        grid: { left: '3%', right: '10%', bottom: '14%', top: '4%', containLabel: true },
        xAxis: { type: 'value' as const, splitLine: { lineStyle: { color: '#f5f5f5', type: 'dashed' as const } }, axisLabel: { color: '#8c8c8c' } },
        yAxis: { type: 'category' as const, data: names, axisLine: { show: false }, axisTick: { show: false }, axisLabel: { color: '#595959', fontSize: 12 } },
        series: [
          {
            name: '反馈有用', type: 'bar' as const, stack: 'feedback', barMaxWidth: 22,
            showBackground: true,
            backgroundStyle: { color: '#f7f8fa', borderRadius: [0, 6, 6, 0] },
            itemStyle: { color: COLORS.green[0] },
            data: reversed.map((r: any) => ({
              value: r.useful,
              itemStyle: { color: linearGradient(COLORS.green, 'horizontal', 0.75) },
            })),
          },
          {
            name: '总反馈数', type: 'bar' as const, stack: 'feedback', barMaxWidth: 22,
            itemStyle: { color: COLORS.blue[0] },
            data: reversed.map((r: any) => ({
              value: r.feedback - r.useful,
              itemStyle: {
                borderRadius: [0, 6, 6, 0],
                color: linearGradient(COLORS.blue, 'horizontal', 0.75),
              },
              label: { show: true, position: 'right' as const, color: '#8c8c8c', fontSize: 11, formatter: `${r.feedback}` },
            })),
          },
        ],
      };
    });

    const reportDistChartOption = computed(() => {
      const dist = alertStats.value?.metrics?.report_update_stats?.distribution || [];
      if (dist.length === 0) return null;
      const barColors = [COLORS.green, COLORS.blue, COLORS.gold];
      return {
        tooltip: { ...TOOLTIP_BASE, trigger: 'axis' as const },
        grid: { left: '3%', right: '4%', bottom: '3%', top: '12%', containLabel: true },
        xAxis: { type: 'category' as const, data: dist.map((d: any) => d.label), axisLine: { lineStyle: { color: '#e8e8e8' } }, axisLabel: { color: '#595959', fontSize: 12 } },
        yAxis: { type: 'value' as const, minInterval: 1, splitLine: { lineStyle: { color: '#f5f5f5', type: 'dashed' as const } }, axisLabel: { color: '#8c8c8c' } },
        series: [{
          type: 'bar' as const,
          barMaxWidth: 48,
          data: dist.map((d: any, i: number) => {
            const c = barColors[i % barColors.length];
            return {
              value: d.count,
              itemStyle: {
                borderRadius: [8, 8, 2, 2],
                color: linearGradient(c),
                shadowColor: `${c[0]}30`,
                shadowBlur: 8,
                shadowOffsetY: 3,
              },
              label: { show: true, position: 'top' as const, color: c[0], fontWeight: 'bold' as const, fontSize: 13, formatter: `${d.count}` },
            };
          }),
        }],
      };
    });


    /* ──────────── Render: time selector ──────────── */

    function renderTimeSelector() {
      const menu = (
        <Menu
          onClick={({ key }: any) => { rangePreset.value = key; }}
          selectedKeys={[rangePreset.value]}
        >
          {RANGE_OPTIONS.map(opt => (
            <Menu.Item key={opt.key}>
              <Space>
                <span style={{
                  display: 'inline-block',
                  width: '36px',
                  fontWeight: 600,
                  color: COLORS.blue[0],
                  fontSize: '12px',
                  textAlign: 'center' as const,
                  backgroundColor: `${COLORS.blue[0]}12`,
                  borderRadius: '4px',
                  padding: '1px 4px',
                }}>
                  {opt.shortLabel}
                </span>
                <span>{opt.label}</span>
              </Space>
            </Menu.Item>
          ))}
        </Menu>
      );

      return (
        <Space>
          <Dropdown overlay={menu} trigger={['click']}>
            <Button size="small" style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
              <ClockCircleOutlined />
              <span style={{
                fontWeight: 600,
                color: COLORS.blue[0],
                fontSize: '12px',
                backgroundColor: `${COLORS.blue[0]}12`,
                borderRadius: '4px',
                padding: '1px 6px',
              }}>
                {currentRangeOption.value.shortLabel}
              </span>
              <span style={{ color: '#666' }}>{currentRangeOption.value.label}</span>
              <DownOutlined style={{ fontSize: '10px', color: '#999' }} />
            </Button>
          </Dropdown>
          {rangePreset.value === 'custom' && (
            <DatePicker.RangePicker
              value={customRange.value ?? undefined}
              onChange={(dates: any) => {
                if (isCustomRangeTooLong(dates)) {
                  message.warning(`自定义时间范围不能超过 ${CUSTOM_RANGE_MAX_DAYS} 天`);
                  return;
                }
                customRange.value = dates;
              }}
              showTime
              size="small"
              format="YYYY-MM-DD HH:mm"
            />
          )}
        </Space>
      );
    }

    /* ──────────── Render: metric card ──────────── */

    function renderMetricCard(label: string, value: string, color: string, subtitle?: string | any) {
      return (
        <Card style={S.statCard} bodyStyle={{ padding: '16px 20px' }}>
          <div style={S.metricLabel}>{label}</div>
          <div style={{ ...S.metricValue, color }}>{value}</div>
          <div style={{ fontSize: '12px', color: '#bbb', marginTop: '4px', minHeight: '18px' }}>{subtitle || ''}</div>
        </Card>
      );
    }

    /* ──────────── Render: overview tab ──────────── */

    function renderOverviewTab() {
      const o = overview.value;
      const lf = langfuseMetrics.value;

      return (
        <div>
          {/* Row 1+2: 核心指标 + 系统状态 — 依赖 overview 接口 */}
          <Spin spinning={overviewLoading.value}>
            <Row gutter={[16, 16]}>
              <Col xs={12} sm={8} lg={4}>
                {renderMetricCard('请求总量', o ? fmtNum(o.total_requests) : '-', COLORS.blue[0])}
              </Col>
              <Col xs={12} sm={8} lg={4}>
                {renderMetricCard('活跃用户', o ? fmtNum(o.unique_users) : '-', COLORS.green[0])}
              </Col>
              <Col xs={12} sm={8} lg={4}>
                {renderMetricCard('反馈率', o ? fmtRate(o.feedback_rate) : '-', COLORS.gold[0],
                  o ? `${fmtNum(o.feedback_useful)} 条有用反馈` : undefined)}
              </Col>
              <Col xs={12} sm={8} lg={4}>
                {renderMetricCard('平均响应耗时', o ? fmtLatency(o.avg_latency_ms) : '-', COLORS.purple[0])}
              </Col>
              <Col xs={12} sm={8} lg={4}>
                {renderMetricCard('Token 消耗', o ? fmtTokens(o.total_tokens) : '-', COLORS.cyan[0])}
              </Col>
              <Col xs={12} sm={8} lg={4}>
                {renderMetricCard('LLM 费用', o ? fmtCost(o.total_cost) : '-', COLORS.pink[0])}
              </Col>
            </Row>
          </Spin>




          {/* Row 3: 请求量趋势 — 依赖 trends 接口 */}
          <Spin spinning={trendsLoading.value}>
            <Card title="请求量趋势" style={S.chartCard} bodyStyle={{ padding: '12px' }}>
              {trends.value.length > 0
                ? <VChart option={trendChartOption.value} style={S.chartContainer} autoresize />
                : <div style={S.emptyWrap}><Empty description={trendsLoading.value ? '' : '暂无趋势数据'} /></div>
              }
            </Card>
          </Spin>

          {/* Row 4: 来源分布 + 模型分布 */}
          <Row gutter={16}>
            <Col xs={24} lg={12}>
              <Spin spinning={sourceDistLoading.value}>
                <Card title="请求来源分布" style={S.chartCard} bodyStyle={{ padding: '12px' }}>
                  {sourceDist.value.length > 0
                    ? <VChart option={sourceDistChartOption.value} style={S.chartContainer} autoresize />
                    : <div style={S.emptyWrap}><Empty description={sourceDistLoading.value ? '' : '暂无分布数据'} /></div>
                  }
                </Card>
              </Spin>
            </Col>
            <Col xs={24} lg={12}>
              <Spin spinning={langfuseLoading.value}>
                {lf && lf.enabled && (lf.model_distribution?.length > 0) ? (
                  <Card title="模型使用分布（按 Token）" style={S.chartCard} bodyStyle={{ padding: '12px' }}>
                    <VChart option={modelDistChartOption.value} style={S.chartContainer} autoresize />
                  </Card>
                ) : (
                  <Card title="模型使用分布（按 Token）" style={S.chartCard} bodyStyle={{ padding: '12px' }}>
                    <div style={S.emptyWrap}>
                      <Empty description={langfuseLoading.value ? '' : (lf && !lf.enabled ? 'Langfuse 未启用' : '暂无模型数据')} />
                    </div>
                  </Card>
                )}
              </Spin>
            </Col>
          </Row>

          {/* Row 5: Agent 调用排行 + 用户活跃排行 */}
          <div style={S.sectionTitle}>Agent 与用户</div>
          <Spin spinning={agentStatsLoading.value}>
            <Row gutter={16}>
              <Col xs={24} lg={14}>
                <Card title="Agent 调用排行" style={{ ...S.chartCard, marginTop: 0 }} bodyStyle={{ padding: '12px' }}>
                  {agentStats.value?.agent_ranking?.length > 0
                    ? <VChart option={agentRankChartOption.value} style={S.chartContainer} autoresize />
                    : <div style={S.emptyWrap}><Empty description={agentStatsLoading.value ? '' : '暂无 Agent 数据'} /></div>
                  }
                </Card>
              </Col>
              <Col xs={24} lg={10}>
                <Card title="用户活跃排行" style={{ ...S.chartCard, marginTop: 0 }}>
                  <div style={S.rankList}>
                    {(agentStats.value?.user_ranking || []).map((u: any, i: number) => (
                      <div style={S.rankItem}>
                        <span>
                          <span style={{
                            ...S.rankIndex,
                            backgroundColor: i < 3 ? COLORS.blue[1] : '#f0f0f0',
                            color: i < 3 ? '#fff' : '#666',
                          }}>{i + 1}</span>
                          {u.user_id}
                        </span>
                        <Tag color="blue">{u.request_count} 次</Tag>
                      </div>
                    ))}
                    {!agentStatsLoading.value && (!agentStats.value?.user_ranking || agentStats.value.user_ranking.length === 0) && (
                      <div style={S.emptyWrap}><Empty description="暂无用户数据" /></div>
                    )}
                  </div>
                </Card>
              </Col>
            </Row>
          </Spin>
        </div>
      );
    }

    /* ──────────── Render: alert tab ──────────── */

    function filterOption(input: string, opt: unknown) {
      const o = opt as { label?: string; value?: string | number | null } | undefined;
      const label = (o?.label ?? '').toString().toLowerCase();
      const value = (o?.value ?? '').toString().toLowerCase();
      const kw = input.trim().toLowerCase();
      return !kw || label.includes(kw) || value.includes(kw);
    }

    function renderAlertFilters() {
      return (
        <Card
          bodyStyle={{ padding: '12px 16px' }}
          style={{ marginBottom: '16px', borderRadius: '8px' }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: '16px', flexWrap: 'wrap' as const }}>
            <span style={{ color: '#8c8c8c', fontSize: '13px', display: 'flex', alignItems: 'center', gap: '4px', flexShrink: 0 }}>
              <FilterOutlined />
              筛选
            </span>
            <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
              <span style={{ fontSize: '13px', color: '#595959', whiteSpace: 'nowrap' as const }}>值班组</span>
              <Select
                value={alertGroupId.value}
                onChange={(val: any) => { alertGroupId.value = val ?? undefined; }}
                placeholder="全部值班组"
                allowClear
                showSearch
                filterOption={filterOption}
                style={{ minWidth: '220px' }}
                size="small"
                loading={alertFiltersLoading.value}
                options={alertGroups.value.map((g) => ({ label: g.name, value: g.id }))}
              />
            </div>
            <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
              <span style={{ fontSize: '13px', color: '#595959', whiteSpace: 'nowrap' as const }}>应用</span>
              <Select
                value={alertServiceName.value}
                onChange={(val: any) => { alertServiceName.value = val ?? undefined; }}
                placeholder="全部应用"
                allowClear
                showSearch
                filterOption={filterOption}
                style={{ minWidth: '220px' }}
                size="small"
                loading={alertFiltersLoading.value}
                options={alertServices.value.map((s) => ({ label: s, value: s }))}
              />
            </div>
          </div>
        </Card>
      );
    }

    function renderAlertTab() {
      const body = alertStats.value;
      const m = body?.metrics;
      return (
        <div>
          {renderAlertFilters()}

          {!m ? (
            <div style={S.emptyWrap}><Empty description="暂无数据" /></div>
          ) : (
            <>
              {/* Row 1: 核心指标 */}
              <Row gutter={[16, 16]}>
                <Col xs={12} sm={8} lg={4}>
                  {renderMetricCard('分析总量', fmtNum(m.total_analyses), COLORS.blue[0])}
                </Col>
                <Col xs={12} sm={8} lg={4}>
                  {renderMetricCard('处理 Ticket', fmtNum(m.unique_tickets), COLORS.green[0])}
                </Col>
                <Col xs={12} sm={8} lg={4}>
                  {renderMetricCard('平均报告更新',
                    m.report_update_stats ? `${m.report_update_stats.avg_reports}` : '-',
                    COLORS.purple[0],
                    m.report_update_stats ? `最多 ${m.report_update_stats.max_reports} 次` : undefined,
                  )}
                </Col>
                <Col xs={12} sm={8} lg={4}>
                  {renderMetricCard('讨论次数', fmtNum(m.discuss_count), COLORS.cyan[0])}
                </Col>
                <Col xs={12} sm={8} lg={4}>
                  {renderMetricCard('平均分析耗时', fmtLatency(m.avg_duration_ms), COLORS.pink[0])}
                </Col>
                <Col xs={12} sm={8} lg={4}>
                  <div
                    style={{ cursor: (body?.discussed_unadopted_details?.length || 0) > 0 ? 'pointer' : 'default' }}
                    onClick={() => {
                      if ((body?.discussed_unadopted_details?.length || 0) > 0) discussUnadoptedModalOpen.value = true;
                    }}
                  >
                    {renderMetricCard(
                      '讨论未反馈',
                      fmtNum(m.discussed_unadopted_count || 0),
                      COLORS.orange[0],
                      (body?.discussed_unadopted_details?.length || 0) > 0 ? '点击查看明细' : undefined,
                    )}
                  </div>
                </Col>
              </Row>

              {/* Row 2: 报告反馈漏斗（数据源：MongoDB reports.report_feedback） */}
              {(() => {
                const fb = body?.report_feedback;
                if (!fb || fb.total_reports === 0) return null;
                const totalReports = fb.total_reports;
                const adoptedReports = fb.adopted_reports;
                const adoptionRate = fb.adoption_rate;
                const notAdopted = totalReports - adoptedReports;

                const feedbackReports = fb.feedback_reports ?? 0;
                const feedbackRate = fb.feedback_rate ?? 0;

                const funnelSteps = [
                  {
                    label: '产出报告',
                    value: totalReports,
                    color: COLORS.purple,
                    width: '100%',
                  },
                  {
                    label: '总反馈数',
                    value: feedbackReports,
                    color: COLORS.blue,
                    width: feedbackReports === 0 ? '1%' : (totalReports > 0 ? `${Math.min(100, Math.max(15, Math.round((feedbackReports / totalReports) * 100)))}%` : '40%'),
                    rate: fmtRate(feedbackRate),
                    rateLabel: '反馈率',
                  },
                  {
                    label: '反馈有用',
                    value: adoptedReports,
                    color: COLORS.green,
                    width: adoptedReports === 0 ? '1%' : (totalReports > 0 ? `${Math.min(100, Math.max(15, Math.round((adoptedReports / totalReports) * 100)))}%` : '40%'),
                    rate: fmtRate(adoptionRate),
                    rateLabel: '有用率',
                  },
                ];

                return (
                  <>
                    <div style={S.sectionTitle}>报告反馈分析</div>
                    <Row gutter={16} style={{ display: 'flex', alignItems: 'stretch' as const }}>
                      <Col xs={24} lg={14} style={{ display: 'flex' }}>
                        <Card style={{ ...S.chartCard, marginTop: 0, flex: 1 }} bodyStyle={{ padding: '24px' }}>
                          <div style={{ display: 'flex', flexDirection: 'column' as const, gap: '4px' }}>
                            {funnelSteps.map((step, i) => (
                              <div key={step.label}>
                                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: '6px' }}>
                                  <span style={{ fontSize: '13px', color: '#595959', fontWeight: 500 }}>{step.label}</span>
                                  <span style={{ display: 'flex', alignItems: 'baseline', gap: '8px' }}>
                                    <span style={{ fontSize: '22px', fontWeight: 600, color: step.color[0] }}>{fmtNum(step.value)}</span>
                                    {step.rate && (
                                      <span style={{ fontSize: '12px', color: '#8c8c8c' }}>
                                        {step.rateLabel} <span style={{ color: step.color[0], fontWeight: 600 }}>{step.rate}</span>
                                      </span>
                                    )}
                                  </span>
                                </div>
                                <div style={{ width: step.width, height: '28px', borderRadius: '6px', background: `linear-gradient(90deg, ${step.color[1]}, ${step.color[0]})`, opacity: 0.6, transition: 'width 0.6s ease' }} />
                                {i < funnelSteps.length - 1 && (
                                  <div style={{ width: '1px', height: '8px', backgroundColor: '#e8e8e8', marginLeft: '16px' }} />
                                )}
                              </div>
                            ))}
                          </div>
                          {/* 按版本有用分布 */}
                          {(() => {
                            const byVersion = (fb.by_version || []).filter((v: any) => v.version > 0);
                            if (byVersion.length === 0) return null;
                            const vPalette = [COLORS.green, COLORS.blue, COLORS.purple, COLORS.cyan];
                            return (
                              <div style={{ display: 'flex', gap: '12px', marginTop: '16px', paddingTop: '12px', borderTop: '1px solid #f0f0f0', flexWrap: 'wrap' as const }}>
                                {byVersion.map((v: any, i: number) => {
                                  const c = vPalette[i % vPalette.length];
                                  const sh = typeof v.adopt_share === 'number' ? v.adopt_share : 0;
                                  return (
                                    <div key={v.version} style={{
                                      flex: '1 1 0', minWidth: '120px',
                                      padding: '10px 14px', borderRadius: '8px',
                                      background: `linear-gradient(135deg, ${c[0]}08, ${c[1]}12)`,
                                      border: `1px solid ${c[0]}20`,
                                    }}>
                                      <div style={{ display: 'flex', alignItems: 'center', gap: '6px', marginBottom: '6px' }}>
                                        <span style={{
                                          display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
                                          width: '20px', height: '20px', borderRadius: '5px',
                                          background: `linear-gradient(135deg, ${c[0]}, ${c[1]})`,
                                          color: '#fff', fontSize: '11px', fontWeight: 700,
                                        }}>{v.version}</span>
                                        <span style={{ fontSize: '12px', color: '#595959' }}>{v.label || `第 ${v.version} 版`}</span>
                                      </div>
                                      <div style={{ fontSize: '18px', fontWeight: 600, color: c[0] }}>
                                        {fmtNum(v.count)}
                                        <span style={{ fontSize: '12px', fontWeight: 400, color: '#8c8c8c', marginLeft: '4px' }}>条报告</span>
                                      </div>
                                      <div style={{ position: 'relative' as const, height: '6px', borderRadius: '3px', backgroundColor: `${c[0]}15`, marginTop: '6px' }}>
                                        <div style={{
                                          height: '100%', borderRadius: '3px',
                                          width: `${Math.min(100, Math.max(4, Math.round(sh * 100)))}%`,
                                          background: `linear-gradient(90deg, ${c[1]}, ${c[0]})`,
                                          opacity: 0.7, transition: 'width 0.6s ease',
                                        }} />
                                      </div>
                                      <div style={{ fontSize: '11px', color: '#8c8c8c', marginTop: '4px', textAlign: 'right' as const }}>
                                        占比 <b style={{ color: c[0] }}>{fmtRate(sh)}</b>
                                      </div>
                                    </div>
                                  );
                                })}
                              </div>
                            );
                          })()}
                          <div style={{ display: 'flex', gap: '24px', marginTop: '12px', paddingTop: '10px', borderTop: '1px solid #f0f0f0', fontSize: '12px', color: '#8c8c8c' }}>
                            <span>
                              有用率 = 反馈有用 / 产出 =
                              <b style={{ color: COLORS.green[0] }}> {fmtNum(adoptedReports)}</b> /
                              <b style={{ color: COLORS.purple[0] }}> {fmtNum(totalReports)}</b> =
                              <b style={{ color: COLORS.green[0] }}> {fmtRate(adoptionRate)}</b>
                            </span>
                            <span>占比 = 该版本有用数 / 总有用数</span>
                          </div>
                        </Card>
                      </Col>
                      <Col xs={24} lg={10} style={{ display: 'flex' }}>
                        <Card style={{ ...S.chartCard, marginTop: 0, flex: 1, display: 'flex', flexDirection: 'column' as const }} bodyStyle={{ padding: '0', flex: 1, display: 'flex', flexDirection: 'column' as const }}>
                          {[
                            { label: '去重 ticket 反馈有用', value: fmtNum(fb.adopted_ticket_count), color: COLORS.green },
                            { label: '产出未反馈有用', value: fmtNum(notAdopted), color: COLORS.orange },
                            { label: '时间窗内总产出', value: fmtNum(totalReports), color: COLORS.purple },
                            { label: '时间窗内反馈有用', value: fmtNum(adoptedReports), color: COLORS.blue },
                          ].map((item, i) => (
                            <div key={item.label} style={{
                              flex: 1, display: 'flex', alignItems: 'center', justifyContent: 'space-between',
                              padding: '0 20px',
                              borderBottom: i < 3 ? '1px solid #f5f5f5' : 'none',
                            }}>
                              <span style={{ display: 'flex', alignItems: 'center', gap: '8px', fontSize: '13px', color: '#595959' }}>
                                <span style={{
                                  width: '8px', height: '8px', borderRadius: '50%',
                                  background: `linear-gradient(135deg, ${item.color[0]}, ${item.color[1]})`,
                                  flexShrink: 0,
                                }} />
                                {item.label}
                              </span>
                              <span style={{ fontSize: '20px', fontWeight: 600, color: item.color[0] }}>{item.value}</span>
                            </div>
                          ))}
                        </Card>
                      </Col>
                    </Row>
                  </>
                );
              })()}

              {/* Row 3: 分析趋势 + 报告更新分布 */}
              <Row gutter={16}>
                <Col xs={24} lg={m.report_update_stats ? 14 : 24}>
                  <Card title="分析量趋势" style={S.chartCard} bodyStyle={{ padding: '12px' }}>
                    {(body?.trend?.length || 0) > 0
                      ? <VChart option={alertTrendChartOption.value} style={S.chartContainer} autoresize />
                      : <div style={S.emptyWrap}><Empty description="暂无趋势数据" /></div>
                    }
                  </Card>
                </Col>
                {m.report_update_stats && (
                  <Col xs={24} lg={10}>
                    <Card title="报告更新次数分布" style={S.chartCard} bodyStyle={{ padding: '12px' }}
                      extra={<span style={{ fontSize: '12px', color: '#8c8c8c' }}>每 Ticket 报告版本数</span>}
                    >
                      {reportDistChartOption.value
                        ? <VChart option={reportDistChartOption.value} style={{ height: '320px' }} autoresize />
                        : <div style={S.emptyWrap}><Empty description="暂无数据" /></div>
                      }
                    </Card>
                  </Col>
                )}
              </Row>

              {/* Row 5: Agent 分析排行 + 按应用反馈排行 */}
              <Row gutter={16} style={{ display: 'flex', alignItems: 'stretch' as const }}>
                <Col xs={24} lg={14} style={{ display: 'flex' }}>
                  <Card title="Agent 分析排行" style={{ ...S.chartCard, flex: 1 }} bodyStyle={{ padding: '12px' }}>
                    {(body?.agent_ranking?.length || 0) > 0
                      ? <VChart option={alertAgentChartOption.value} style={S.chartContainer} autoresize />
                      : <div style={S.emptyWrap}><Empty description="暂无 Agent 数据" /></div>
                    }
                  </Card>
                </Col>
                <Col xs={24} lg={10} style={{ display: 'flex' }}>
                  <Card title="按应用反馈排行" style={{ ...S.chartCard, flex: 1 }} bodyStyle={{ padding: '12px' }}>
                    {alertAppFeedbackChartOption.value
                      ? <VChart option={alertAppFeedbackChartOption.value} style={S.chartContainer} autoresize />
                      : <div style={S.emptyWrap}><Empty description="暂无应用反馈数据" /></div>
                    }
                  </Card>
                </Col>
              </Row>

              {/* 告警规则排行 */}
              {ruleRankTableRows.value.length > 0 && (() => {
                const groupMap: Record<string, string> = {};
                for (const g of alertGroups.value) groupMap[g.id] = g.name;

                return (
                      <Card title="告警规则排行" style={S.chartCard} bodyStyle={{ padding: '0' }}
                        extra={<span style={{ fontSize: '12px', color: '#8c8c8c' }}>点击表头按列排序，展示 Top10</span>}
                      >
                        <Table
                          dataSource={ruleRankTableRows.value.map((r: any, i: number) => ({ ...r, key: r.config_id || i }))}
                          pagination={false}
                          size="small"
                          loading={ruleRankLoading.value}
                          onChange={(_pag: any, _filters: any, sorter: any) => {
                            const field = sorter?.field;
                            const order = sorter?.order;
                            const sortableFields = ['analyze_count', 'unique_tickets', 'feedback_rate', 'useful_feedback_rate', 'adoption_rate', 'first_adoption_rate', 'avg_duration_ms'];
                            if (field && order && sortableFields.includes(field)) {
                              ruleSortBy.value = field;
                              ruleSortOrder.value = order === 'ascend' ? 'asc' : 'desc';
                            } else {
                              ruleSortBy.value = '';
                              ruleSortOrder.value = 'desc';
                            }
                            fetchAlertRuleRanking();
                          }}
                          columns={[
                            {
                              title: '#', width: 42, align: 'center' as const,
                              customRender: ({ index }: any) => (
                                <span style={{ color: '#999', fontSize: '12px' }}>{index + 1}</span>
                              ),
                            },
                            {
                              title: 'Config ID', dataIndex: 'config_id', width: 100,
                              customRender: ({ text }: any) => (
                                <span style={{ fontSize: '11px', color: '#999', fontFamily: 'monospace' }}>{text || '-'}</span>
                              ),
                            },
                            {
                              title: '规则名称', dataIndex: 'config_name', width: 160, ellipsis: true,
                              customRender: ({ text }: any) => (
                                <Tooltip title={text || '未知规则'}>
                                  <span style={{ fontWeight: 500 }}>{text || '未知规则'}</span>
                                </Tooltip>
                              ),
                            },
                            {
                              title: '值班组', dataIndex: 'group_id', width: 100, ellipsis: true,
                              customRender: ({ text }: any) => {
                                if (!text) return <span style={{ color: '#ccc' }}>-</span>;
                                const name = groupMap[text] || text;
                                return <Tooltip title={text}><span>{name}</span></Tooltip>;
                              },
                            },
                            {
                              title: '应用', dataIndex: 'app_name', width: 100, ellipsis: true,
                              customRender: ({ text }: any) => text || <span style={{ color: '#ccc' }}>-</span>,
                            },
                            {
                              title: '分析', dataIndex: 'analyze_count', width: 70, align: 'right' as const,
                              sorter: true,
                              sortOrder: ruleSortBy.value === 'analyze_count' ? (ruleSortOrder.value === 'desc' ? 'descend' as const : 'ascend' as const) : undefined,
                              customRender: ({ text }: any) => (
                                <span style={{ fontWeight: 600, color: COLORS.blue[0] }}>{fmtNum(text ?? 0)}</span>
                              ),
                            },
                            {
                              title: 'Ticket', dataIndex: 'unique_tickets', width: 70, align: 'right' as const,
                              sorter: true,
                              sortOrder: ruleSortBy.value === 'unique_tickets' ? (ruleSortOrder.value === 'desc' ? 'descend' as const : 'ascend' as const) : undefined,
                              customRender: ({ text }: any) => fmtNum(text ?? 0),
                            },
                            {
                              title: '反馈率', dataIndex: 'feedback_rate', width: 78, align: 'right' as const,
                              sorter: true,
                              sortOrder: ruleSortBy.value === 'feedback_rate' ? (ruleSortOrder.value === 'desc' ? 'descend' as const : 'ascend' as const) : undefined,
                              customRender: ({ text }: any) => text != null
                                ? <span style={{ color: COLORS.purple[0], fontWeight: 500 }}>{fmtRate(text)}</span>
                                : <span style={{ color: '#ccc' }}>-</span>,
                            },
                            {
                              title: '有用反馈率', dataIndex: 'useful_feedback_rate', width: 90, align: 'right' as const,
                              sorter: true,
                              sortOrder: ruleSortBy.value === 'useful_feedback_rate' ? (ruleSortOrder.value === 'desc' ? 'descend' as const : 'ascend' as const) : undefined,
                              customRender: ({ text }: any) => text != null
                                ? <span style={{ color: COLORS.green[0], fontWeight: 500 }}>{fmtRate(text)}</span>
                                : <span style={{ color: '#ccc' }}>-</span>,
                            },
                            {
                              title: '采纳率',
                              dataIndex: 'adoption_rate', width: 90, align: 'right' as const,
                              sorter: true,
                              sortOrder: ruleSortBy.value === 'adoption_rate' ? (ruleSortOrder.value === 'desc' ? 'descend' as const : 'ascend' as const) : undefined,
                              customRender: ({ text }: any) => text != null
                                ? <span style={{ color: COLORS.green[0], fontWeight: 500 }}>{fmtRate(text)}</span>
                                : <span style={{ color: '#ccc' }}>-</span>,
                            },
                            {
                              title: '首版采纳',
                              dataIndex: 'first_adoption_rate', width: 95, align: 'right' as const,
                              sorter: true,
                              sortOrder: ruleSortBy.value === 'first_adoption_rate' ? (ruleSortOrder.value === 'desc' ? 'descend' as const : 'ascend' as const) : undefined,
                              customRender: ({ text }: any) => text != null
                                ? <span style={{ color: COLORS.cyan[0] }}>{fmtRate(text)}</span>
                                : <span style={{ color: '#ccc' }}>-</span>,
                            },
                            {
                              title: '耗时', dataIndex: 'avg_duration_ms', width: 75, align: 'right' as const,
                              sorter: true,
                              sortOrder: ruleSortBy.value === 'avg_duration_ms' ? (ruleSortOrder.value === 'desc' ? 'descend' as const : 'ascend' as const) : undefined,
                              customRender: ({ text }: any) => text != null ? fmtLatency(text) : '-',
                            },
                          ]}
                        />
                      </Card>
                );
              })()}

            </>
          )}

          <Modal
            title="讨论但最终未采纳明细"
            open={discussUnadoptedModalOpen.value}
            width={1100}
            style={{ top: 24, maxWidth: 'calc(100vw - 32px)' }}
            bodyStyle={{ padding: '12px 16px 16px', maxHeight: 'calc(100vh - 120px)', overflow: 'hidden' }}
            footer={null}
            onCancel={() => { discussUnadoptedModalOpen.value = false; }}
          >
            <div style={{ width: '100%', overflowX: 'auto' }}>
              <Table
                dataSource={body?.discussed_unadopted_details || []}
                rowKey="ticket_id"
                size="small"
                pagination={{ pageSize: 20, size: 'small' }}
                scroll={{ x: 1020 }}
                tableLayout="fixed"
                columns={[
                  {
                    title: '告警 Ticket', dataIndex: 'ticket_id', width: 130, ellipsis: true,
                    customRender: ({ text }: any) => {
                      if (!text) return '-';
                      const url = `/alert-analysis?ticketId=${encodeURIComponent(text)}`;
                      return <a href={url} target="_blank" rel="noopener noreferrer">{text}</a>;
                    },
                  },
                  {
                    title: '规则名称', dataIndex: 'config_name', width: 160, ellipsis: true,
                    customRender: ({ text }: any) =>
                      text ? <Tooltip title={text}><span>{text}</span></Tooltip> : <span style={{ color: '#ccc' }}>-</span>,
                  },
                  {
                    title: '值班组', dataIndex: 'group_id', width: 120, ellipsis: true,
                    customRender: ({ text }: any) => {
                      if (!text) return <span style={{ color: '#ccc' }}>-</span>;
                      const name = alertGroups.value.find((g: any) => g.id === text)?.name;
                      return <Tooltip title={text}><span>{name || text}</span></Tooltip>;
                    },
                  },
                  {
                    title: '应用', dataIndex: 'app_name', width: 120, ellipsis: true,
                    customRender: ({ text }: any) => text || <span style={{ color: '#ccc' }}>-</span>,
                  },
                  {
                    title: '讨论人', dataIndex: 'discuss_users', width: 200,
                    customRender: ({ text }: any) => (text || []).join(', ') || '-',
                  },
                  { title: '讨论次数', dataIndex: 'discuss_count', width: 80, align: 'center' as const },
                  {
                    title: '最后讨论时间', dataIndex: 'last_discuss_at', width: 150,
                    customRender: ({ text }: any) => text ? new Date(text).toLocaleString('zh-CN') : '-',
                  },
                ]}
              />
            </div>
          </Modal>
        </div>
      );
    }

    /* ──────────── Chart options: inspection ──────────── */

    const inspAdoptTaskTableRows = computed(() => {
      return (inspectionStats.value?.adoption_task_ranking || []) as any[];
    });

    const inspTrendChartOption = computed(() => {
      const trendData = inspectionStats.value?.trend || [];
      const times: string[] = [];
      const scheduledData: number[] = [];
      for (const p of trendData) {
        times.push(
          new Date(p.time_bucket).toLocaleString('zh-CN', {
            hour: '2-digit', minute: '2-digit', month: '2-digit', day: '2-digit',
          }),
        );
        scheduledData.push(p.scheduled_run_count ?? p.run_count ?? 0);
      }
      return {
        tooltip: { ...TOOLTIP_BASE, trigger: 'axis' as const },
        grid: { left: '3%', right: '4%', bottom: '8%', top: '8%', containLabel: true },
        xAxis: { type: 'category' as const, data: times, boundaryGap: false, axisLine: { lineStyle: { color: '#e8e8e8' } }, axisLabel: { color: '#8c8c8c', fontSize: 11 } },
        yAxis: { type: 'value' as const, minInterval: 1, splitLine: { lineStyle: { color: '#f5f5f5', type: 'dashed' as const } }, axisLabel: { color: '#8c8c8c', fontSize: 11 } },
        series: [{
          name: '定时执行次数', type: 'line' as const, smooth: true, showSymbol: false,
          lineStyle: { width: 2.5 }, itemStyle: { color: COLORS.blue[0] },
          areaStyle: { color: linearGradient([`${COLORS.blue[0]}25`, `${COLORS.blue[0]}05`]) },
          emphasis: { lineStyle: { width: 3.5 } },
          data: scheduledData,
        }],
      };
    });

    const inspTaskRankChartOption = computed(() => {
      const ranking = inspectionStats.value?.task_ranking || [];
      const top = ranking.slice(0, 10);
      const reversed = [...top].reverse();
      const names = reversed.map((r: any) => r.task_name || r.task_id || '未知');
      const counts = reversed.map((r: any) => r.scheduled_run_count ?? r.run_count);
      const meta = reversed.map((r: any) => ({
        duration: r.scheduled_avg_duration_ms ?? r.avg_duration_ms,
        agent: r.agent_name,
      }));
      return {
        tooltip: {
          ...TOOLTIP_BASE,
          trigger: 'axis' as const,
          formatter: (params: any) => {
            const idx = params?.[0]?.dataIndex;
            if (idx == null) return '';
            const m = meta[idx];
            let html = `<b style="font-size:14px">${names[idx]}</b>`;
            html += `<br/><span style="color:${COLORS.blue[0]}">●</span> 定时执行 <b>${counts[idx]}</b> 次`;
            if (m.duration != null) html += `<br/><span style="color:${COLORS.cyan[0]}">●</span> 平均耗时 ${fmtLatency(m.duration)}`;
            if (m.agent) html += `<br/><span style="color:#8c8c8c">Agent: ${m.agent}</span>`;
            return html;
          },
        },
        grid: { left: '3%', right: '12%', bottom: '3%', top: '4%', containLabel: true },
        xAxis: { type: 'value' as const, splitLine: { lineStyle: { color: '#f5f5f5', type: 'dashed' as const } }, axisLabel: { color: '#8c8c8c' } },
        yAxis: {
          type: 'category' as const, data: names, axisLine: { show: false }, axisTick: { show: false },
          axisLabel: { color: '#595959', fontSize: 12, width: 120, overflow: 'truncate' as const },
        },
        series: [{
          type: 'bar' as const, barMaxWidth: 22, showBackground: true,
          backgroundStyle: { color: '#f7f8fa', borderRadius: [0, 6, 6, 0] },
          data: counts.map((v: number) => ({
            value: v,
            itemStyle: {
              borderRadius: [0, 6, 6, 0],
              color: linearGradient(COLORS.blue, 'horizontal', 0.75),
              shadowColor: `${COLORS.blue[0]}15`, shadowBlur: 4, shadowOffsetX: 2,
            },
            label: { show: true, position: 'right' as const, fontSize: 11, color: '#8c8c8c', formatter: `${v}` },
          })),
        }],
      };
    });

    const inspModelDistOption = computed(() => {
      const models = inspectionStats.value?.model_distribution || [];
      if (models.length === 0) return null;
      const palette = [COLORS.blue[0], COLORS.purple[0], COLORS.cyan[0], COLORS.green[0], COLORS.gold[0], COLORS.pink[0], COLORS.orange[0], '#5b7cc4'];
      const data = models.map((m: any, i: number) => ({
        name: m.model || 'unknown',
        value: m.run_count,
        tasks: m.unique_tasks,
        itemStyle: { color: palette[i % palette.length] },
      }));
      const tooMany = data.length > 4;
      return {
        tooltip: {
          ...TOOLTIP_BASE,
          trigger: 'item' as const,
          formatter: (p: any) => `<b>${p.name}</b><br/>${p.value} 次执行 (${p.percent}%)<br/>涉及 ${p.data.tasks} 个任务`,
        },
        legend: { bottom: 0, type: 'scroll' as const, icon: 'circle', itemWidth: 10, textStyle: { fontSize: 11 }, pageIconSize: 10 },
        series: [{
          type: 'pie' as const, radius: tooMany ? ['40%', '68%'] : ['42%', '72%'], center: ['50%', '42%'],
          itemStyle: { borderRadius: 8, borderColor: '#fff', borderWidth: 3 },
          label: tooMany
            ? { show: false }
            : { show: true, formatter: '{b}: {d}%', fontSize: 11, color: '#595959' },
          labelLine: tooMany ? { show: false } : { length: 10, length2: 14 },
          emphasis: { scaleSize: 6, label: { show: true, fontSize: 13, fontWeight: 'bold' as const, formatter: '{b}\n{c} ({d}%)' } },
          data,
        }],
      };
    });

    const inspAgentChartOption = computed(() => {
      const agents = inspectionStats.value?.agent_ranking || [];
      if (agents.length === 0) return null;
      const palette = [COLORS.purple[0], COLORS.blue[0], COLORS.cyan[0], COLORS.green[0], COLORS.gold[0], COLORS.pink[0], COLORS.orange[0]];
      const data = agents.map((a: any, i: number) => ({
        name: a.agent_name || '未知',
        value: a.run_count,
        itemStyle: { color: palette[i % palette.length] },
      }));
      const tooMany = data.length > 5;
      return {
        tooltip: { ...TOOLTIP_BASE, trigger: 'item' as const, formatter: (p: any) => `<b>${p.name}</b><br/>${p.value} 次 (${p.percent}%)` },
        legend: { bottom: 0, type: 'scroll' as const, icon: 'circle', itemWidth: 10, textStyle: { fontSize: 11 }, pageIconSize: 10 },
        series: [{
          type: 'pie' as const, radius: tooMany ? ['40%', '68%'] : ['42%', '72%'], center: ['50%', '42%'],
          itemStyle: { borderRadius: 8, borderColor: '#fff', borderWidth: 3 },
          label: tooMany
            ? { show: false }
            : { show: true, formatter: '{b}: {c}', fontSize: 11, color: '#595959' },
          labelLine: tooMany ? { show: false } : { length: 10, length2: 14 },
          emphasis: { scaleSize: 6, label: { show: true, fontSize: 13, fontWeight: 'bold' as const, formatter: '{b}\n{c} ({d}%)' } },
          data,
        }],
      };
    });

    /* ──────────── Render: ops tab ──────────── */

    /* ──────────── Model routing (multi-vendor) ──────────── */

    const MR_PALETTE = [COLORS.blue, COLORS.purple, COLORS.cyan, COLORS.orange, COLORS.green, COLORS.pink, COLORS.gold, COLORS.grey];

    function mrTimeLabel(t: string) {
      const d = new Date(t);
      if (Number.isNaN(d.getTime())) return t;
      return d.toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' });
    }

    function mrLongestTimes(series: any[]): string[] {
      let times: string[] = [];
      for (const s of series) {
        const pts = s.points || [];
        if (pts.length > times.length) times = pts.map((p: any) => p.time);
      }
      return times;
    }

    function mrBasicLineOption(field: string, unit: string, opts?: { stack?: boolean; yMax?: number }) {
      const series = modelRoutingTimeseries.value?.series || [];
      if (!series.length) return null;
      const times = mrLongestTimes(series);
      const xData = times.map(mrTimeLabel);
      const chartSeries = series.map((s: any, i: number) => {
        const c = MR_PALETTE[i % MR_PALETTE.length];
        const byTime: Record<string, any> = {};
        for (const p of (s.points || [])) byTime[p.time] = p;
        return {
          name: s.model,
          type: 'line' as const,
          smooth: true,
          showSymbol: false,
          stack: opts?.stack ? 'total' : undefined,
          data: times.map(t => (byTime[t] ? byTime[t][field] : 0)),
          lineStyle: { width: 2 },
          areaStyle: opts?.stack ? { color: linearGradient([`${c[0]}40`, `${c[0]}08`]) } : undefined,
          itemStyle: { color: c[0] },
          emphasis: { lineStyle: { width: 3 }, focus: 'series' as const },
        };
      });
      return {
        tooltip: { ...TOOLTIP_BASE, trigger: 'axis' as const, valueFormatter: (v: any) => (v == null ? '-' : `${v}${unit}`) },
        legend: { bottom: 0, icon: 'roundRect', itemWidth: 14, itemHeight: 8, textStyle: { fontSize: 12 }, type: 'scroll' as const },
        grid: { left: '3%', right: '4%', bottom: '14%', top: '8%', containLabel: true },
        xAxis: { type: 'category' as const, data: xData, boundaryGap: false, axisLine: { lineStyle: { color: '#e8e8e8' } }, axisLabel: { color: '#8c8c8c', fontSize: 11 } },
        yAxis: { type: 'value' as const, max: opts?.yMax, splitLine: { lineStyle: { color: '#f5f5f5', type: 'dashed' as const } }, axisLabel: { color: '#8c8c8c', fontSize: 11 } },
        series: chartSeries,
      };
    }

    const modelRoutingSuccessOption = computed(() => mrBasicLineOption('success_rate', '%', { yMax: 100 }));

    const modelRoutingMainOption = computed(() => {
      const tsSeries = modelRoutingTimeseries.value?.series || [];
      if (!tsSeries.length) return null;
      const times = mrLongestTimes(tsSeries);
      const xData = times.map(mrTimeLabel);

      const chartSeries: any[] = [];
      const ceilings: { model: string; rpm: number; color: string }[] = [];

      tsSeries.forEach((s: any, i: number) => {
        const c = MR_PALETTE[i % MR_PALETTE.length];
        const byTime: Record<string, any> = {};
        for (const p of (s.points || [])) byTime[p.time] = p;

        chartSeries.push({
          name: s.model,
          type: 'line' as const,
          smooth: true,
          showSymbol: false,
          stack: 'total',
          data: times.map(t => (byTime[t] ? byTime[t].rpm : 0)),
          lineStyle: { width: 2 },
          areaStyle: { color: linearGradient([`${c[0]}40`, `${c[0]}08`]) },
          itemStyle: { color: c[0] },
          emphasis: { lineStyle: { width: 3 }, focus: 'series' as const },
        });

        const scatterData: any[] = [];
        const rejectRpms: number[] = [];
        times.forEach((t, idx) => {
          const p = byTime[t];
          if (p && p.reject_rate > 0) {
            scatterData.push([idx, p.rpm]);
            rejectRpms.push(p.rpm);
          }
        });
        if (scatterData.length) {
          chartSeries.push({
            name: `${s.model} 429`,
            type: 'scatter' as const,
            data: scatterData,
            symbol: 'triangle',
            symbolSize: 10,
            itemStyle: { color: '#e5484d', borderColor: c[0], borderWidth: 1.5 },
            z: 10,
          });
          const sorted = [...rejectRpms].sort((a, b) => a - b);
          const mid = Math.floor(sorted.length / 2);
          const median = sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
          ceilings.push({ model: s.model, rpm: Math.round(median * 10) / 10, color: c[0] });
        }
      });

      if (ceilings.length) {
        chartSeries.push({
          name: '容量上限',
          type: 'line' as const,
          data: [],
          markLine: {
            silent: true,
            symbol: 'none',
            lineStyle: { type: 'dashed' as const, width: 1.5 },
            label: { formatter: (p: any) => p.name, fontSize: 11, position: 'insideEndTop' as const },
            data: ceilings.map(cl => ({
              name: `${cl.model} ≈${cl.rpm}`,
              yAxis: cl.rpm,
              lineStyle: { color: cl.color },
              label: { color: cl.color },
            })),
          },
        });
      }

      return {
        tooltip: {
          ...TOOLTIP_BASE,
          trigger: 'axis' as const,
          formatter: (params: any) => {
            if (!Array.isArray(params)) return '';
            let html = `<div style="font-weight:500;margin-bottom:4px">${params[0]?.axisValueLabel || ''}</div>`;
            for (const p of params) {
              if (p.seriesType === 'scatter') {
                html += `<div>${p.marker} <span style="color:#e5484d;font-weight:600">${p.seriesName}</span>: ${p.value[1]} 次/分</div>`;
              } else if (p.seriesType === 'line' && p.data !== undefined && p.seriesName !== '容量上限') {
                html += `<div>${p.marker} ${p.seriesName}: ${p.value} 次/分</div>`;
              }
            }
            return html;
          },
        },
        legend: { bottom: 0, icon: 'roundRect', itemWidth: 14, itemHeight: 8, textStyle: { fontSize: 12 }, type: 'scroll' as const },
        grid: { left: '3%', right: '4%', bottom: '14%', top: '8%', containLabel: true },
        xAxis: { type: 'category' as const, data: xData, boundaryGap: false, axisLine: { lineStyle: { color: '#e8e8e8' } }, axisLabel: { color: '#8c8c8c', fontSize: 11 } },
        yAxis: { type: 'value' as const, name: 'RPM', nameTextStyle: { color: '#8c8c8c', fontSize: 11 }, splitLine: { lineStyle: { color: '#f5f5f5', type: 'dashed' as const } }, axisLabel: { color: '#8c8c8c', fontSize: 11 } },
        series: chartSeries,
      };
    });

    function renderModelRoutingTab() {
      const snap = modelRoutingSnapshot.value;
      const summary = modelRoutingSummary.value;

      const snapModels: any[] = snap?.models || [];
      const snapGroups: any[] = snap?.groups || [];
      const sumModels: any[] = summary?.models || [];

      const pct = (v: number | null | undefined) => (v == null ? '-' : `${v}%`);
      const coloredPct = (v: number | null | undefined, warn: number, bad: number) => {
        if (v == null) return '-';
        const color = v >= bad ? '#e5484d' : v >= warn ? '#f0874a' : '#8c8c8c';
        return <span style={{ color, fontWeight: v >= warn ? 600 : 400 }}>{v}%</span>;
      };
      const fmtRpm = (qps: any) => {
        if (qps == null) return '-';
        const rpm = Number(qps) * 60;
        return <span style={{ fontFamily: 'monospace' }}>{rpm < 1 ? rpm.toFixed(2) : rpm.toFixed(1)}</span>;
      };

      const groupFreezeMap: Record<string, { frozen: boolean; remaining: number }> = {};
      for (const g of snapGroups) {
        groupFreezeMap[g.capacity_group] = { frozen: !!g.frozen, remaining: g.freeze_remaining_s || 0 };
      }

      const realtimeModelCols = [
        {
          title: '模型',
          dataIndex: 'model',
          key: 'model',
          customRender: ({ text }: any) => <span style={{ fontWeight: 500 }}>{text}</span>,
        },
        {
          title: '容量组',
          dataIndex: 'capacity_group',
          key: 'capacity_group',
          customRender: ({ text }: any) => {
            const info = groupFreezeMap[text];
            if (info?.frozen) {
              return (
                <span>
                  <span style={{ marginRight: '6px' }}>{text}</span>
                  <Tag color="red" style={{ margin: 0, fontSize: '11px' }}>冻结 {info.remaining}s</Tag>
                </span>
              );
            }
            return <span style={{ color: '#8c8c8c', fontSize: '12px' }}>{text}</span>;
          },
        },
        {
          title: '健康度',
          dataIndex: 'health',
          key: 'health',
          customRender: ({ record }: any) => (
            <Tag color={record.healthy ? 'green' : 'red'} style={{ margin: 0 }}>
              {record.health != null ? `${Math.round(record.health * 100)}%` : '-'}
            </Tag>
          ),
        },
        { title: 'RPM', dataIndex: 'qps', key: 'rpm', customRender: ({ text }: any) => fmtRpm(text) },
        { title: '成功', dataIndex: 'success', key: 'success', customRender: ({ text }: any) => <span style={{ color: '#5dba6b' }}>{text ?? 0}</span> },
        { title: '失败', dataIndex: 'failure', key: 'failure', customRender: ({ text }: any) => <span style={{ color: (text || 0) > 0 ? '#e5484d' : '#8c8c8c' }}>{text ?? 0}</span> },
        { title: '429', dataIndex: 'reject', key: 'reject', customRender: ({ text }: any) => <span style={{ color: (text || 0) > 0 ? '#f0874a' : '#8c8c8c' }}>{text ?? 0}</span> },
      ];

      const summaryCols = [
        { title: '模型', dataIndex: 'model', key: 'model', customRender: ({ text }: any) => <span style={{ fontWeight: 500 }}>{text}</span> },
        { title: '容量组', dataIndex: 'capacity_group', key: 'capacity_group', customRender: ({ text }: any) => <span style={{ color: '#8c8c8c', fontSize: '12px' }}>{text || '-'}</span> },
        { title: '调用量', dataIndex: 'total', key: 'total', customRender: ({ text }: any) => <span style={{ fontWeight: 500 }}>{text ?? 0}</span> },
        { title: '成功率', dataIndex: 'success_rate', key: 'success_rate', customRender: ({ text }: any) => pct(text) },
        { title: '429率', dataIndex: 'reject_rate', key: 'reject_rate', customRender: ({ text }: any) => coloredPct(text, 5, 20) },
        { title: '失败', dataIndex: 'failure', key: 'failure', customRender: ({ text }: any) => <span style={{ color: (text || 0) > 0 ? '#e5484d' : '#8c8c8c' }}>{text ?? 0}</span> },
      ];

      const mainOpt = modelRoutingMainOption.value;
      const successOpt = modelRoutingSuccessOption.value;

      return (
        <div>
          <style>{`
            .mr-row-bad > td { background-color: #fff1f0 !important; }
            .mr-row-bad:hover > td { background-color: #ffccc7 !important; }
          `}</style>

          {/* Realtime table */}
          <div style={S.sectionTitle}>实时状态 <span style={{ fontSize: '12px', color: '#bbb', fontWeight: 400 }}>Redis 滚动窗口</span></div>
          <Card style={{ ...S.chartCard, marginTop: 0 }} bodyStyle={{ padding: '8px 12px' }}>
            <Table
              size="small"
              rowKey="model"
              columns={realtimeModelCols}
              dataSource={snapModels}
              pagination={false}
              rowClassName={(r: any) => {
                const gInfo = groupFreezeMap[r.capacity_group];
                if (!r.healthy || gInfo?.frozen) return 'mr-row-bad';
                return '';
              }}
            />
          </Card>

          {/* Trend charts */}
          <div style={S.sectionTitle}>趋势 <span style={{ fontSize: '12px', color: '#bbb', fontWeight: 400 }}>InfluxDB 时间窗聚合</span></div>
          <Card title="RPM（每分钟调用量）" style={{ ...S.chartCard, marginTop: 0 }} extra={<span style={{ fontSize: '12px', color: '#8c8c8c' }}>▲ 429 时刻 · 虚线为估计容量上限</span>}>
            {mainOpt
              ? <VChart option={mainOpt} style={{ height: '360px' }} autoresize />
              : <div style={S.emptyWrap}><Empty description="暂无趋势数据" /></div>}
          </Card>
          <Card title="成功率" style={S.chartCard}>
            {successOpt
              ? <VChart option={successOpt} style={{ height: '260px' }} autoresize />
              : <div style={S.emptyWrap}><Empty description="暂无趋势数据" /></div>}
          </Card>

          {/* Summary table */}
          <div style={S.sectionTitle}>区间汇总</div>
          <Card style={{ ...S.chartCard, marginTop: 0 }} bodyStyle={{ padding: '8px 12px' }}>
            <Table size="small" rowKey="model" columns={summaryCols} dataSource={sumModels} pagination={false} />
          </Card>
        </div>
      );
    }

    function renderOpsTab() {
      const ins = inspectionStats.value;
      if (!ins) return <div style={S.emptyWrap}><Empty description="暂无数据" /></div>;

      const discuss = ins.discuss || {};
      const adoption = ins.adoption || {} as any;

      return (
        <div>
          {/* Row 1: 核心指标 */}
          <Row gutter={[16, 16]}>
            <Col xs={12} md={6} lg={4}>
              {renderMetricCard('执行总次数', fmtNum(ins.total_runs), COLORS.blue[0],
                `定时 ${fmtNum(ins.scheduled_runs ?? ins.total_runs)} / 试跑 ${fmtNum(ins.manual_runs ?? 0)}`)}
            </Col>
            <Col xs={12} md={6} lg={4}>
              {renderMetricCard('涉及任务数', fmtNum(ins.unique_tasks), COLORS.purple[0],
                `已启用 ${ins.enabled_tasks} / 已禁用 ${ins.disabled_tasks}`)}
            </Col>
            <Col xs={12} md={6} lg={4}>
              {renderMetricCard(
                '平均执行耗时',
                fmtLatency(ins.scheduled_avg_duration_ms ?? ins.avg_duration_ms),
                COLORS.cyan[0],
                <span style={{ fontSize: '11px', color: '#bbb' }}>仅统计定时巡检</span>,
              )}
            </Col>
            <Col xs={12} md={6} lg={4}>
              {renderMetricCard('巡检讨论数', fmtNum(discuss.total_discuss), COLORS.pink[0],
                `${discuss.unique_users || 0} 用户 / ${discuss.unique_reports || 0} 报告`)}
            </Col>
            <Col xs={12} md={6} lg={4}>
              {renderMetricCard(
                '巡检报告产出',
                fmtNum(adoption.total_reports ?? 0),
                COLORS.purple[0],
                <span>已采纳 {fmtNum(adoption.adopted_reports ?? 0)} · 采纳率 {fmtRate(adoption.adoption_rate)} <span style={{ fontSize: '10px', color: '#bbb' }}>仅定时</span></span>,
              )}
            </Col>
            <Col xs={12} md={6} lg={4}>
              {renderMetricCard('已启用任务', `${ins.enabled_tasks}`, COLORS.gold[0],
                `总任务 ${ins.enabled_tasks + ins.disabled_tasks}`)}
            </Col>
          </Row>

          {(() => {
            const totalRep = adoption.total_reports ?? 0;
            const adoptedRep = adoption.adopted_reports ?? 0;
            const feedbackRep = adoption.feedback_reports ?? 0;
            const autoFb = adoption.auto_feedback_reports ?? 0;
            const manualFb = adoption.manual_feedback_reports ?? 0;
            const unfeedbackRep = adoption.unfeedback_reports ?? Math.max(0, totalRep - feedbackRep);
            const adoptionRate = adoption.adoption_rate ?? 0;
            const feedbackRate = adoption.feedback_rate ?? (totalRep > 0 ? feedbackRep / totalRep : 0);
            const manualFbPct = feedbackRep > 0 ? manualFb / feedbackRep : 0;
            const avgAdoptedVer = adoption.avg_adopted_version;
            const hasAdopt = totalRep > 0 || adoptedRep > 0;
            if (!hasAdopt) return null;

            const funnelSteps = [
              {
                key: 'output',
                label: '定时巡检报告产出',
                value: totalRep,
                color: COLORS.purple,
                width: '100%' as const,
              },
              {
                key: 'feedback',
                label: '已反馈',
                value: feedbackRep,
                color: COLORS.blue,
                width: totalRep > 0
                  ? `${Math.min(100, Math.max(15, Math.round((feedbackRep / totalRep) * 100)))}%`
                  : '40%',
                rate: fmtRate(feedbackRate),
                rateLabel: '反馈率',
              },
              {
                key: 'adopted',
                label: '已采纳',
                value: adoptedRep,
                color: COLORS.green,
                width: totalRep > 0
                  ? `${Math.min(100, Math.max(10, Math.round((adoptedRep / totalRep) * 100)))}%`
                  : '25%',
                rate: fmtRate(adoptionRate),
                rateLabel: '采纳率',
              },
            ];
            return (
              <>
                <div style={S.sectionTitle}>报告采纳 <span style={{ fontSize: '12px', color: '#bbb', fontWeight: 400 }}>仅统计定时巡检</span></div>
                <Row gutter={16} style={{ display: 'flex', alignItems: 'stretch' as const }}>
                  <Col xs={24} lg={14} style={{ display: 'flex' }}>
                    <Card style={{ ...S.chartCard, marginTop: 0, flex: 1 }} bodyStyle={{ padding: '24px' }}>
                      <div style={{ display: 'flex', flexDirection: 'column' as const, gap: '4px' }}>
                        {funnelSteps.map((step, i) => (
                          <div key={step.key}>
                            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: '6px' }}>
                              <span style={{ fontSize: '13px', color: '#595959', fontWeight: 500 }}>{step.label}</span>
                              <span style={{ display: 'flex', alignItems: 'baseline', gap: '8px' }}>
                                <span style={{ fontSize: '22px', fontWeight: 600, color: step.color[0] }}>{fmtNum(step.value)}</span>
                                {'rate' in step && step.rate && (
                                  <span style={{ fontSize: '12px', color: '#8c8c8c' }}>
                                    {step.rateLabel} <span style={{ color: step.color[0], fontWeight: 600 }}>{step.rate}</span>
                                  </span>
                                )}
                              </span>
                            </div>
                            {step.key === 'feedback' ? (
                              <Tooltip title={`自动反馈 ${fmtNum(autoFb)} / 手动反馈 ${fmtNum(manualFb)}（手动占 ${fmtRate(manualFbPct)}）`}>
                                <div style={{
                                  width: step.width, height: '28px', borderRadius: '6px',
                                  display: 'flex', overflow: 'hidden',
                                  transition: 'width 0.6s ease',
                                }}>
                                  <div style={{
                                    flex: feedbackRep > 0 ? autoFb : 1,
                                    background: `linear-gradient(90deg, ${COLORS.blue[1]}, ${COLORS.blue[0]})`,
                                    opacity: 0.6,
                                  }} />
                                  {manualFb > 0 && (
                                    <div style={{
                                      flex: manualFb,
                                      background: `linear-gradient(90deg, ${COLORS.cyan[1]}, ${COLORS.cyan[0]})`,
                                      opacity: 0.6,
                                    }} />
                                  )}
                                </div>
                              </Tooltip>
                            ) : (
                              <div style={{
                                width: step.width, height: '28px', borderRadius: '6px',
                                background: `linear-gradient(90deg, ${step.color[1]}, ${step.color[0]})`, opacity: 0.6,
                                transition: 'width 0.6s ease',
                              }} />
                            )}
                            {step.key === 'feedback' && feedbackRep > 0 && (
                              <div style={{ display: 'flex', gap: '12px', marginTop: '4px', fontSize: '11px', color: '#8c8c8c' }}>
                                <span><span style={{ display: 'inline-block', width: '8px', height: '8px', borderRadius: '2px', background: COLORS.blue[0], opacity: 0.6, marginRight: '4px', verticalAlign: 'middle' }} />自动 {fmtNum(autoFb)}</span>
                                <span><span style={{ display: 'inline-block', width: '8px', height: '8px', borderRadius: '2px', background: COLORS.cyan[0], opacity: 0.6, marginRight: '4px', verticalAlign: 'middle' }} />手动 {fmtNum(manualFb)}（{fmtRate(manualFbPct)}）</span>
                              </div>
                            )}
                            {i < funnelSteps.length - 1 && (
                              <div style={{ width: '1px', height: '8px', backgroundColor: '#e8e8e8', marginLeft: '16px' }} />
                            )}
                          </div>
                        ))}
                      </div>
                      {(() => {
                        const byVersion = (adoption.by_version || []).filter((v: any) => v.version > 0);
                        if (byVersion.length === 0) return null;
                        const vPalette = [COLORS.green, COLORS.blue, COLORS.purple, COLORS.cyan];
                        return (
                          <div style={{
                            display: 'flex', gap: '12px', marginTop: '16px', paddingTop: '12px',
                            borderTop: '1px solid #f0f0f0', flexWrap: 'wrap' as const,
                          }}>
                            {byVersion.map((v: any, vi: number) => {
                              const c = vPalette[vi % vPalette.length];
                              const ar = typeof v.adoption_rate === 'number' ? v.adoption_rate : 0;
                              const sh = typeof v.adopt_share === 'number' ? v.adopt_share : 0;
                              return (
                                <div key={v.version} style={{
                                  flex: '1 1 0', minWidth: '120px',
                                  padding: '10px 14px', borderRadius: '8px',
                                  background: `linear-gradient(135deg, ${c[0]}08, ${c[1]}12)`,
                                  border: `1px solid ${c[0]}20`,
                                }}>
                                  <div style={{ display: 'flex', alignItems: 'center', gap: '6px', marginBottom: '6px' }}>
                                    <span style={{
                                      display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
                                      width: '20px', height: '20px', borderRadius: '5px',
                                      background: `linear-gradient(135deg, ${c[0]}, ${c[1]})`,
                                      color: '#fff', fontSize: '11px', fontWeight: 700,
                                    }}>{v.version}</span>
                                    <span style={{ fontSize: '12px', color: '#595959' }}>{v.label || `第 ${v.version} 版`}</span>
                                  </div>
                                  <div style={{ fontSize: '18px', fontWeight: 600, color: c[0] }}>
                                    {fmtNum(v.count)}
                                    <span style={{ fontSize: '12px', fontWeight: 400, color: '#8c8c8c', marginLeft: '4px' }}>条报告</span>
                                  </div>
                                  <div style={{ position: 'relative' as const, height: '6px', borderRadius: '3px', backgroundColor: `${c[0]}15`, marginTop: '6px' }}>
                                    <div style={{
                                      height: '100%', borderRadius: '3px',
                                      width: `${Math.min(100, Math.max(4, Math.round(ar * 100)))}%`,
                                      background: `linear-gradient(90deg, ${c[1]}, ${c[0]})`,
                                      opacity: 0.7, transition: 'width 0.6s ease',
                                    }} />
                                  </div>
                                  <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '11px', color: '#8c8c8c', marginTop: '4px' }}>
                                    <span>采纳率 <b style={{ color: c[0] }}>{fmtRate(ar)}</b></span>
                                    <span>采纳占比 <b style={{ color: c[0] }}>{fmtRate(sh)}</b></span>
                                  </div>
                                </div>
                              );
                            })}
                          </div>
                        );
                      })()}
                      <div style={{ display: 'flex', gap: '24px', marginTop: '12px', paddingTop: '10px', borderTop: '1px solid #f0f0f0', fontSize: '12px', color: '#8c8c8c' }}>
                        <span>
                          采纳率 = 已采纳 / 定时产出 =
                          <b style={{ color: COLORS.green[0] }}> {fmtNum(adoptedRep)}</b> /
                          <b style={{ color: COLORS.purple[0] }}> {fmtNum(totalRep)}</b> =
                          <b style={{ color: COLORS.green[0] }}> {fmtRate(adoptionRate)}</b>
                        </span>
                        <span>采纳占比（分版本）= 该版本采纳数 / 总采纳数</span>
                      </div>
                    </Card>
                  </Col>
                  <Col xs={24} lg={10} style={{ display: 'flex' }}>
                    <Card style={{ ...S.chartCard, marginTop: 0, flex: 1, display: 'flex', flexDirection: 'column' as const }} bodyStyle={{ padding: '0', flex: 1, display: 'flex', flexDirection: 'column' as const }}>
                      {[
                        { label: '自动反馈数', value: fmtNum(autoFb), color: COLORS.blue },
                        { label: '手动反馈数', value: fmtNum(manualFb), color: COLORS.cyan },
                        { label: '未反馈报告', value: fmtNum(unfeedbackRep), color: COLORS.orange },
                        { label: '平均采纳版本', value: avgAdoptedVer != null ? avgAdoptedVer.toFixed(1) : '-', color: COLORS.green },
                      ].map((item, i) => (
                        <div key={item.label} style={{
                          flex: 1, display: 'flex', alignItems: 'center', justifyContent: 'space-between',
                          padding: '0 20px',
                          borderBottom: i < 3 ? '1px solid #f5f5f5' : 'none',
                        }}>
                          <span style={{ display: 'flex', alignItems: 'center', gap: '8px', fontSize: '13px', color: '#595959' }}>
                            <span style={{
                              width: '8px', height: '8px', borderRadius: '50%',
                              background: `linear-gradient(135deg, ${item.color[0]}, ${item.color[1]})`,
                              flexShrink: 0,
                            }} />
                            {item.label}
                          </span>
                          <span style={{ fontSize: '20px', fontWeight: 600, color: item.color[0] }}>{item.value}</span>
                        </div>
                      ))}
                    </Card>
                  </Col>
                </Row>
              </>
            );
          })()}

          {/* Row 2: 执行趋势 */}
          <Card title="执行趋势" style={S.chartCard} bodyStyle={{ padding: '12px' }} extra={<span style={{ fontSize: '12px', color: '#8c8c8c' }}>仅统计定时巡检</span>}>
            {(ins.trend?.length || 0) > 0
              ? <VChart option={inspTrendChartOption.value} style={S.chartContainer} autoresize />
              : <div style={S.emptyWrap}><Empty description="暂无趋势数据" /></div>
            }
          </Card>

          {/* Row 3: 任务执行次数排行 + 任务执行时长排行 */}
          <div style={S.sectionTitle}>任务维度分析</div>
          <Row gutter={16} style={{ display: 'flex', alignItems: 'stretch' as const }}>
            <Col xs={24} lg={12} style={{ display: 'flex' }}>
              <Card title="任务执行次数排行" style={{ ...S.chartCard, marginTop: 0, flex: 1 }} bodyStyle={{ padding: '12px' }} extra={<span style={{ fontSize: '12px', color: '#8c8c8c' }}>仅定时</span>}>
                {(ins.task_ranking?.length || 0) > 0
                  ? <VChart option={inspTaskRankChartOption.value} style={{ height: `${Math.max(280, Math.min(ins.task_ranking.length, 15) * 36)}px` }} autoresize />
                  : <div style={S.emptyWrap}><Empty description="暂无任务数据" /></div>
                }
              </Card>
            </Col>
            <Col xs={24} lg={12} style={{ display: 'flex' }}>
              <Card
                title="任务执行时长排行"
                style={{ ...S.chartCard, marginTop: 0, flex: 1 }}
                extra={<span style={{ fontSize: '12px', color: '#8c8c8c' }}>仅定时 · Avg / P50 / P95</span>}
              >
                {(ins.duration_ranking?.length || 0) > 0 ? (
                  <div style={S.rankList}>
                    {ins.duration_ranking.map((t: any, i: number) => {
                      const maxDur = ins.duration_ranking[0]?.avg_duration_ms || 1;
                      const barWidth = Math.max(8, Math.round(((t.avg_duration_ms || 0) / maxDur) * 100));
                      return (
                        <div key={t.task_id} style={{ ...S.rankItem, flexDirection: 'column' as const, alignItems: 'stretch', gap: '6px' }}>
                          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                            <span style={{ display: 'flex', alignItems: 'center', gap: '8px', flex: 1, minWidth: 0 }}>
                              <span style={{
                                ...S.rankIndex,
                                backgroundColor: i < 3 ? COLORS.cyan[1] : '#f0f0f0',
                                color: i < 3 ? '#fff' : '#666',
                                flexShrink: 0,
                              }}>{i + 1}</span>
                              <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' as const, fontSize: '13px' }}>
                                {t.task_name || t.task_id}
                              </span>
                            </span>
                            <span style={{ fontWeight: 600, fontSize: '15px', color: COLORS.cyan[0], flexShrink: 0 }}>
                              {fmtLatency(t.avg_duration_ms)}
                            </span>
                          </div>
                          <div style={{ display: 'flex', alignItems: 'center', gap: '8px', paddingLeft: '32px' }}>
                            <div style={{ flex: 1, position: 'relative' as const, height: '6px', borderRadius: '3px', backgroundColor: '#f5f5f5' }}>
                              <div style={{
                                height: '100%', borderRadius: '3px', width: `${barWidth}%`,
                                background: `linear-gradient(90deg, ${COLORS.cyan[1]}, ${COLORS.cyan[0]})`,
                                opacity: 0.7, transition: 'width 0.6s ease',
                              }} />
                            </div>
                            <div style={{ display: 'flex', gap: '10px', flexShrink: 0 }}>
                              {[
                                { label: 'P50', value: t.p50_duration_ms, color: COLORS.blue[0] },
                                { label: 'P95', value: t.p95_duration_ms, color: COLORS.orange[0] },
                              ].map(m => (
                                <span key={m.label} style={{ fontSize: '11px', color: '#8c8c8c' }}>
                                  {m.label} <b style={{ color: m.color }}>{fmtLatency(m.value)}</b>
                                </span>
                              ))}
                            </div>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                ) : (
                  <div style={S.emptyWrap}><Empty description="暂无时长数据" /></div>
                )}
              </Card>
            </Col>
          </Row>

          {/* Row 4: Agent 使用分布 + 模型使用分布 */}
          <Row gutter={16} style={{ display: 'flex', alignItems: 'stretch' as const }}>
            <Col xs={24} lg={12} style={{ display: 'flex' }}>
              <Card title="Agent 使用分布" style={{ ...S.chartCard, flex: 1 }} bodyStyle={{ padding: '12px' }}>
                {inspAgentChartOption.value
                  ? <VChart option={inspAgentChartOption.value} style={S.chartContainer} autoresize />
                  : <div style={S.emptyWrap}><Empty description="暂无 Agent 数据" /></div>
                }
              </Card>
            </Col>
            <Col xs={24} lg={12} style={{ display: 'flex' }}>
              <Card title="模型使用分布" style={{ ...S.chartCard, flex: 1 }} bodyStyle={{ padding: '12px' }}
                extra={<span style={{ fontSize: '12px', color: '#8c8c8c' }}>仅 source=inspection</span>}
              >
                {inspModelDistOption.value
                  ? <VChart option={inspModelDistOption.value} style={S.chartContainer} autoresize />
                  : <div style={S.emptyWrap}><Empty description="暂无模型数据" /></div>
                }
              </Card>
            </Col>
          </Row>

          <Card
            title="巡检任务采纳排行"
            style={S.chartCard}
            bodyStyle={{ padding: '0' }}
            extra={<span style={{ fontSize: '12px', color: '#8c8c8c' }}>点击表头排序 · Top10 · <span style={{ color: '#bbb' }}>★</span> 仅统计定时巡检</span>}
          >
            {(ins.adoption_task_ranking?.length || 0) > 0 ? (
              <Table
                dataSource={inspAdoptTaskTableRows.value.map((r: any, i: number) => ({ ...r, key: r.task_id || i }))}
                pagination={false}
                size="small"
                scroll={{ x: 800 }}
                onChange={(_pag: any, _filters: any, sorter: any) => {
                  const field = sorter?.field as string | undefined;
                  const order = sorter?.order as string | undefined;
                  const sortable = ['run_count', 'adoption_rate', 'feedback_rate', 'manual_feedback_rate', 'first_adoption_rate', 'scheduled_avg_duration_ms'] as const;
                  if (field && order && (sortable as readonly string[]).includes(field)) {
                    inspAdoptTaskSortBy.value = field as typeof inspAdoptTaskSortBy.value;
                    inspAdoptTaskSortOrder.value = order === 'ascend' ? 'asc' : 'desc';
                  } else {
                    inspAdoptTaskSortBy.value = '';
                    inspAdoptTaskSortOrder.value = 'desc';
                  }
                  fetchInspectionStats();
                }}
                columns={[
                  {
                    title: '#', width: 36, align: 'center' as const,
                    customRender: ({ index }: any) => (
                      <span style={{ color: '#999', fontSize: '12px' }}>{index + 1}</span>
                    ),
                  },
                  {
                    title: '任务名称',
                    dataIndex: 'task_name',
                    key: 'task_name',
                    width: 120,
                    ellipsis: true,
                    customRender: ({ text, record }: any) => (
                      <Tooltip title={text || record.task_id}>
                        <span style={{ fontWeight: 500, fontSize: '12px' }}>{text || record.task_id || '-'}</span>
                      </Tooltip>
                    ),
                  },
                  {
                    title: '执行次数',
                    dataIndex: 'run_count',
                    key: 'run_count',
                    width: 130,
                    align: 'right' as const,
                    sorter: true,
                    sortOrder: inspAdoptTaskSortBy.value === 'run_count'
                      ? (inspAdoptTaskSortOrder.value === 'desc' ? 'descend' as const : 'ascend' as const)
                      : undefined,
                    customRender: ({ record }: any) => (
                      <span style={{ fontSize: '12px' }}>
                        <b style={{ color: COLORS.blue[0] }}>{fmtNum(record.run_count ?? 0)}</b>
                        <span style={{ color: '#bbb', marginLeft: '4px' }}>
                          ({fmtNum(record.scheduled_run_count ?? record.run_count ?? 0)}定
                          <span style={{ margin: '0 1px' }}>/</span>
                          {fmtNum(record.manual_run_count ?? 0)}试)
                        </span>
                      </span>
                    ),
                  },
                  {
                    title: (() => <Tooltip title="仅统计定时巡检"><span>反馈率 <span style={{ color: '#bbb', fontSize: '10px' }}>★</span></span></Tooltip>) as any,
                    dataIndex: 'feedback_rate',
                    key: 'feedback_rate',
                    width: 78,
                    align: 'right' as const,
                    sorter: true,
                    sortOrder: inspAdoptTaskSortBy.value === 'feedback_rate'
                      ? (inspAdoptTaskSortOrder.value === 'desc' ? 'descend' as const : 'ascend' as const)
                      : undefined,
                    customRender: ({ text }: any) => (
                      <span style={{ color: COLORS.purple[0] }}>{fmtRate(text ?? 0)}</span>
                    ),
                  },
                  {
                    title: (() => <Tooltip title="仅统计定时巡检"><span>手动反馈率 <span style={{ color: '#bbb', fontSize: '10px' }}>★</span></span></Tooltip>) as any,
                    dataIndex: 'manual_feedback_rate',
                    key: 'manual_feedback_rate',
                    width: 96,
                    align: 'right' as const,
                    sorter: true,
                    sortOrder: inspAdoptTaskSortBy.value === 'manual_feedback_rate'
                      ? (inspAdoptTaskSortOrder.value === 'desc' ? 'descend' as const : 'ascend' as const)
                      : undefined,
                    customRender: ({ text }: any) => (
                      <span style={{ color: COLORS.cyan[0] }}>{fmtRate(text ?? 0)}</span>
                    ),
                  },
                  {
                    title: (() => <Tooltip title="仅统计定时巡检"><span>采纳率 <span style={{ color: '#bbb', fontSize: '10px' }}>★</span></span></Tooltip>) as any,
                    dataIndex: 'adoption_rate',
                    key: 'adoption_rate',
                    width: 78,
                    align: 'right' as const,
                    sorter: true,
                    sortOrder: inspAdoptTaskSortBy.value === 'adoption_rate'
                      ? (inspAdoptTaskSortOrder.value === 'desc' ? 'descend' as const : 'ascend' as const)
                      : undefined,
                    customRender: ({ text }: any) => (
                      <span style={{ color: COLORS.green[0], fontWeight: 500 }}>{fmtRate(text ?? 0)}</span>
                    ),
                  },
                  {
                    title: (() => <Tooltip title="仅统计定时巡检"><span>首版采纳率 <span style={{ color: '#bbb', fontSize: '10px' }}>★</span></span></Tooltip>) as any,
                    dataIndex: 'first_adoption_rate',
                    key: 'first_adoption_rate',
                    width: 96,
                    align: 'right' as const,
                    sorter: true,
                    sortOrder: inspAdoptTaskSortBy.value === 'first_adoption_rate'
                      ? (inspAdoptTaskSortOrder.value === 'desc' ? 'descend' as const : 'ascend' as const)
                      : undefined,
                    customRender: ({ text }: any) => (
                      <span style={{ color: COLORS.cyan[0] }}>{fmtRate(text ?? 0)}</span>
                    ),
                  },
                  {
                    title: (() => <Tooltip title="仅统计定时巡检"><span>平均耗时 <span style={{ color: '#bbb', fontSize: '10px' }}>★</span></span></Tooltip>) as any,
                    dataIndex: 'scheduled_avg_duration_ms',
                    key: 'scheduled_avg_duration_ms',
                    width: 88,
                    align: 'right' as const,
                    sorter: true,
                    sortOrder: inspAdoptTaskSortBy.value === 'scheduled_avg_duration_ms'
                      ? (inspAdoptTaskSortOrder.value === 'desc' ? 'descend' as const : 'ascend' as const)
                      : undefined,
                    customRender: ({ text }: any) => (text != null ? fmtLatency(text) : '-'),
                  },
                ]}
              />
            ) : (
              <div style={{ ...S.emptyWrap, padding: '24px' }}><Empty description="暂无任务采纳数据" /></div>
            )}
          </Card>
        </div>
      );
    }

    /* ──────────── Render: quality risk KPI cards ──────────── */

    function renderQualityRiskKpiCards() {
      const kpis = qualityRiskKpis.value;
      const cur = kpis?.current || null;
      const deltaPct = kpis?.delta_pct || {};

      const fmtMs = (v: number | null | undefined): string => {
        if (v == null) return '-';
        if (v >= 1000) return `${(v / 1000).toFixed(2)}s`;
        return `${Math.round(v)}ms`;
      };
      const fmtCost = (v: number | null | undefined): string => {
        if (v == null) return '-';
        const n = Number(v);
        // Per-trace averages are typically cents-scale — widen precision below $1.
        if (n > 0 && n < 1) return `$${n.toFixed(4)}`;
        if (n > 0 && n < 10) return `$${n.toFixed(3)}`;
        return `$${n.toFixed(2)}`;
      };
      const fmtRate = (v: number | null | undefined): string => {
        if (v == null) return '-';
        return `${Number(v).toFixed(2)}%`;
      };

      function renderDelta(pct: number | null | undefined, higherIsWorse: boolean): any {
        if (pct == null) return <span style={{ color: '#bbb' }}>与上期对比: -</span>;
        const isUp = pct > 0;
        const isDown = pct < 0;
        let color = '#bbb';
        if (higherIsWorse) {
          if (isUp) color = '#e5484d';
          else if (isDown) color = COLORS.green[0];
        } else {
          if (isUp) color = COLORS.green[0];
          else if (isDown) color = '#e5484d';
        }
        const sign = pct > 0 ? '+' : '';
        return <span style={{ color }}>环比 {sign}{pct.toFixed(1)}%</span>;
      }

      return (
        <Spin spinning={qualityRiskKpisLoading.value}>
          <Row gutter={[16, 16]} style={{ marginBottom: '16px' }}>
            <Col xs={12} sm={12} md={6}>
              {renderMetricCard(
                '失败率',
                cur ? fmtRate(cur.failure_rate) : '-',
                '#e5484d',
                renderDelta(deltaPct.failure_rate, true),
              )}
            </Col>
            <Col xs={12} sm={12} md={6}>
              {renderMetricCard(
                '平均时长',
                cur ? fmtMs(cur.avg_latency_ms) : '-',
                COLORS.orange[0],
                renderDelta(deltaPct.avg_latency_ms, true),
              )}
            </Col>
            <Col xs={12} sm={12} md={6}>
              {renderMetricCard(
                'Trace 平均成本',
                cur ? fmtCost(cur.avg_cost_usd) : '-',
                COLORS.gold[0],
                renderDelta(deltaPct.avg_cost_usd, true),
              )}
            </Col>
            <Col xs={12} sm={12} md={6}>
              {renderMetricCard(
                'Trace 数',
                cur ? fmtNum(cur.trace_count) : '-',
                COLORS.blue[0],
                renderDelta(deltaPct.trace_count, false),
              )}
            </Col>
          </Row>
        </Spin>
      );
    }

    /* ──────────── Render: quality risk agent-error breakdown ──────────── */

    function renderQualityRiskErrorBreakdown() {
      // Friendly labels for the fixed error-class taxonomy emitted by
      // atticus.infra.metrics.agent_error.classify_error(). Unknown values
      // fall through to the raw string.
      const errorClassLabels: Record<string, string> = {
        timeout: '超时',
        llm_rate_limit: 'LLM 限流',
        upstream_5xx: '上游 5xx',
        permission_denied: '权限拒绝',
        tool_call_failed: '工具调用失败',
        internal: '内部错误',
      };
      const sourceLabels: Record<string, string> = {
        inspection: '巡检',
        trace_recovery: 'Trace 恢复',
        alert_recovery: '告警恢复',
        quality_risk: '质量风险',
      };

      const errs = qualityRiskErrors.value;
      const cur = errs?.current || { total: 0, by_class: [], by_source: [] };
      const prevTotal = errs?.previous?.total ?? null;
      const deltaTotalPct: number | null = errs?.delta_pct?.total ?? null;

      function renderDelta(pct: number | null, higherIsWorse: boolean): any {
        if (pct == null) return <span style={{ color: '#bbb' }}>环比: -</span>;
        const color = pct > 0
          ? (higherIsWorse ? '#e5484d' : COLORS.green[0])
          : pct < 0
            ? (higherIsWorse ? COLORS.green[0] : '#e5484d')
            : '#bbb';
        const sign = pct > 0 ? '+' : '';
        return <span style={{ color }}>环比 {sign}{pct.toFixed(1)}%</span>;
      }

      const total = cur.total || 0;
      const byClass: Array<{ error_class: string; count: number }> = cur.by_class || [];
      const bySource: Array<{ source: string; count: number }> = cur.by_source || [];

      // Palette per column (gradient head + track tint)
      const classPalette = { head: COLORS.orange[0], tail: COLORS.orange[1], track: '#fdecdf' };
      const sourcePalette = { head: COLORS.blue[0], tail: COLORS.blue[1], track: '#e6ecfd' };

      function renderDistRow(
        label: string,
        count: number,
        max: number,
        palette: { head: string; tail: string; track: string },
        showPct: boolean,
      ) {
        const widthPct = max > 0 ? Math.max(4, Math.round((count / max) * 100)) : 0;
        const shareText = showPct && total > 0
          ? `${((count / total) * 100).toFixed(1)}%`
          : '';
        return (
          <div
            key={label}
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: '10px',
              padding: '6px 0',
            }}
          >
            <div
              style={{
                flex: '0 0 92px',
                fontSize: '13px',
                color: '#333',
                overflow: 'hidden',
                textOverflow: 'ellipsis',
                whiteSpace: 'nowrap',
              }}
              title={label}
            >
              {label}
            </div>
            <div
              style={{
                flex: 1,
                height: '8px',
                background: palette.track,
                borderRadius: '4px',
                overflow: 'hidden',
              }}
            >
              <div
                style={{
                  width: `${widthPct}%`,
                  height: '100%',
                  background: `linear-gradient(90deg, ${palette.tail}, ${palette.head})`,
                  borderRadius: '4px',
                  transition: 'width .3s ease',
                }}
              />
            </div>
            <div
              style={{
                flex: '0 0 auto',
                minWidth: '72px',
                textAlign: 'right',
                fontSize: '13px',
                color: '#333',
                fontVariantNumeric: 'tabular-nums',
              }}
            >
              <span style={{ fontWeight: 600 }}>{fmtNum(count)}</span>
              {shareText && (
                <span style={{ marginLeft: '6px', color: '#999', fontSize: '12px' }}>
                  {shareText}
                </span>
              )}
            </div>
          </div>
        );
      }

      const sectionHeader = (text: string, dotColor: string) => (
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: '6px',
            fontSize: '13px',
            fontWeight: 600,
            color: '#666',
            marginBottom: '8px',
          }}
        >
          <span
            style={{
              display: 'inline-block',
              width: '6px',
              height: '6px',
              borderRadius: '50%',
              background: dotColor,
            }}
          />
          {text}
        </div>
      );

      const emptyBlock = (text: string) => (
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            minHeight: '120px',
            color: '#bbb',
            fontSize: '13px',
          }}
        >
          {text}
        </div>
      );

      const maxClass = byClass.reduce((m, r) => Math.max(m, r.count || 0), 0);
      const maxSource = bySource.reduce((m, r) => Math.max(m, r.count || 0), 0);

      return (
        <Spin spinning={qualityRiskErrorsLoading.value}>
          <Card
            style={{ ...S.statCard, marginBottom: '16px' }}
            bodyStyle={{ padding: '20px 24px' }}
          >
            <Row gutter={[24, 16]} align="middle">
              {/* Summary column */}
              <Col xs={24} sm={24} md={6}>
                <div
                  style={{
                    borderRight: '1px solid #f0f0f0',
                    paddingRight: '16px',
                    minHeight: '120px',
                    display: 'flex',
                    flexDirection: 'column',
                    justifyContent: 'center',
                  }}
                >
                  <div style={{ fontSize: '13px', color: '#888', marginBottom: '6px' }}>
                    代码侧错误数
                  </div>
                  <div
                    style={{
                      fontSize: '32px',
                      fontWeight: 600,
                      lineHeight: 1,
                      color: total > 0 ? '#e5484d' : '#bbb',
                      fontVariantNumeric: 'tabular-nums',
                    }}
                  >
                    {fmtNum(total)}
                  </div>
                  <div style={{ marginTop: '10px', fontSize: '12px' }}>
                    {renderDelta(deltaTotalPct, true)}
                    {prevTotal != null && (
                      <span style={{ marginLeft: '10px', color: '#bbb' }}>
                        上期 {fmtNum(prevTotal)}
                      </span>
                    )}
                  </div>
                </div>
              </Col>

              {/* By error class */}
              <Col xs={24} sm={12} md={9}>
                {sectionHeader('按错误类型', classPalette.head)}
                {byClass.length
                  ? byClass
                    .slice(0, 6)
                    .map((r) =>
                      renderDistRow(
                        errorClassLabels[r.error_class] || r.error_class || 'unknown',
                        r.count,
                        maxClass,
                        classPalette,
                        true,
                      ),
                    )
                  : emptyBlock('暂无错误')}
              </Col>

              {/* By source */}
              <Col xs={24} sm={12} md={9}>
                {sectionHeader('按来源', sourcePalette.head)}
                {bySource.length
                  ? bySource
                    .slice(0, 6)
                    .map((r) =>
                      renderDistRow(
                        sourceLabels[r.source] || r.source || 'unknown',
                        r.count,
                        maxSource,
                        sourcePalette,
                        true,
                      ),
                    )
                  : emptyBlock('暂无错误')}
              </Col>
            </Row>
          </Card>
        </Spin>
      );
    }

    /* ──────────── Render: quality risk tab ──────────── */

    function renderQualityRiskTab() {
      const riskTypeConfig: Record<string, { label: string; color: string }> = {
        long_trace: { label: '长 Trace', color: COLORS.orange[0] },
        long_tool_call: { label: '长工具', color: COLORS.gold[0] },
        long_generation: { label: '长模型调用', color: COLORS.cyan[0] },
        high_cost_trace: { label: '高额 Trace', color: COLORS.pink[0] },
        high_cost_session: { label: '高额 Session', color: COLORS.purple[0] },
        trace_failed: { label: 'Trace 失败', color: '#e5484d' },
        user_behavior: { label: '用户行为', color: COLORS.grey[0] },
      };

      const statusLabels: Record<string, { label: string; color: string }> = {
        completed: { label: '已完成', color: '#52c41a' },
        analyzing: { label: '分析中', color: '#1890ff' },
        no_candidates: { label: '无候选', color: '#8c8c8c' },
        failed: { label: '失败', color: '#ff4d4f' },
        pending: { label: '待处理', color: '#faad14' },
      };

      function getCandidatesByRiskType(record: any, riskType: string): any[] {
        const candidates: any[] = record.candidates || [];
        return candidates.filter((c: any) => {
          const types: string[] = c.risk_types || [];
          return types.includes(riskType);
        });
      }

      function getWorthyIds(record: any): Set<string> {
        const triage = record.triage_result;
        if (!triage?.worthy_cases) return new Set();
        return new Set(triage.worthy_cases.map((w: any) => w.ticket_id));
      }

      function renderCopyableId(id: string, url?: string, entity?: string) {
        const label = entity === 'session' ? 'Session' : 'Trace';
        const idEl = url ? (
          <a
            href={url}
            target="_blank"
            rel="noopener noreferrer"
            style={{ color: '#4e7cf6', fontFamily: 'monospace', fontSize: '11px', whiteSpace: 'nowrap' as const }}
          >
            {id}
          </a>
        ) : (
          <span style={{ fontFamily: 'monospace', fontSize: '11px', whiteSpace: 'nowrap' as const }}>{id}</span>
        );
        return (
          <div
            class="qr-copyable-id"
            style={{ display: 'inline-flex', alignItems: 'center', gap: '6px', whiteSpace: 'nowrap' as const }}
          >
            <Tag style={{
              margin: 0, padding: '0 4px', fontSize: '10px', lineHeight: '16px', flexShrink: 0,
              color: entity === 'session' ? COLORS.purple[0] : COLORS.blue[0],
              borderColor: (entity === 'session' ? COLORS.purple[0] : COLORS.blue[0]) + '40',
              backgroundColor: (entity === 'session' ? COLORS.purple[0] : COLORS.blue[0]) + '10',
            }}>{label}</Tag>
            {idEl}
            <Tooltip title="复制 ID">
              <CopyOutlined
                class="qr-copy-btn"
                style={{
                  fontSize: '11px', color: '#bbb', cursor: 'pointer', flexShrink: 0,
                  opacity: 0, transition: 'opacity 0.15s',
                }}
                onClick={(e: Event) => {
                  e.stopPropagation();
                  navigator.clipboard.writeText(id).then(() => message.success('已复制'));
                }}
              />
            </Tooltip>
          </div>
        );
      }

      function renderCandidateList(candidates: any[], worthyIds: Set<string>) {
        if (candidates.length === 0) return <span style={{ color: '#ccc' }}>无匹配候选</span>;
        return (
          <div style={{ maxHeight: '360px', maxWidth: '80vw', overflow: 'auto' }}>
            <style>{`
              .qr-copyable-id:hover .qr-copy-btn { opacity: 1 !important; color: #4e7cf6 !important; }
            `}</style>
            <table style={{ fontSize: '12px', borderCollapse: 'collapse', whiteSpace: 'nowrap' as const }}>
              <thead>
                <tr style={{ borderBottom: '1px solid #f0f0f0', color: '#8c8c8c' }}>
                  <th style={{ padding: '6px 12px 6px 8px', textAlign: 'left', fontWeight: 500 }}>ID</th>
                  <th style={{ padding: '6px 12px', textAlign: 'left', fontWeight: 500 }}>异常类型</th>
                  <th style={{ padding: '6px 8px', textAlign: 'center', fontWeight: 500 }}>深入</th>
                </tr>
              </thead>
              <tbody>
                {candidates.map((c: any) => {
                  const isWorthy = worthyIds.has(c.ticket_id);
                  const types: string[] = c.risk_types || [];
                  const entity: string = c.entity || 'trace';
                  return (
                    <tr key={c.ticket_id} style={{ borderBottom: '1px solid #fafafa' }}>
                      <td style={{ padding: '6px 12px 6px 8px' }}>
                        {renderCopyableId(c.ticket_id, c.langfuse_url, entity)}
                      </td>
                      <td style={{ padding: '6px 8px' }}>
                        <div style={{ display: 'flex', gap: '2px', flexWrap: 'wrap' }}>
                          {types.map((t: string) => {
                            const cfg = riskTypeConfig[t] || { label: t, color: '#8c8c8c' };
                            return (
                              <span
                                key={t}
                                style={{
                                  fontSize: '10px',
                                  color: cfg.color,
                                  backgroundColor: cfg.color + '10',
                                  borderRadius: '2px',
                                  padding: '0 3px',
                                  lineHeight: '16px',
                                }}
                              >
                                {cfg.label}
                              </span>
                            );
                          })}
                        </div>
                      </td>
                      <td style={{ padding: '6px 8px', textAlign: 'center' }}>
                        {isWorthy
                          ? <Tag color="#52c41a" style={{ margin: 0, fontSize: '10px', lineHeight: '16px', padding: '0 4px' }}>✓</Tag>
                          : <span style={{ color: '#ccc', fontSize: '11px' }}>—</span>
                        }
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        );
      }

      const scanBatchColumns = [
        {
          title: '扫描批次',
          dataIndex: 'scan_id',
          key: 'scan_id',
          width: 160,
          ellipsis: true,
          customRender: ({ text }: any) => (
            <span style={{ fontFamily: 'monospace', fontSize: '12px' }} title={text}>
              {text || '—'}
            </span>
          ),
        },
        {
          title: '扫描窗口',
          key: 'scan_window',
          width: 200,
          customRender: ({ record }: any) => {
            const s = record.scan_start;
            const e = record.scan_end;
            if (!s && !e) return <span style={{ color: '#ccc' }}>—</span>;
            return (
              <span style={{ fontSize: '12px', color: '#595959' }}>
                {s ? fmtDateTimeShanghai(s) : '?'} ~ {e ? fmtDateTimeShanghai(e) : '?'}
              </span>
            );
          },
        },
        {
          title: '扫描时间',
          dataIndex: 'created_at',
          key: 'created_at',
          width: 150,
          customRender: ({ text }: any) => fmtDateTimeShanghai(text),
        },
        {
          title: '状态',
          dataIndex: 'status',
          key: 'status',
          width: 90,
          customRender: ({ text }: any) => {
            const cfg = statusLabels[text] || { label: text || '未知', color: '#8c8c8c' };
            return (
              <Tag color={cfg.color} style={{ margin: 0 }}>
                {cfg.label}
              </Tag>
            );
          },
        },
        {
          title: '异常统计',
          key: 'anomaly_stats',
          width: 280,
          customRender: ({ record }: any) => {
            const s = record.anomaly_stats || {};
            const worthyIds = getWorthyIds(record);
            const statsMap: { key: string; label: string; value: number; color: string }[] = [
              { key: 'long_trace', label: '长 Trace', value: s.long_traces || 0, color: COLORS.orange[0] },
              { key: 'long_tool_call', label: '长工具', value: s.long_tool_calls || 0, color: COLORS.gold[0] },
              { key: 'long_generation', label: '长模型', value: s.long_generations || 0, color: COLORS.cyan[0] },
              { key: 'high_cost_trace', label: '高额 Trace', value: s.high_cost_traces || 0, color: COLORS.pink[0] },
              { key: 'high_cost_session', label: '高额 Session', value: s.high_cost_sessions || 0, color: COLORS.purple[0] },
              { key: 'trace_failed', label: '失败 Trace', value: s.trace_failed || 0, color: '#e5484d' },
            ].filter((p) => p.value > 0);
            if (statsMap.length === 0) {
              return <span style={{ color: '#ccc' }}>—</span>;
            }
            return (
              <div style={{ display: 'flex', flexWrap: 'wrap' as const, gap: '4px' }}>
                {statsMap.map((p) => {
                  const filtered = getCandidatesByRiskType(record, p.key);
                  if (filtered.length === 0) {
                    return (
                      <Tag
                        key={p.key}
                        style={{
                          margin: 0, color: p.color, borderColor: p.color + '40',
                          backgroundColor: p.color + '10', fontSize: '11px', lineHeight: '20px', padding: '0 6px',
                        }}
                      >
                        {p.label} {p.value}
                      </Tag>
                    );
                  }
                  return (
                    <Popover
                      key={p.key}
                      trigger="click"
                      placement="bottomLeft"
                      v-slots={{
                        title: () => <span style={{ fontSize: '13px', fontWeight: 600 }}>{p.label}（{filtered.length} 条候选）</span>,
                        content: () => renderCandidateList(filtered, worthyIds),
                      }}
                    >
                      <Tag
                        style={{
                          margin: 0, color: p.color, borderColor: p.color + '40',
                          backgroundColor: p.color + '10', fontSize: '11px', lineHeight: '20px', padding: '0 6px',
                          cursor: 'pointer',
                        }}
                      >
                        {p.label} {p.value}
                      </Tag>
                    </Popover>
                  );
                })}
              </div>
            );
          },
        },
        {
          title: '候选 / 深入',
          key: 'candidates',
          width: 120,
          customRender: ({ record }: any) => {
            const candidates: any[] = record.candidates || [];
            const total = record.candidates_total || candidates.length;
            const worthyIds = getWorthyIds(record);
            const worthyCount = worthyIds.size || '—';
            if (total === 0) {
              return <span style={{ color: '#ccc', fontSize: '12px' }}>0 / —</span>;
            }
            return (
              <Popover
                trigger="click"
                placement="bottomLeft"
                v-slots={{
                  title: () => <span style={{ fontSize: '13px', fontWeight: 600 }}>全部候选（{total} 条 / 深入 {worthyIds.size} 条）</span>,
                  content: () => renderCandidateList(candidates, worthyIds),
                }}
              >
                <Button type="link" size="small" style={{ padding: 0, fontSize: '12px' }}>
                  <b>{total}</b> / <b>{worthyCount}</b>
                </Button>
              </Popover>
            );
          },
        },
        {
          title: '操作',
          key: 'ops',
          width: 150,
          fixed: 'right' as const,
          customRender: ({ record }: any) => (
            <Space size="small">
              <Button
                type="link"
                size="small"
                disabled={!record.report_id}
                onClick={() => openQualityRiskDiscuss(record.scan_id)}
              >
                查看报告
              </Button>
            </Space>
          ),
        },
      ];

      const slot = qrDiscussSlot.value;
      const msgs = slot.messages;

      function fmtDuration(s: number): string {
        if (s >= 3600) return `${(s / 3600).toFixed(0)}h`;
        if (s >= 60) return `${(s / 60).toFixed(0)}min`;
        return `${s}s`;
      }

      const thr = qualityRiskThresholds.value;
      const thresholdItems: { label: string; rule: string; color: string }[] = [
        { label: '长 Trace', rule: thr ? `> ${fmtDuration(thr.trace_duration_s)}` : '—', color: COLORS.orange[0] },
        { label: '长工具调用', rule: thr ? `> ${fmtDuration(thr.tool_call_duration_s)}` : '—', color: COLORS.gold[0] },
        { label: '长模型调用', rule: thr ? `> ${fmtDuration(thr.generation_duration_s)}` : '—', color: COLORS.cyan[0] },
        { label: '高额 Trace', rule: thr ? `> $${thr.trace_cost_usd}` : '—', color: COLORS.pink[0] },
        { label: '高额 Session', rule: thr ? `> $${thr.session_cost_usd}` : '—', color: COLORS.purple[0] },
        { label: '失败 Trace', rule: '存在 ERROR', color: '#e5484d' },
      ];

      const QR_RANGE_OPTIONS = [
        { key: '1d',  label: '近 1 天',    shortLabel: '1d' },
        { key: '7d',  label: '近 7 天',    shortLabel: '7d' },
        { key: '30d', label: '近 30 天',   shortLabel: '30d' },
        { key: 'custom', label: '自定义', shortLabel: '自定义' },
      ];
      return (
        <div>
          {/* ── 筛选 + 阈值合并卡片 ── */}
          <Card
            bodyStyle={{ padding: '12px 16px' }}
            style={{ marginBottom: '16px', borderRadius: '8px' }}
          >
            {/* 第一行：时间筛选 */}
            <div style={{ display: 'flex', alignItems: 'center', gap: '16px', flexWrap: 'wrap' as const }}>
              <span style={{
                color: '#8c8c8c', fontSize: '13px', display: 'flex', alignItems: 'center', gap: '4px', flexShrink: 0,
              }}>
                <FilterOutlined />
                筛选
              </span>
              <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
                <span style={{ fontSize: '13px', color: '#595959', whiteSpace: 'nowrap' as const }}>时间维度</span>
                <Select
                  value={qrFilterBy.value}
                  onChange={(v: any) => { qrFilterBy.value = v; }}
                  size="small"
                  style={{ width: '130px' }}
                  options={[
                    { value: 'created_at', label: '扫描时间' },
                    { value: 'scan_window', label: '扫描窗口' },
                  ]}
                />
              </div>
              <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
                <span style={{ fontSize: '13px', color: '#595959', whiteSpace: 'nowrap' as const }}>范围</span>
                <div style={{ display: 'inline-flex', gap: '2px', background: '#f5f5f5', borderRadius: '6px', padding: '2px' }}>
                  {QR_RANGE_OPTIONS.map(opt => (
                    <span
                      key={opt.key}
                      onClick={() => { qrRangePreset.value = opt.key; }}
                      style={{
                        padding: '2px 10px',
                        borderRadius: '4px',
                        fontSize: '12px',
                        fontWeight: qrRangePreset.value === opt.key ? 600 : 400,
                        color: qrRangePreset.value === opt.key ? '#fff' : '#595959',
                        backgroundColor: qrRangePreset.value === opt.key ? COLORS.blue[0] : 'transparent',
                        cursor: 'pointer',
                        transition: 'all 0.2s',
                        lineHeight: '22px',
                        whiteSpace: 'nowrap' as const,
                        userSelect: 'none' as const,
                      }}
                    >
                      {opt.shortLabel}
                    </span>
                  ))}
                </div>
              </div>
              {qrRangePreset.value === 'custom' && (
                <DatePicker.RangePicker
                  value={qrCustomRange.value ?? undefined}
                  onChange={(dates: any) => { qrCustomRange.value = dates; }}
                  showTime
                  size="small"
                  format="YYYY-MM-DD HH:mm"
                />
              )}
            </div>

            {/* 分隔线 */}
            <div style={{ borderTop: '1px solid #f0f0f0', margin: '10px 0' }} />

            {/* 第二行：异常阈值 */}
            <div style={{ display: 'flex', alignItems: 'center', gap: '16px', flexWrap: 'wrap' as const }}>
              <span style={{
                color: '#8c8c8c', fontSize: '12px', display: 'flex', alignItems: 'center', gap: '4px', flexShrink: 0,
              }}>
                <DashboardOutlined />
                阈值
              </span>
              {thresholdItems.map((t) => (
                <span key={t.label} style={{ display: 'inline-flex', alignItems: 'center', gap: '5px', fontSize: '12px' }}>
                  <span style={{
                    display: 'inline-block', width: '8px', height: '8px', borderRadius: '2px',
                    backgroundColor: t.color, flexShrink: 0,
                  }} />
                  <span style={{ color: '#595959' }}>{t.label}</span>
                  <span style={{
                    color: t.color, fontFamily: 'monospace', fontSize: '11px', fontWeight: 500,
                    backgroundColor: `${t.color}10`, borderRadius: '3px', padding: '1px 5px',
                  }}>{t.rule}</span>
                </span>
              ))}
            </div>
          </Card>

          <Card style={{ ...S.chartCard, marginTop: 0 }} bodyStyle={{ padding: '0' }}>
            {qualityRiskScans.value.length > 0 ? (
              <Table
                columns={scanBatchColumns}
                dataSource={qualityRiskScans.value}
                rowKey={(r: any) => r.scan_id || r.trace_id || String(Math.random())}
                pagination={{ pageSize: 10, size: 'small', showTotal: (t: number) => `共 ${t} 批次` }}
                size="small"
                scroll={{ x: 1280 }}
              />
            ) : (
              <div style={S.emptyWrap}><Empty description="所选时间范围内暂无扫描报告" /></div>
            )}
          </Card>

          <Drawer
            class="discuss-drawer"
            placement="right"
            width={qrDiscussDrawerWidth.value}
            open={qrDiscussOpen.value}
            onClose={() => { qrDiscussOpen.value = false; stopQrDiscussPolling(); }}
            bodyStyle={{ padding: 0, display: 'flex', flexDirection: 'column', height: '100%' }}
            v-slots={{
              title: () => (
                <div style={{ minWidth: 0 }}>
                  <div style={{ fontSize: '16px', fontWeight: 600, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                    报告与讨论
                  </div>
                  {qrDiscussTicketId.value && (
                    <div style={{ fontSize: '12px', color: '#8c8c8c', marginTop: '2px' }}>{qrDiscussTicketId.value}</div>
                  )}
                </div>
              ),
              extra: () => {
                const hasRealDiscussion = msgs.some(m => m.role === 'user');
                if (!hasRealDiscussion) return null;
                return (
                  <Tooltip title="分享讨论">
                    <Button
                      type="text"
                      size="small"
                      icon={<ShareAltOutlined />}
                      style={{ color: 'var(--color-gray)' }}
                      onClick={async () => {
                        try {
                          const res = await ChatResource.createShare({
                            shareType: 'quality_risk_discuss',
                            ticketId: qrDiscussTicketId.value,
                          });
                          const status = res?.data?.status;
                          if (status?.code !== 0) { message.error(status?.detail || '分享失败'); return; }
                          const shareUrl = `${window.location.origin}/share/${res.data.body.shareId}`;
                          await navigator.clipboard.writeText(shareUrl);
                          message.success('分享链接已复制到剪贴板');
                        } catch { message.error('分享失败'); }
                      }}
                    >
                      分享
                    </Button>
                  </Tooltip>
                );
              },
            }}
          >
            {/* Messages */}
            <div
              ref={qrDiscussBodyRef}
              style={{ flex: 1, overflowY: 'auto', padding: '16px', display: 'flex', flexDirection: 'column', gap: '16px' }}
              onScroll={onQrDiscussScroll}
            >
              {qrDiscussHistoryLoading.value ? (
                <div style={{ display: 'flex', justifyContent: 'center', padding: '32px' }}>
                  <Spin size="small" />
                </div>
              ) : msgs.length === 0 ? (
                <div style={{ textAlign: 'center', color: '#8c8c8c', padding: '40px 0', fontSize: '14px' }}>
                  基于分析报告，向 Agent 提问
                </div>
              ) : (
                msgs.map((msg, idx) => (
                  msg.isSystemNotification ? (() => {
                    const lastNl = msg.content.lastIndexOf('\n\n');
                    const body = lastNl > 0 ? msg.content.slice(0, lastNl) : msg.content;
                    const footer = lastNl > 0 ? msg.content.slice(lastNl + 2) : '';
                    return (
                      <div key={msg.id} class="msg-group" style={S.qrDiscussMsgBot}>
                        <div
                          class="markdown-body quality-risk-md"
                          style={{ fontSize: '14px' }}
                          innerHTML={_renderMarkdown(body)}
                        />
                        {footer && (
                          <div style={{
                            display: 'flex',
                            alignItems: 'center',
                            gap: '6px',
                            margin: '10px -16px -12px',
                            padding: '10px 16px',
                            borderRadius: '0 0 14px 14px',
                            background: 'linear-gradient(135deg, rgba(108, 92, 231, 0.08), rgba(59, 130, 246, 0.06))',
                            borderTop: '1px solid rgba(108, 92, 231, 0.12)',
                            fontSize: '12px',
                            fontWeight: '600',
                            color: 'rgba(108, 92, 231, 0.9)',
                          }}>
                            <span style={{ fontSize: '14px' }}>📋</span>
                            {footer}
                          </div>
                        )}
                      </div>
                    );
                  })() : (
                  <div
                    key={msg.id}
                    class="msg-group"
                    style={msg.role === 'user' ? S.qrDiscussMsgUser : S.qrDiscussMsgBot}
                  >
                    {msg.role === 'user'
                      ? (
                        <>
                          {msg.imageUrls && msg.imageUrls.length > 0 && (
                            <div style={{ display: 'flex', flexWrap: 'wrap' as const, gap: '6px', marginBottom: msg.content ? '6px' : '0' }}>
                              {msg.imageUrls.map((url: string, i: number) => (
                                <img key={i} src={url} alt={`图片${i + 1}`} style={{ maxWidth: '160px', maxHeight: '160px', borderRadius: '4px', objectFit: 'cover' as const }} />
                              ))}
                            </div>
                          )}
                          {msg.content}
                        </>
                      ) : (
                        <>
                          {msg.toolCalls && msg.toolCalls.length > 0 && (() => {
                            const isExpanded = qrExpandedToolCalls.value.has(msg.id);
                            const tcStats = _countToolCalls(msg.toolCalls);
                            const subagent = msg.toolCalls.find(tc => tc.isSubagent);
                            const summaryText = subagent
                              ? (subagent.agent || subagent.tool)
                                + (subagent.summary ? ` — ${subagent.summary.length > 60 ? subagent.summary.slice(0, 60) + '...' : subagent.summary}` : '')
                              : '工具调用';
                            return (
                              <div style={S.qrThinkingWrapper}>
                                <div
                                  style={{ cursor: 'pointer' }}
                                  onClick={() => {
                                    const s = new Set(qrExpandedToolCalls.value);
                                    if (s.has(msg.id)) s.delete(msg.id); else s.add(msg.id);
                                    qrExpandedToolCalls.value = s;
                                  }}
                                >
                                  <div style={S.qrThinkingSummary}>
                                    <div style={S.qrThinkingIcon}>
                                      {tcStats.anyRunning
                                        ? <LoadingOutlined style={{ color: '#6c5ce7' }} />
                                        : <CheckCircleOutlined style={{ color: '#6c5ce7' }} />}
                                    </div>
                                    <div style={S.qrThinkingText}>{summaryText}</div>
                                    {tcStats.total > 0 && (
                                      <div style={S.qrThinkingExpand}>
                                        {isExpanded ? <DownOutlined /> : <RightOutlined />}
                                      </div>
                                    )}
                                  </div>
                                  <div style={S.qrThinkingStatus}>
                                    {tcStats.anyRunning
                                      ? (tcStats.runningTool
                                        ? `正在执行 ${tcStats.runningTool}` + (tcStats.total > 1 ? ` · ${tcStats.completed}/${tcStats.total}` : '')
                                        : '正在准备...')
                                      : `已完成 ${tcStats.total} 个步骤`}
                                  </div>
                                  {isExpanded && (
                                    <div style={S.qrThinkingDetails}>
                                      {_groupToolCalls(msg.toolCalls).map(g => (
                                        <div key={g.tool} style={S.qrThinkingDetailItem}>
                                          <CheckCircleOutlined style={{ fontSize: '10px', color: '#6c5ce7', flexShrink: 0 }} />
                                          <span style={S.qrThinkingToolName}>
                                            {g.tool}{g.count > 1 ? ` ×${g.count}` : ''}
                                          </span>
                                        </div>
                                      ))}
                                    </div>
                                  )}
                                </div>
                              </div>
                            );
                          })()}
                          {msg.content && !msg.isStreaming ? (
                            <div
                              class="markdown-body quality-risk-md"
                              style={{ fontSize: '14px', marginTop: msg.toolCalls?.length ? '8px' : 0 }}
                              innerHTML={_renderMarkdown(msg.content)}
                            />
                          ) : msg.isStreaming ? (
                            <div style={{ marginTop: msg.toolCalls?.length ? '8px' : 0, color: '#8c8c8c', fontSize: '14px' }}>
                              <div class="typing-indicator"><span class="dot" /><span class="dot" /><span class="dot" /></div>
                            </div>
                          ) : null}
                          {msg.content && !msg.isStreaming && !msg.isSystemNotification && (
                            <div style={{ display: 'flex', alignItems: 'center', marginTop: '6px', gap: '12px', flexWrap: 'wrap' as const }}>
                              <div
                                class="msg-copy-btn"
                                style={{ display: 'flex', alignItems: 'center', gap: '4px', cursor: 'pointer', fontSize: '12px', color: '#8c8c8c', opacity: 0, transition: 'opacity 0.15s ease', userSelect: 'none' as const }}
                                onClick={() => copyQrDiscussMessage(msg.id, msg.content)}
                              >
                                {qrDiscussCopiedId.value === msg.id
                                  ? <><CheckOutlined style={{ fontSize: '12px', color: '#6c5ce7' }} /> <span style={{ color: '#6c5ce7' }}>已复制</span></>
                                  : <CopyOutlined style={{ fontSize: '12px' }} />}
                              </div>
                              {idx !== 0 && msg.traceId && (
                                <div
                                  class={qrDiscussFeedbackSet.value.has(msg.traceId) ? 'msg-feedback-done' : 'msg-copy-btn'}
                                  style={{
                                    display: 'flex', alignItems: 'center', gap: '4px',
                                    cursor: qrDiscussFeedbackLoading.value === msg.traceId ? 'wait' : 'pointer',
                                    fontSize: '12px',
                                    color: qrDiscussFeedbackSet.value.has(msg.traceId) ? '#6c5ce7' : '#8c8c8c',
                                    transition: 'opacity 0.15s ease', userSelect: 'none' as const,
                                  }}
                                  onClick={() => msg.traceId && submitQrDiscussFeedback(msg.traceId)}
                                >
                                  {qrDiscussFeedbackSet.value.has(msg.traceId)
                                    ? <><LikeFilled style={{ fontSize: '12px' }} /> <span>已反馈</span></>
                                    : <><LikeOutlined style={{ fontSize: '12px' }} /> <span>有用</span></>}
                                </div>
                              )}
                            </div>
                          )}
                        </>
                      )}
                  </div>
                  )
                ))
              )}
            </div>

            {/* Input */}
            <div style={{ flexShrink: 0, padding: '16px', paddingTop: '16px', borderTop: '1px solid #f0f0f0' }}>
              <ChatInput
                value={qrDiscussInputValue.value}
                imageUrls={qrDiscussImageUrls.value}
                disabled={qrDiscussSendLoading.value || !!slot.pendingTraceId}
                placeholder="报告有问题，和我讨论一下吧…"
                rows={1}
                onSend={sendQrDiscussMessage}
                onValueChange={(val: string) => { qrDiscussInputValue.value = val; }}
                onImageUrlsChange={(urls: string[]) => { qrDiscussImageUrls.value = urls; }}
              />
            </div>
          </Drawer>
        </div>
      );
    }

    /* ──────────── Main render ──────────── */

    return () => {
      if (!permissionLoaded.value) {
        return (
          <div style={S.page}>
            <div style={{ ...S.content, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
              <Spin />
            </div>
          </div>
        );
      }

      return (
        <div style={S.page}>
          <div style={S.toolbar}>
            <div style={S.toolbarLeft}>
              <h2 style={S.title}>
                <DashboardOutlined style={{ marginRight: '8px' }} />
                监控统计
              </h2>
              {renderTimeSelector()}
            </div>
            <Tooltip title="刷新数据">
              <Button
                type="text"
                icon={<ReloadOutlined spin={tabLoading.value} />}
                onClick={() => loadTabData()}
              />
            </Tooltip>
          </div>

          <div style={S.content}>
            <Tabs
              activeKey={activeTab.value}
              onChange={(key: string | number) => { activeTab.value = String(key); }}
            >
              <Tabs.TabPane key="overview" tab="总览">
                {renderOverviewTab()}
              </Tabs.TabPane>
              <Tabs.TabPane key="alert" tab="告警分析">
                <Spin spinning={alertLoading.value}>{renderAlertTab()}</Spin>
              </Tabs.TabPane>
              <Tabs.TabPane key="ops" tab="巡检统计">
                <Spin spinning={opsLoading.value}>{renderOpsTab()}</Spin>
              </Tabs.TabPane>
              {canViewQualityRisk.value && (
                <Tabs.TabPane key="quality_risk" tab="质量分析">
                  {renderQualityRiskKpiCards()}
                  {renderQualityRiskErrorBreakdown()}
                  <Spin spinning={qualityRiskScansLoading.value}>{renderQualityRiskTab()}</Spin>
                </Tabs.TabPane>
              )}
              {canViewQualityRisk.value && (
                <Tabs.TabPane key="model_routing" tab="多厂商路由">
                  <Spin spinning={modelRoutingLoading.value}>{renderModelRoutingTab()}</Spin>
                </Tabs.TabPane>
              )}
            </Tabs>
          </div>
        </div>
      );
    };
  },
});
