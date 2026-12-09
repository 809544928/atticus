import {
  CalendarOutlined,
  CheckCircleOutlined,
  CheckOutlined,
  CommentOutlined,
  CopyOutlined,
  DislikeFilled,
  DislikeOutlined,
  DownOutlined,
  FileTextOutlined,
  LikeFilled,
  LikeOutlined,
  LeftOutlined,
  LoadingOutlined,
  RightOutlined,
  SearchOutlined,
  ShareAltOutlined,
} from '@ant-design/icons-vue';
import {
  Button,
  DatePicker,
  Drawer,
  Image,
  Pagination,
  Select,
  Spin,
  Tag,
  Tooltip,
  message,
} from 'ant-design-vue';
import dayjs from 'dayjs';
import utc from 'dayjs/plugin/utc';
import timezone from 'dayjs/plugin/timezone';
import type { CSSProperties } from 'vue';
import { defineComponent, nextTick, onMounted, onUnmounted, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';

import { Marked } from 'marked';

import { normalizeThematicBreaks, useDoubleTildeStrikethroughOnly } from '@/utils/markedGfm';
import BizResource from '@/resources/biz';
import { ChatInput } from '@/components/ChatInput';
import ChatResource from '@/resources/chat';
import InspectionResource from '@/resources/inspection';
import ReportResource from '@/resources/report';
import { fetchCurrentUser } from '@/utils/user-cache';
import { VersionIcon } from '@/components/common-icons';

import type { StreamEventDTO, ToolCall } from '@/pages/console/types';

dayjs.extend(utc);
dayjs.extend(timezone);

const SHANGHAI_TZ = 'Asia/Shanghai';

const marked = new Marked({ breaks: true, gfm: true });
useDoubleTildeStrikethroughOnly(marked);

const FENCE = '```';
function wrapLooseJsonBlocks(text: string): string {
  if (!text || text.includes(FENCE)) return text;
  const lines = text.split('\n');
  let i = 0;
  const out: string[] = [];
  while (i < lines.length) {
    const line = lines[i];
    const trimmed = line.trimStart();
    if (!/^\s*$/.test(line) && (trimmed.startsWith('[') || trimmed.startsWith('{'))) {
      const start = i;
      let depth = 0;
      let inString: string | null = null;
      let j = i;
      for (; j < lines.length; j++) {
        const l = lines[j];
        for (let k = 0; k < l.length; k++) {
          const c = l[k];
          if (inString) {
            if (c === inString && l[k - 1] !== '\\') inString = null;
            continue;
          }
          if (c === '"' || c === "'") inString = c;
          else if (c === '[' || c === '{') depth++;
          else if (c === ']' || c === '}') depth--;
        }
        if (depth === 0) break;
      }
      if (j < lines.length && j > start) {
        const block = lines.slice(start, j + 1).join('\n');
        out.push(FENCE + 'json');
        out.push(block);
        out.push(FENCE);
        i = j + 1;
        continue;
      }
    }
    out.push(line);
    i++;
  }
  return out.join('\n');
}

function renderMarkdown(md: string): string {
  const wrapped = wrapLooseJsonBlocks(md);
  const html = marked.parse(normalizeThematicBreaks(wrapped));
  return typeof html === 'string' ? html : '';
}

/* ──────────────────── Types ──────────────────── */

interface HistoryItem {
  traceId: string;
  taskId: string;
  taskName: string;
  query: string;
  answer: string;
  agentName: string;
  sessionId: string;
  timestamp?: string;
  updatedAt?: string;
  feedback?: string;
  reportId?: string;
  reportVersion?: number;
  totalReportVersions?: number;
  reportFeedback?: string; // 'useful' | 'not_useful' | null
  /** 运行模式：scheduled=正式(定时) / manual=试跑 / burst=持续触发 */
  runMode?: 'scheduled' | 'manual' | 'burst' | string;
  /** 服务端记录的执行耗时（毫秒），优先于 updatedAt-timestamp 计算 */
  durationMs?: number | null;
  /** 反馈来源：auto=系统自动反馈 / manual=人工反馈；未采纳为空 */
  adoptionSource?: 'auto' | 'manual' | string;
}

interface TaskOption {
  id: string;
  name: string;
}

/* ──────────────────── Styles ──────────────────── */

const v = (name: string) => `var(${name})`;
const { RangePicker } = DatePicker;
const PAGE_SIZE = 20;
const STORAGE_KEY_RANGE = 'atticus_inspection_history_range';
/** 超过此字符数或行数时，巡检指令默认收起 */
const INSTRUCTION_COLLAPSE_CHARS = 240;
const INSTRUCTION_COLLAPSE_LINES = 6;
const INSTRUCTION_COLLAPSED_MAX_HEIGHT_PX = 132;

function instructionNeedsCollapse(query: string): boolean {
  const q = (query || '').trim();
  if (!q) return false;
  if (q.length > INSTRUCTION_COLLAPSE_CHARS) return true;
  return q.split(/\r?\n/).length > INSTRUCTION_COLLAPSE_LINES;
}
const DISCUSS_POLL_INTERVAL_MS = 4000;
/** 选中「执行中」任务时轮询详情的间隔 */
const EXECUTION_POLL_INTERVAL_MS = 3000;

const S: Record<string, CSSProperties> = {
  page: {
    display: 'flex',
    flexDirection: 'column',
    height: 'calc(100vh - 64px)',
    backgroundColor: '#f5f6fa',
    overflow: 'hidden',
  },
  filterBar: {
    display: 'flex',
    alignItems: 'center',
    gap: '12px',
    padding: '12px 20px',
    borderBottom: '1px solid #e8e8e8',
    backgroundColor: '#fff',
    flexShrink: '0',
    flexWrap: 'wrap',
  },
  filterLabel: {
    fontSize: '13px',
    color: 'rgba(0,0,0,0.55)',
    fontWeight: '500',
    whiteSpace: 'nowrap',
    display: 'inline-flex',
    alignItems: 'center',
    gap: '4px',
  },
  content: {
    flex: '1',
    display: 'flex',
    overflow: 'hidden',
  },
  leftPanel: {
    width: '340px',
    minWidth: '280px',
    borderRight: '1px solid #e8e8e8',
    display: 'flex',
    flexDirection: 'column',
    backgroundColor: '#fff',
  },
  leftHeader: {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    padding: '14px 16px 10px',
    borderBottom: '1px solid #f0f0f0',
  },
  leftTitle: {
    fontSize: '14px',
    fontWeight: '600',
    color: 'rgba(0,0,0,0.85)',
  },
  leftCount: {
    fontSize: '12px',
    color: 'rgba(0,0,0,0.35)',
  },
  listWrap: {
    flex: '1',
    overflowY: 'auto',
    padding: '8px 0',
  },
  card: {
    padding: '12px 16px',
    cursor: 'pointer',
    borderBottom: '1px solid #f5f5f5',
    transition: 'background .15s',
  },
  cardActive: {
    backgroundColor: 'rgba(108, 92, 231, 0.06)',
    borderLeft: '3px solid rgba(108, 92, 231, 0.5)',
    paddingLeft: '13px',
  },
  cardHover: {
    backgroundColor: '#fafafa',
  },
  cardTitle: {
    fontSize: '13px',
    fontWeight: '500',
    color: 'rgba(0,0,0,0.85)',
    overflow: 'hidden',
    textOverflow: 'ellipsis',
    whiteSpace: 'nowrap',
  },
  cardMeta: {
    display: 'flex',
    alignItems: 'center',
    gap: '8px',
    marginTop: '4px',
    fontSize: '12px',
    color: 'rgba(0,0,0,0.45)',
  },
  paginationBar: {
    padding: '8px 16px',
    borderTop: '1px solid #f0f0f0',
    display: 'flex',
    justifyContent: 'center',
  },
  rightPanel: {
    flex: '1',
    display: 'flex',
    flexDirection: 'column',
    overflow: 'hidden',
    position: 'relative',
  },
  rightHeader: {
    padding: '15px 28px 12px',
    borderBottom: '1px solid #f0f0f0',
    backgroundColor: '#fff',
    flexShrink: '0',
  },
  rightHeaderRow: {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: '16px',
    marginBottom: '6px',
  },
  rightTitle: {
    fontSize: '15px',
    fontWeight: '600',
    color: 'rgba(0,0,0,0.85)',
  },
  rightBody: {
    flex: '1',
    overflow: 'auto',
    padding: '20px 24px 40px',
    backgroundColor: '#fafbfc',
  },
  markdownWrap: {
    fontSize: '14px',
    lineHeight: '1.8',
    color: 'rgba(0,0,0,0.75)',
    wordBreak: 'break-word',
  },
  detailInfoBlock: {
    display: 'flex',
    flexWrap: 'wrap',
    gap: '12px 24px',
    marginTop: '12px',
    padding: '12px 14px 12px 16px',
    borderRadius: '8px',
    backgroundColor: 'rgba(148, 163, 184, 0.08)',
    border: '1px solid rgba(148, 163, 184, 0.2)',
    borderLeft: '3px solid rgba(100, 116, 139, 0.6)',
  },
  detailInfoItem: {
    display: 'flex',
    alignItems: 'baseline',
    gap: '6px',
  },
  detailInfoLabel: {
    fontSize: '11px',
    color: '#64748b',
    fontWeight: '600',
    flexShrink: '0',
  },
  detailInfoValue: {
    fontSize: '13px',
    color: '#0f172a',
    fontWeight: '500',
  },
  detailSection: {
    marginBottom: '20px',
  },
  detailSectionTitle: {
    fontSize: '13px',
    fontWeight: '600',
    color: 'rgba(0,0,0,0.65)',
    marginBottom: '8px',
  },
  instructionBlock: {
    padding: '14px 18px',
    background: 'rgba(108, 92, 231, 0.04)',
    border: '1px solid rgba(108, 92, 231, 0.15)',
    borderLeft: '4px solid rgba(108, 92, 231, 0.6)',
    borderRadius: '0 8px 8px 0',
    fontSize: '13px',
    lineHeight: '1.7',
    whiteSpace: 'pre-wrap',
    wordBreak: 'break-word',
    color: 'rgba(0,0,0,0.8)',
  },
  resultCard: {
    backgroundColor: '#fff',
    borderRadius: '10px',
    padding: '28px 32px',
    boxShadow: '0 1px 3px rgba(0,0,0,0.04)',
    border: '1px solid rgba(108, 92, 231, 0.12)',
  },
  reportWrap: {
    position: 'relative',
  },
  reportTraceId: {
    position: 'absolute',
    top: '12px',
    right: '16px',
    fontSize: '11px',
    color: 'rgba(148, 163, 184, 0.45)',
    fontFamily: 'monospace',
    userSelect: 'all',
  },
  emptyState: {
    display: 'flex',
    flexDirection: 'column',
    alignItems: 'center',
    justifyContent: 'center',
    height: '100%',
    gap: '12px',
    color: 'rgba(0,0,0,0.25)',
  },
  emptyIcon: {
    fontSize: '48px',
    color: 'rgba(0,0,0,0.12)',
  },
  emptyText: {
    fontSize: '14px',
  },
  loadingWrap: {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    height: '100%',
  },
  discussFab: {
    position: 'absolute',
    top: '56px',
    right: '44px',
    width: '40px',
    height: '40px',
    borderRadius: '50%',
    backgroundColor: 'transparent',
    color: 'rgba(108, 92, 231, 0.75)',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    cursor: 'pointer',
    boxShadow: 'none',
    border: '1px solid rgba(148, 163, 184, 0.18)',
    transition: 'box-shadow 0.2s ease, background-color 0.2s ease',
    zIndex: 5,
  },
  discussMessageUser: {
    alignSelf: 'flex-end',
    maxWidth: '85%',
    padding: '12px 16px',
    borderRadius: '14px',
    backgroundColor: 'rgba(108, 92, 231, 0.1)',
    fontSize: v('--text-sm'),
    lineHeight: 1.5,
    color: v('--color-black'),
    border: '1px solid rgba(108, 92, 231, 0.2)',
  },
  discussMessageBot: {
    alignSelf: 'flex-start',
    maxWidth: '85%',
    padding: '12px 16px',
    borderRadius: '14px',
    backgroundColor: 'rgba(248, 250, 252, 0.95)',
    fontSize: v('--text-sm'),
    lineHeight: 1.5,
    color: v('--color-black'),
    border: '1px solid rgba(148, 163, 184, 0.15)',
    boxShadow: '0 1px 2px rgba(0,0,0,0.03)',
  },
  discussThinkingWrapper: {
    marginBottom: '8px',
    padding: '8px 12px',
    borderLeft: '2px solid var(--color-primary)',
    borderRadius: '0 var(--radius-sm) var(--radius-sm) 0',
    fontSize: '13px',
    lineHeight: 1.5,
    userSelect: 'none' as const,
  },
  discussThinkingSummary: {
    display: 'flex',
    alignItems: 'flex-start',
    gap: '6px',
  },
  discussThinkingIcon: {
    width: '16px',
    height: '16px',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    flexShrink: 0,
    marginTop: '1px',
  },
  discussThinkingText: {
    flex: 1,
    color: v('--color-black'),
    fontWeight: '500',
    fontSize: '12px',
    overflow: 'hidden',
    textOverflow: 'ellipsis',
    display: '-webkit-box',
    WebkitLineClamp: 2,
    WebkitBoxOrient: 'vertical' as const,
  },
  discussThinkingExpand: {
    flexShrink: 0,
    fontSize: '10px',
    color: v('--color-gray'),
  },
  discussThinkingStatus: {
    fontSize: '11px',
    color: v('--color-gray'),
    paddingLeft: '22px',
    marginTop: '2px',
  },
  discussThinkingDetails: {
    marginTop: '6px',
    paddingTop: '6px',
    paddingLeft: '22px',
    borderTop: `1px solid ${v('--color-border')}`,
  },
  discussThinkingDetailItem: {
    display: 'flex',
    alignItems: 'center',
    gap: '6px',
    padding: '2px 0',
    fontSize: '11px',
    color: v('--color-gray'),
  },
  discussThinkingToolName: {
    fontFamily: v('--font-mono'),
    fontSize: '11px',
    fontWeight: '500',
    color: v('--color-black'),
  },
};

/* ──────────────────── Helpers ──────────────────── */

function formatTime(dateStr?: string): string {
  if (!dateStr) return '';
  const d = dayjs(dateStr);
  if (!d.isValid()) return '';
  const now = dayjs();
  if (d.isSame(now, 'day')) return d.format('HH:mm:ss');
  if (d.isSame(now, 'year')) return d.format('MM-DD HH:mm');
  return d.format('YYYY-MM-DD HH:mm');
}

function formatTimeFull(dateStr?: string): string {
  if (!dateStr) return '—';
  const d = dayjs(dateStr);
  return d.isValid() ? d.format('YYYY-MM-DD HH:mm:ss') : dateStr;
}

/* ──────────────────── Component ──────────────────── */

export default defineComponent({
  name: 'InspectionHistoryPage',
  setup() {
    const route = useRoute();
    const router = useRouter();
    const currentUserMail = ref('');
    fetchCurrentUser().then((u) => { currentUserMail.value = u?.mail ?? ''; }).catch(() => {});

    /* ── Filter state ── */
    const urlTaskId = route.query.taskId as string | undefined;
    const selectedTaskId = ref<string | undefined>(urlTaskId || undefined);
    const selectedRunMode = ref<string | undefined>(undefined);
    const nowShanghai = dayjs.tz(dayjs(), SHANGHAI_TZ);
    const timeRange = ref<[dayjs.Dayjs, dayjs.Dayjs]>([
      nowShanghai.subtract(7, 'day'),
      nowShanghai,
    ]);
    const PRESET_DEFS: Array<{ label: string; value: string; hours?: number; days?: number }> = [
      { label: '最近1小时', value: '1h', hours: 1 },
      { label: '最近6小时', value: '6h', hours: 6 },
      { label: '最近24小时', value: '24h', hours: 24 },
      { label: '最近3天', value: '3d', days: 3 },
      { label: '最近7天', value: '7d', days: 7 },
      { label: '最近30天', value: '30d', days: 30 },
    ];
    const savedRange = typeof localStorage !== 'undefined' ? localStorage.getItem(STORAGE_KEY_RANGE) : null;
    const rangeMode = ref<string>(
      savedRange && (PRESET_DEFS.some((d) => d.value === savedRange) || savedRange === 'custom')
        ? savedRange
        : '7d',
    );
    watch(rangeMode, (val) => {
      if (typeof localStorage !== 'undefined') localStorage.setItem(STORAGE_KEY_RANGE, val);
      if (val !== 'custom') {
        selectedTraceId.value = null;
        detailData.value = null;
        fetchHistory(1);
      }
    });
    watch(timeRange, () => {
      if (rangeMode.value === 'custom') {
        selectedTraceId.value = null;
        detailData.value = null;
        fetchHistory(1);
      }
    });
    const taskOptions = ref<TaskOption[]>([]);
    const tasksLoading = ref(false);

    /* ── List state ── */
    const loading = ref(false);
    const items = ref<HistoryItem[]>([]);
    const total = ref(0);
    const currentPage = ref(1);
    const instructionExpanded = ref(false);
    const selectedTraceId = ref<string | null>(null);
    const hoveredTraceId = ref<string | null>(null);

    /* ── Detail state ── */
    const detailLoading = ref(false);
    const detailData = ref<HistoryItem | null>(null);

    /* ── Report version switching state ── */
    const reportVersions = ref<Array<{ reportId: string; version: number; createdAt?: string; createdBy?: string; agentName?: string; reportFeedback?: string }>>([]);
    const selectedReportId = ref<string | null>(null);
    const reportVersionLoading = ref(false);
    const versionFeedbackMap = ref<Record<string, string | undefined>>({});

    const hasAnyVersionFeedback = () =>
      Object.values(versionFeedbackMap.value).some((v) => v === 'useful' || v === 'not_useful');

    const fetchReportVersions = async (ticketId: string) => {
      try {
        const res = await ReportResource.listVersions({
          params: { ticketId, reportType: 'inspection' },
          hideLoading: true,
        });
        const body = res?.data?.body;
        const vItems = Array.isArray(body?.data) ? body.data : [];
        reportVersions.value = vItems;
        if (vItems.length > 0) {
          selectedReportId.value = vItems[vItems.length - 1].reportId;
        } else {
          selectedReportId.value = null;
        }
        const fbMap: Record<string, string | undefined> = {};
        for (const v of vItems) {
          fbMap[v.reportId] = v.reportFeedback ?? undefined;
        }
        versionFeedbackMap.value = fbMap;
      } catch {
        reportVersions.value = [];
        selectedReportId.value = null;
        versionFeedbackMap.value = {};
      }
    };

    const handleVersionChange = async (reportId: string) => {
      if (!reportId || reportId === selectedReportId.value) return;
      selectedReportId.value = reportId;
      reportVersionLoading.value = true;
      try {
        const res = await ReportResource.getDetail({
          reportId,
          hideLoading: true,
        });
        const body = res?.data?.body;
        if (body && detailData.value) {
          detailData.value = {
            ...detailData.value,
            answer: body.content,
            reportVersion: body.version ?? detailData.value.reportVersion,
            reportId: body.reportId,
            reportFeedback: body.reportFeedback,
            traceId: body.traceId || detailData.value.traceId,
            agentName: body.agentName || detailData.value.agentName,
          };
          versionFeedbackMap.value = { ...versionFeedbackMap.value, [body.reportId]: body.reportFeedback ?? undefined };
        }
      } catch {
        message.error('加载报告版本失败');
      } finally {
        reportVersionLoading.value = false;
      }
    };

    /* ── Discuss drawer state ── */
    const discussDrawerOpen = ref(false);
    const discussDrawerWidth = ref(700);
    const rightPanelRef = ref<HTMLElement | null>(null);
    const discussFabPos = ref({ top: 56, right: 44 });
    const discussFabDragging = ref(false);
    const discussFabJustDragged = ref(false);
    const FAB_SIZE = 40;

    type DiscussMessage = {
      id: string;
      role: 'user' | 'assistant';
      content: string;
      timestamp?: Date;
      traceId?: string;
      isStreaming?: boolean;
      toolCalls?: ToolCall[];
      imageUrls?: string[];
      isSystemNotification?: boolean;
    };
    type DiscussSlot = {
      messages: DiscussMessage[];
      sessionId: string | null;
      hasHistory: boolean;
      pendingTraceId: string | null;
    };
    const discussSlot = ref<DiscussSlot>({
      messages: [],
      sessionId: null,
      hasHistory: false,
      pendingTraceId: null,
    });
    const discussHistoryLoading = ref(false);
    const discussSendLoading = ref(false);
    const discussInputValue = ref('');
    const discussImageUrls = ref<string[]>([]);
    const discussPollTimer = ref<ReturnType<typeof setInterval> | null>(null);
    /** 选中「执行中」任务时轮询详情，直到有 answer 后停止 */
    const executionPollTimer = ref<ReturnType<typeof setInterval> | null>(null);
    const discussDrawerBodyRef = ref<HTMLElement | null>(null);
    const discussUserAtBottom = ref(true);
    const expandedDiscussToolCalls = ref(new Set<string>());
    const DISCUSS_SCROLL_THRESHOLD = 80;

    const countDiscussToolCalls = (toolCalls: ToolCall[]) => {
      let total = 0;
      let completed = 0;
      let runningTool = '';
      let anyRunning = false;
      for (const tc of toolCalls) {
        if (tc.isSubagent && tc.children) {
          for (const child of tc.children) {
            total++;
            if (child.status === 'completed') completed++;
            if (child.status === 'running') {
              runningTool = child.tool;
              anyRunning = true;
            }
          }
        } else if (!tc.isSubagent) {
          total++;
          if (tc.status === 'completed') completed++;
          if (tc.status === 'running') {
            runningTool = tc.tool;
            anyRunning = true;
          }
        }
      }
      return { total, completed, runningTool, anyRunning };
    };

    const groupDiscussToolCalls = (toolCalls: ToolCall[]) => {
      const groups: { tool: string; count: number; status: string }[] = [];
      const map = new Map<string, { count: number; status: string }>();
      const leaves: ToolCall[] = [];
      for (const tc of toolCalls) {
        if (tc.isSubagent && tc.children) leaves.push(...tc.children);
        else if (!tc.isSubagent) leaves.push(tc);
      }
      for (const tc of leaves) {
        const existing = map.get(tc.tool);
        if (existing) {
          existing.count++;
          if (tc.status === 'running') existing.status = 'running';
        } else {
          map.set(tc.tool, { count: 1, status: tc.status });
        }
      }
      map.forEach((info, tool) => groups.push({ tool, ...info }));
      return groups;
    };

    const toggleDiscussToolCalls = (msgId: string) => {
      const s = new Set(expandedDiscussToolCalls.value);
      if (s.has(msgId)) s.delete(msgId);
      else s.add(msgId);
      expandedDiscussToolCalls.value = s;
    };

    const discussFeedbackSet = ref(new Set<string>());
    const discussCopiedId = ref<string | null>(null);
    const copyDiscussMessage = async (msgId: string, content: string) => {
      try {
        await navigator.clipboard.writeText(content);
        discussCopiedId.value = msgId;
        setTimeout(() => {
          if (discussCopiedId.value === msgId) discussCopiedId.value = null;
        }, 1500);
      } catch {
        message.error('复制失败');
      }
    };
    const discussFeedbackLoading = ref<string | null>(null);
    const submitDiscussFeedback = async (traceId: string) => {
      if (discussFeedbackLoading.value) return;
      const isUseful = discussFeedbackSet.value.has(traceId);
      discussFeedbackLoading.value = traceId;
      try {
        await BizResource.submitFeedback({
          traceId,
          feedback: isUseful ? 'none' : 'useful',
        });
        const next = new Set(discussFeedbackSet.value);
        if (isUseful) next.delete(traceId);
        else next.add(traceId);
        discussFeedbackSet.value = next;
      } catch {
        message.error('反馈提交失败');
      } finally {
        discussFeedbackLoading.value = null;
      }
    };

    /* ── 有用反馈（与 request_logs 同步） ── */
    const feedbackSet = ref(new Set<string>());
    const feedbackLoading = ref<string | null>(null);
    const submitFeedback = async (traceId: string) => {
      if (feedbackLoading.value) return;
      const isUseful = feedbackSet.value.has(traceId);
      feedbackLoading.value = traceId;
      try {
        await BizResource.submitFeedback({
          traceId,
          feedback: isUseful ? 'none' : 'useful',
        });
        const next = new Set(feedbackSet.value);
        if (isUseful) next.delete(traceId);
        else next.add(traceId);
        feedbackSet.value = next;
        const item = items.value.find((i) => i.traceId === traceId);
        if (item) item.feedback = isUseful ? undefined : 'useful';
        if (detailData.value?.traceId === traceId) {
          detailData.value = { ...detailData.value, feedback: isUseful ? undefined : 'useful' };
        }
      } catch {
        message.error('反馈提交失败');
      } finally {
        feedbackLoading.value = null;
      }
    };

    /* ── 报告反馈（有用/待改进，与 reports 同步） ── */
    const reportFeedbackLoading = ref<string | null>(null);
    const submitReportFeedback = async (item: HistoryItem, feedback: 'useful' | 'not_useful') => {
      const reportId = item.reportId;
      if (!reportId || reportFeedbackLoading.value) return;
      const isSame = item.reportFeedback === feedback;
      const nextFeedback = isSame ? 'none' : feedback;
      reportFeedbackLoading.value = reportId;
      try {
        await InspectionResource.reportFeedback({ reportId, feedback: nextFeedback, feedbackBy: currentUserMail.value });
        const newVal = nextFeedback === 'none' ? undefined : nextFeedback;

        versionFeedbackMap.value = { ...versionFeedbackMap.value, [reportId]: newVal };

        if (detailData.value?.reportId === reportId) {
          detailData.value = { ...detailData.value, reportFeedback: newVal };
        }

        const anyFb = hasAnyVersionFeedback();
        items.value = items.value.map((historyItem) => (
          historyItem.traceId === item.traceId
            ? { ...historyItem, reportFeedback: anyFb ? (newVal || historyItem.reportFeedback) : undefined }
            : historyItem
        ));
      } catch {
        message.error('操作失败');
      } finally {
        reportFeedbackLoading.value = null;
      }
    };

    const onDiscussBodyScroll = () => {
      const el = discussDrawerBodyRef.value;
      if (el) {
        discussUserAtBottom.value =
          el.scrollTop + el.clientHeight >= el.scrollHeight - DISCUSS_SCROLL_THRESHOLD;
      }
    };

    const scrollDiscussToBottom = (force = false) => {
      if (!force && !discussUserAtBottom.value) return;
      nextTick(() => {
        const el = discussDrawerBodyRef.value;
        if (el) {
          el.scrollTop = el.scrollHeight;
          discussUserAtBottom.value = true;
        }
      });
    };

    const TASK_OPTIONS_PAGE_SIZE = 10;
    let taskSearchTimer: ReturnType<typeof setTimeout> | null = null;

    const fetchTaskOptions = async (keyword?: string) => {
      tasksLoading.value = true;
      try {
        const params: Record<string, any> = { page: 1, pageSize: TASK_OPTIONS_PAGE_SIZE };
        if (keyword && keyword.trim()) params.name = keyword.trim();
        const res = await InspectionResource.listTasks({ params, hideLoading: true });
        const body = res?.data?.body ?? res?.data ?? {};
        const raw = body.data ?? [];
        taskOptions.value = raw.map((t: any) => ({ id: t.id, name: t.name }));
      } catch { taskOptions.value = []; } finally { tasksLoading.value = false; }
    };

    const onTaskSearch = (value: string) => {
      if (taskSearchTimer) clearTimeout(taskSearchTimer);
      taskSearchTimer = setTimeout(() => fetchTaskOptions(value || undefined), 300);
    };

    const fetchHistory = async (page = 1) => {
      loading.value = true;
      try {
        const params: Record<string, any> = { page, pageSize: PAGE_SIZE };
        if (selectedTaskId.value) params.taskId = selectedTaskId.value;
        if (selectedRunMode.value) params.runMode = selectedRunMode.value;
        const presetDef = PRESET_DEFS.find((d) => d.value === rangeMode.value);
        if (presetDef) {
          const n = dayjs.tz(dayjs(), SHANGHAI_TZ);
          const s = presetDef.hours ? n.subtract(presetDef.hours, 'hour') : n.subtract(presetDef.days!, 'day');
          params.startTime = s.valueOf();
          params.endTime = n.valueOf();
        } else {
          const [start, end] = timeRange.value;
          if (start) params.startTime = dayjs.tz(start.format('YYYY-MM-DD HH:mm:ss'), SHANGHAI_TZ).valueOf();
          if (end) params.endTime = dayjs.tz(end.format('YYYY-MM-DD HH:mm:ss'), SHANGHAI_TZ).valueOf();
        }

        const res = await InspectionResource.listHistory({ params, hideLoading: true });
        const body = res?.data?.body ?? res?.data ?? {};
        items.value = (body.data ?? []).map((d: any) => ({
          traceId: d.traceId,
          taskId: d.taskId,
          taskName: d.taskName,
          query: d.query,
          answer: d.answer,
          agentName: d.agentName,
          sessionId: d.sessionId,
          timestamp: d.timestamp,
          updatedAt: d.updatedAt,
          feedback: d.feedback,
          reportFeedback: d.reportFeedback,
          runMode: d.runMode,
          durationMs: d.durationMs ?? null,
          adoptionSource: d.adoptionSource,
        }));
        total.value = body.total ?? 0;
        currentPage.value = page;
        // 同步 request_logs 维度「有用」状态
        const nextSet = new Set<string>();
        items.value.forEach((i) => { if (i.feedback) nextSet.add(i.traceId); });
        feedbackSet.value = nextSet;

        if (items.value.length > 0 && !selectedTraceId.value) {
          selectItem(items.value[0].traceId);
        } else if (items.value.length === 0) {
          selectedTraceId.value = null;
          detailData.value = null;
        }
      } catch { message.error('加载历史记录失败'); } finally { loading.value = false; }
    };

    const selectItem = async (traceId: string) => {
      selectedTraceId.value = traceId;
      clearExecutionPolling();
      // Reset discuss state when switching items
      discussSlot.value = { messages: [], sessionId: null, hasHistory: false, pendingTraceId: null };
      stopDiscussPolling();

      const cached = items.value.find((i) => i.traceId === traceId);
      if (cached) detailData.value = cached;

      try {
        const res = await InspectionResource.getHistoryDetail({ traceId, hideLoading: true });
        const body = res?.data?.body ?? res?.data;
        if (body && selectedTraceId.value === traceId) {
          const record: HistoryItem = {
            traceId: body.traceId,
            taskId: body.taskId,
            taskName: body.taskName,
            query: body.query,
            answer: body.answer,
            agentName: body.agentName,
            sessionId: body.sessionId,
            timestamp: body.timestamp,
            updatedAt: body.updatedAt,
            feedback: body.feedback,
            reportId: body.reportId,
            reportVersion: body.reportVersion,
            totalReportVersions: body.totalReportVersions,
            reportFeedback: body.reportFeedback,
            runMode: body.runMode,
            durationMs: body.durationMs ?? null,
            adoptionSource: body.adoptionSource,
          };
          detailData.value = record;
          items.value = items.value.map((i) =>
            i.traceId === traceId
              ? { ...record, reportFeedback: i.reportFeedback || record.reportFeedback }
              : i,
          );
          if (body.feedback) {
            const next = new Set(feedbackSet.value);
            next.add(traceId);
            feedbackSet.value = next;
          }
          if (!record.answer) startExecutionPolling(traceId);
          fetchReportVersions(traceId);
        }
      } catch {
        if (cached && !cached.answer && selectedTraceId.value === traceId) {
          startExecutionPolling(traceId);
        }
      }
    };

    const handleSearch = () => {
      selectedTraceId.value = null;
      detailData.value = null;
      fetchHistory(1);
    };

    /* ── Discuss ── */
    const clearDiscussPollingTimerOnly = () => {
      if (discussPollTimer.value) {
        clearInterval(discussPollTimer.value);
        discussPollTimer.value = null;
      }
    };

    const stopDiscussPolling = () => {
      clearDiscussPollingTimerOnly();
    };

    const clearExecutionPolling = () => {
      if (executionPollTimer.value) {
        clearInterval(executionPollTimer.value);
        executionPollTimer.value = null;
      }
    };

    const startExecutionPolling = (traceId: string) => {
      clearExecutionPolling();
      executionPollTimer.value = setInterval(async () => {
        try {
          const res = await InspectionResource.getHistoryDetail({ traceId, hideLoading: true });
          const body = res?.data?.body ?? res?.data;
          if (!body) return;
          const record: HistoryItem = {
            traceId: body.traceId,
            taskId: body.taskId,
            taskName: body.taskName,
            query: body.query,
            answer: body.answer,
            agentName: body.agentName,
            sessionId: body.sessionId,
            timestamp: body.timestamp,
            updatedAt: body.updatedAt,
            feedback: body.feedback,
            reportId: body.reportId,
            reportVersion: body.reportVersion,
            totalReportVersions: body.totalReportVersions,
            reportFeedback: body.reportFeedback,
            runMode: body.runMode,
            durationMs: body.durationMs ?? null,
            adoptionSource: body.adoptionSource,
          };
          if (record.answer != null && record.answer !== '') {
            detailData.value = record;
            items.value = items.value.map((i) =>
              i.traceId === traceId
                ? { ...record, reportFeedback: i.reportFeedback || record.reportFeedback }
                : i,
            );
            if (body.feedback) {
              const next = new Set(feedbackSet.value);
              next.add(traceId);
              feedbackSet.value = next;
            }
            clearExecutionPolling();
          }
        } catch {
          /* ignore, keep polling */
        }
      }, EXECUTION_POLL_INTERVAL_MS);
    };

    const mapDiscussEventsToToolCalls = (events: StreamEventDTO[]): ToolCall[] => {
      return events.map((ev) => ({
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
    };

    const buildNestedDiscussToolCalls = (flat: ToolCall[]): ToolCall[] => {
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
        if (tc.parentId && map.has(tc.parentId)) {
          map.get(tc.parentId)!.children!.push(tc);
        } else {
          roots.push(tc);
        }
      }
      return roots;
    };

    const startDiscussPolling = (traceId: string) => {
      clearDiscussPollingTimerOnly();
      discussPollTimer.value = setInterval(async () => {
        try {
          const res = await ChatResource.getPendingTrace({
            params: { traceId },
            hideLoading: true,
          });
          const body = res?.data?.body ?? res?.data;
          const trace = body?.trace;
          if (!trace) return;

          const slot = discussSlot.value;
          const list = slot.messages;
          const lastIdx = list.length - 1;
          const lastMsg = lastIdx >= 0 ? list[lastIdx] : null;

          if (trace.answered && trace.answer != null) {
            stopDiscussPolling();
            if (lastMsg && lastMsg.role === 'assistant' && lastMsg.isStreaming) {
              let toolCalls = lastMsg.toolCalls;
              if (trace.events?.length) {
                const flat = mapDiscussEventsToToolCalls(trace.events);
                toolCalls = buildNestedDiscussToolCalls(flat);
                const markDone = (tcs: ToolCall[]) => {
                  tcs.forEach((tc) => { tc.status = 'completed'; if (tc.children?.length) markDone(tc.children); });
                };
                markDone(toolCalls);
              }
              discussSlot.value = {
                ...slot,
                messages: [...list.slice(0, lastIdx), { ...lastMsg, content: trace.answer, isStreaming: false, toolCalls }],
                pendingTraceId: null,
              };
              scrollDiscussToBottom();
            }
            // Agent 可能通过 write_report 更新了报告，刷新详情面板
            if (detailData.value?.traceId) {
              loadByTraceId(detailData.value.traceId);
            }
            return;
          }

          if (lastMsg && lastMsg.role === 'assistant' && trace.events?.length) {
            const flat = mapDiscussEventsToToolCalls(trace.events);
            const toolCalls = buildNestedDiscussToolCalls(flat);
            discussSlot.value = {
              ...slot,
              messages: [...list.slice(0, lastIdx), { ...lastMsg, toolCalls }],
            };
            scrollDiscussToBottom();
          }
        } catch { /* ignore */ }
      }, DISCUSS_POLL_INTERVAL_MS);
    };

    const fetchDiscussHistory = async () => {
      const detail = detailData.value;
      if (!detail) return;
      discussHistoryLoading.value = true;
      try {
        const res = await ChatResource.getInspectionDiscussHistory({
          params: { ticketId: detail.traceId },
          hideLoading: true,
        });
        const body = res?.data?.body ?? res?.data;
        const raw = body?.messages ?? [];
        const hasHistory = Array.isArray(raw) && raw.length > 0;
        let messages: DiscussMessage[] = raw.map((m: any, idx: number) => ({
          id: m.traceId ? `${m.traceId}-${m.role}` : `discuss-${idx}-${m.role}`,
          role: m.role,
          content: m.content || '',
          timestamp: m.timestamp ? new Date(m.timestamp) : undefined,
          traceId: m.traceId,
          isStreaming: false,
          imageUrls: m.imageUrls || undefined,
          isSystemNotification: m.isSystemNotification || false,
        }));
        let pendingTraceId: string | null = null;
        // 切回来时重新判断：历史最后一条为用户且带 traceId 表示该轮尚未有回复，需轮询
        if (raw.length > 0) {
          const last = raw[raw.length - 1];
          if (last?.role === 'user' && last?.traceId) {
            pendingTraceId = last.traceId;
            messages.push({
              id: `${pendingTraceId}-assistant`,
              role: 'assistant' as const,
              content: '',
              timestamp: new Date(),
              traceId: pendingTraceId ?? undefined,
              isStreaming: true,
              toolCalls: [],
            });
          }
        }
        discussSlot.value = {
          messages,
          sessionId: hasHistory ? (body?.sessionId || (raw[0]?.session_id ?? null)) : null,
          hasHistory,
          pendingTraceId,
        };
        const nextFeedback = new Set(discussFeedbackSet.value);
        (raw as any[]).forEach((m: any) => {
          if (m.traceId && m.feedback) nextFeedback.add(m.traceId);
        });
        discussFeedbackSet.value = nextFeedback;
        if (pendingTraceId) startDiscussPolling(pendingTraceId);
        scrollDiscussToBottom(true);
      } catch {
        discussSlot.value = { messages: [], sessionId: null, hasHistory: false, pendingTraceId: null };
      } finally {
        discussHistoryLoading.value = false;
      }
    };

    const sendDiscussMessage = async () => {
      const query = discussInputValue.value.trim();
      const currentImages = [...discussImageUrls.value];
      const detail = detailData.value;
      const slot = discussSlot.value;
      if (!query && currentImages.length === 0) return;
      if (!detail || discussSendLoading.value || slot.pendingTraceId) return;

      discussSendLoading.value = true;
      discussInputValue.value = '';
      discussImageUrls.value = [];

      try {
        const sessionIdToSend = slot.hasHistory && slot.sessionId ? slot.sessionId : undefined;
        const payload: Record<string, any> = {
          question: query,
          ticketId: detail.traceId,
          source: 'inspection_discuss',
          sessionId: sessionIdToSend,
          agentName: detail.agentName || 'default',
        };
        if (currentImages.length > 0) payload.imageUrls = currentImages;
        const sendRes = await ChatResource.sendMessage(payload);
        const body = sendRes?.data?.body;
        if (!body?.traceId || !body?.sessionId) throw new Error('Invalid response');

        const prevMessages = slot.messages;
        const newMessages: DiscussMessage[] = [
          ...prevMessages,
          {
            id: `${body.traceId}-user`,
            role: 'user',
            content: query,
            timestamp: new Date(),
            traceId: body.traceId,
            imageUrls: currentImages.length > 0 ? currentImages : undefined,
          },
          {
            id: `${body.traceId}-assistant`,
            role: 'assistant',
            content: '',
            timestamp: new Date(),
            traceId: body.traceId,
            isStreaming: true,
            toolCalls: [],
          },
        ];
        discussSlot.value = {
          messages: newMessages,
          sessionId: body.sessionId,
          hasHistory: true,
          pendingTraceId: body.traceId,
        };
        startDiscussPolling(body.traceId);
        scrollDiscussToBottom(true);
      } catch (e: any) {
        console.error('Send discuss message failed:', e);
        const status = e?.response?.data?.status;
        const msg = status?.code === 10003 ? '请等待当前对话完成后再发送' : '发送失败，请重试';
        message.error(msg);
        discussInputValue.value = query;
        discussImageUrls.value = currentImages;
      } finally {
        discussSendLoading.value = false;
      }
    };

    const startDiscussFabDrag = (e: MouseEvent) => {
      e.preventDefault();
      const startMouse = { x: e.clientX, y: e.clientY };
      const startPos = { ...discussFabPos.value };
      const panel = rightPanelRef.value;
      let hasMoved = false;
      const onMove = (moveEvent: MouseEvent) => {
        if (!panel) return;
        const dx = Math.abs(moveEvent.clientX - startMouse.x);
        const dy = Math.abs(moveEvent.clientY - startMouse.y);
        if (dx > 3 || dy > 3) hasMoved = true;
        const rect = panel.getBoundingClientRect();
        const deltaY = moveEvent.clientY - startMouse.y;
        const deltaX = startMouse.x - moveEvent.clientX;
        let newTop = startPos.top + deltaY;
        let newRight = startPos.right + deltaX;
        newTop = Math.max(0, Math.min(rect.height - FAB_SIZE, newTop));
        newRight = Math.max(0, Math.min(rect.width - FAB_SIZE, newRight));
        discussFabPos.value = { top: newTop, right: newRight };
      };
      const onUp = () => {
        discussFabDragging.value = false;
        if (hasMoved) discussFabJustDragged.value = true;
        document.removeEventListener('mousemove', onMove);
        document.removeEventListener('mouseup', onUp);
        document.body.style.cursor = '';
        document.body.style.userSelect = '';
        if (hasMoved) setTimeout(() => { discussFabJustDragged.value = false; }, 100);
      };
      discussFabDragging.value = true;
      document.body.style.cursor = 'grabbing';
      document.body.style.userSelect = 'none';
      document.addEventListener('mousemove', onMove);
      document.addEventListener('mouseup', onUp);
    };

    const openDiscussDrawer = () => {
      discussDrawerOpen.value = true;
      discussUserAtBottom.value = true;
      nextTick(() => {
        const w = rightPanelRef.value?.clientWidth;
        if (typeof w === 'number' && w > 0) discussDrawerWidth.value = Math.round(w * 0.88);
      });
      const slot = discussSlot.value;
      if (slot.pendingTraceId) {
        startDiscussPolling(slot.pendingTraceId);
        return;
      }
      fetchDiscussHistory();
    };

    const handleShare = async () => {
      const data = detailData.value;
      if (!data?.traceId) {
        message.warning('请先选择一条执行记录');
        return;
      }
      const url = `${window.location.origin}/inspection/history?traceId=${encodeURIComponent(data.traceId)}`;
      try {
        await navigator.clipboard.writeText(url);
        message.success('链接已复制到剪贴板');
      } catch {
        const textArea = document.createElement('textarea');
        textArea.value = url;
        textArea.style.position = 'fixed';
        textArea.style.opacity = '0';
        document.body.appendChild(textArea);
        textArea.select();
        try {
          document.execCommand('copy');
          message.success('链接已复制到剪贴板');
        } catch {
          message.error('复制失败，请手动复制链接');
        }
        document.body.removeChild(textArea);
      }
    };

    const loadByTraceId = async (traceId: string) => {
      detailLoading.value = true;
      try {
        const res = await InspectionResource.getHistoryDetail({ traceId, hideLoading: true });
        const body = res?.data?.body ?? res?.data;
        if (!body) {
          message.warning('未找到该执行记录');
          return;
        }
        const record: HistoryItem = {
          traceId: body.traceId,
          taskId: body.taskId,
          taskName: body.taskName,
          query: body.query,
          answer: body.answer,
          agentName: body.agentName,
          sessionId: body.sessionId,
          timestamp: body.timestamp,
          updatedAt: body.updatedAt,
          feedback: body.feedback,
          reportId: body.reportId,
          reportVersion: body.reportVersion,
          totalReportVersions: body.totalReportVersions,
          reportFeedback: body.reportFeedback,
          runMode: body.runMode,
          durationMs: body.durationMs ?? null,
          adoptionSource: body.adoptionSource,
        };
        detailData.value = record;
        selectedTraceId.value = traceId;
        if (body.feedback) {
          const next = new Set(feedbackSet.value);
          next.add(traceId);
          feedbackSet.value = next;
        }
        if (!items.value.some((i) => i.traceId === traceId)) {
          items.value = [record, ...items.value];
          total.value = Math.max(total.value + 1, items.value.length);
        }
        if (!record.answer) startExecutionPolling(traceId);
      } catch {
        message.error('加载执行记录失败');
      } finally {
        detailLoading.value = false;
      }
    };

    /* ── Lifecycle ── */
    onMounted(async () => {
      fetchTaskOptions();
      const urlTraceId = route.query.traceId as string | undefined;
      if (urlTraceId?.trim()) {
        await loadByTraceId(urlTraceId.trim());
      } else {
        fetchHistory(1);
      }
    });

    onUnmounted(() => {
      clearExecutionPolling();
      stopDiscussPolling();
    });

    watch(selectedTraceId, () => {
      instructionExpanded.value = false;
      clearExecutionPolling();
      discussSlot.value = { messages: [], sessionId: null, hasHistory: false, pendingTraceId: null };
      discussInputValue.value = '';
      discussImageUrls.value = [];
      stopDiscussPolling();
    });

    /* ── Render helpers ── */
    const getStatus = (item: HistoryItem) => {
      if (!item.answer) return { label: '执行中', color: 'processing' as const };
      if (item.answer.startsWith('[Error]')) return { label: '失败', color: 'error' as const };
      return { label: '成功', color: 'success' as const };
    };

    const formatDurationMs = (ms: number) => {
      const totalSec = Math.round(ms / 1000);
      if (totalSec < 60) return `${totalSec}s`;
      const totalMin = Math.floor(totalSec / 60);
      const s = totalSec % 60;
      if (totalMin < 60) return s > 0 ? `${totalMin}m${s}s` : `${totalMin}m`;
      const h = Math.floor(totalMin / 60);
      const m = totalMin % 60;
      return m > 0 ? `${h}h${m}m` : `${h}h`;
    };

    /** 巡检历史耗时显示：
     *  1. 优先读 ``durationMs``（服务端 ``request_logs.metadata.duration_ms``）
     *  2. 存量数据无该字段且已完成 → 用 ``updatedAt - timestamp`` 兜底
     *  3. 还在执行中（无 answer）→ 返回 `/`
     */
    const getDuration = (item: HistoryItem) => {
      if (!item.answer) return '/';
      if (typeof item.durationMs === 'number' && item.durationMs > 0) {
        return formatDurationMs(item.durationMs);
      }
      if (!item.timestamp || !item.updatedAt) return '—';
      const start = dayjs(item.timestamp);
      const end = dayjs(item.updatedAt);
      if (!start.isValid() || !end.isValid()) return '—';
      const diffMs = end.valueOf() - start.valueOf();
      if (diffMs <= 0) return '—';
      return formatDurationMs(diffMs);
    };

    const getRunModeTag = (item: HistoryItem) => {
      const mode = item.runMode || 'scheduled';
      if (mode === 'manual') {
        return { label: '试跑', color: 'default' as const };
      }
      if (mode === 'burst') {
        return { label: '持续触发', color: 'orange' as const };
      }
      return { label: '定时', color: 'blue' as const };
    };

    const copyResult = async () => {
      const data = detailData.value;
      if (!data?.answer) return;
      try {
        await navigator.clipboard.writeText(data.answer);
        message.success('结果已复制到剪贴板');
      } catch {
        message.error('复制失败');
      }
    };

    const renderCard = (item: HistoryItem) => {
      const isActive = selectedTraceId.value === item.traceId;
      const isHovered = hoveredTraceId.value === item.traceId;
      const status = getStatus(item);
      const duration = getDuration(item);
      const shouldShowDuration = duration && duration !== '/' && duration !== '—';

      return (
        <div
          key={item.traceId}
          style={{
            ...S.card,
            ...(isActive ? S.cardActive : {}),
            ...(!isActive && isHovered ? S.cardHover : {}),
          }}
          onMouseenter={() => (hoveredTraceId.value = item.traceId)}
          onMouseleave={() => (hoveredTraceId.value = null)}
          onClick={() => selectItem(item.traceId)}
        >
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
            <span style={S.cardTitle}>{item.taskName || item.taskId}</span>
            <span style={{ fontSize: '11px', color: 'rgba(0,0,0,0.35)', flexShrink: '0' }}>{formatTime(item.timestamp)}</span>
          </div>
          <div style={S.cardMeta}>
            <Tag color={status.color} style={{ fontSize: '11px', lineHeight: '18px', padding: '0 4px', margin: 0 }}>{status.label}</Tag>
            {(() => {
              const rm = getRunModeTag(item);
              return (
                <Tag color={rm.color} style={{ fontSize: '11px', lineHeight: '18px', padding: '0 4px', margin: 0 }}>
                  {rm.label}
                </Tag>
              );
            })()}
            {(item.reportFeedback === 'useful' || item.reportFeedback === 'not_useful') && (
              <Tag color="blue" style={{ fontSize: '11px', lineHeight: '18px', padding: '0 4px', margin: 0 }}>
                已反馈
              </Tag>
            )}
            {item.agentName && <Tag color="purple" style={{ fontSize: '11px', lineHeight: '18px', padding: '0 4px', margin: 0 }}>{item.agentName}</Tag>}
            {shouldShowDuration && <span>{duration}</span>}
          </div>
        </div>
      );
    };

    const renderLeftPanel = () => (
      <div style={S.leftPanel}>
        <div style={S.leftHeader}>
          <span style={S.leftTitle}>执行记录</span>
          {total.value > 0 && <span style={S.leftCount}>{total.value} 条</span>}
        </div>

        {loading.value ? (
          <div style={S.loadingWrap}><Spin /></div>
        ) : items.value.length === 0 ? (
          <div style={S.emptyState}>
            <FileTextOutlined style={S.emptyIcon} />
            <span style={S.emptyText}>暂无执行记录</span>
          </div>
        ) : (
          <div style={S.listWrap}>
            {items.value.map((item) => renderCard(item))}
          </div>
        )}

        {!loading.value && total.value > PAGE_SIZE && (
          <div style={S.paginationBar}>
            <Pagination
              current={currentPage.value}
              pageSize={PAGE_SIZE}
              total={total.value}
              showSizeChanger={false}
              size="small"
              onChange={(p: number) => fetchHistory(p)}
            />
          </div>
        )}
      </div>
    );

    const renderRightPanel = () => {
      if (!selectedTraceId.value) {
        return (
          <div style={S.rightPanel}>
            <div style={S.emptyState}>
              <FileTextOutlined style={S.emptyIcon} />
              <span style={S.emptyText}>选择左侧记录查看详情</span>
            </div>
          </div>
        );
      }

      const data = detailData.value;
      if (!data) {
        return (
          <div style={S.rightPanel}>
            <div style={S.loadingWrap}><Spin tip="加载中…" /></div>
          </div>
        );
      }

      const status = getStatus(data);
      const duration = getDuration(data);
      const isPending = status.label === '执行中';
      const answerHtml = data.answer && !data.answer.startsWith('[Error]') ? renderMarkdown(data.answer) : '';

      const infoRows = [
        { label: '执行时间', value: formatTimeFull(data.timestamp) },
        { label: '耗时', value: duration || null },
      ].filter((r) => r.value != null && r.value !== '');

      return (
        <div style={S.rightPanel} ref={rightPanelRef}>
          {/* Header */}
          <div style={S.rightHeader}>
            <div style={S.rightHeaderRow}>
              <div style={{ display: 'flex', alignItems: 'center', gap: '10px', flex: '1', minWidth: 0 }}>
                <span style={S.rightTitle}>{data.taskName || data.taskId}</span>
                {data.agentName && <Tag color="purple">{data.agentName}</Tag>}
              </div>
              <div style={{ display: 'flex', gap: '8px', alignItems: 'center', flexWrap: 'wrap', flex: 1, minWidth: 0, justifyContent: 'flex-end' }}>
                {reportVersions.value.length > 0 && (
                  <div class="flex items-center pl-2 pr-1 py-0.5 rounded-md bg-[#f8fafc] border border-[#e2e8f0] transition-colors hover:bg-[#f1f5f9]">
                    <VersionIcon className="text-[#94a3b8]" size={14} />
                    {reportVersions.value.length > 1 ? (
                      <Select
                        value={selectedReportId.value as any}
                        size="small"
                        bordered={false}
                        style={{ minWidth: '64px', fontSize: '13px', fontWeight: 500, fontFamily: 'monospace', color: '#64748b' }}
                        dropdownMatchSelectWidth={false}
                        loading={reportVersionLoading.value}
                        onChange={(val: any) => handleVersionChange(String(val))}
                        options={reportVersions.value.map((v) => ({
                          label: `v${v.version}`,
                          value: v.reportId,
                        }))}
                      />
                    ) : (
                      <span style={{ fontFamily: 'monospace', fontWeight: 500, color: '#64748b', fontSize: '13px', padding: '0 6px' }}>
                        v{reportVersions.value[0]?.version ?? data.reportVersion}
                      </span>
                    )}
                  </div>
                )}
                {data.reportId && (
                  <span style={{
                    display: 'inline-flex', alignItems: 'center', gap: '2px',
                    border: '1px solid #e8e8e8', borderRadius: '4px', padding: '0 2px',
                    height: '24px',
                  }}>
                    <Tooltip title={data.reportFeedback === 'useful' ? '取消有用' : '有用'}>
                      <Button
                        size="small"
                        type="text"
                        style={{
                          padding: '0 6px', height: '22px', lineHeight: '22px',
                          color: data.reportFeedback === 'useful' ? '#52c41a' : '#8c8c8c',
                        }}
                        loading={reportFeedbackLoading.value === data.reportId}
                        onClick={() => submitReportFeedback(data, 'useful')}
                      >
                        {data.reportFeedback === 'useful' ? <LikeFilled /> : <LikeOutlined />}
                      </Button>
                    </Tooltip>
                    <span style={{ width: '1px', height: '14px', background: '#e8e8e8' }} />
                    <Tooltip title={data.reportFeedback === 'not_useful' ? '取消' : '待改进'}>
                      <Button
                        size="small"
                        type="text"
                        style={{
                          padding: '0 6px', height: '22px', lineHeight: '22px',
                          color: data.reportFeedback === 'not_useful' ? '#fa8c16' : '#8c8c8c',
                        }}
                        loading={reportFeedbackLoading.value === data.reportId}
                        onClick={() => submitReportFeedback(data, 'not_useful')}
                      >
                        {data.reportFeedback === 'not_useful' ? <DislikeFilled /> : <DislikeOutlined />}
                      </Button>
                    </Tooltip>
                  </span>
                )}
                <Button
                  size="small"
                  icon={<CopyOutlined />}
                  onClick={copyResult}
                >
                  复制
                </Button>
                <Button
                  size="small"
                  icon={<ShareAltOutlined />}
                  onClick={handleShare}
                >
                  分享
                </Button>
              </div>
            </div>
            {infoRows.length > 0 && (
              <div style={S.detailInfoBlock}>
                {infoRows.map((r) => (
                  <div key={r.label} style={S.detailInfoItem}>
                    <span style={S.detailInfoLabel}>{r.label}</span>
                    <span style={S.detailInfoValue}>{r.value}</span>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* Body */}
          <div style={S.rightBody}>
            {isPending ? (
              <div style={{ textAlign: 'center', padding: '60px 0', color: 'rgba(0,0,0,0.35)' }}>
                <LoadingOutlined style={{ fontSize: '24px', marginBottom: '12px' }} />
                <div>正在执行中…</div>
              </div>
            ) : (
              <>
                {/* 巡检指令 */}
                <div style={S.detailSection}>
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: '8px', marginBottom: '8px' }}>
                    <div style={{ ...S.detailSectionTitle, marginBottom: 0 }}>巡检指令</div>
                    {instructionNeedsCollapse(data.query || '') && (
                      <Button
                        type="link"
                        size="small"
                        style={{ padding: '0 4px', height: 'auto', fontSize: '12px', flexShrink: 0 }}
                        onClick={() => { instructionExpanded.value = !instructionExpanded.value; }}
                      >
                        {instructionExpanded.value ? '收起' : '展开全文'}
                      </Button>
                    )}
                  </div>
                  <div
                    style={{
                      ...S.instructionBlock,
                      ...(instructionNeedsCollapse(data.query || '') && !instructionExpanded.value
                        ? {
                          maxHeight: `${INSTRUCTION_COLLAPSED_MAX_HEIGHT_PX}px`,
                          overflowY: 'auto',
                          overflowX: 'hidden',
                        }
                        : {}),
                    }}
                  >
                    {data.query || '—'}
                  </div>
                </div>

                {/* 巡检结果 */}
                <div style={S.detailSection}>
                  <div style={S.detailSectionTitle}>巡检结果</div>
                  <div style={S.reportWrap}>
                    {data.traceId && (
                      <div style={{ position: 'absolute', top: '12px', right: '16px', zIndex: 1 }}>
                        <span style={{ fontSize: '11px', color: 'rgba(148, 163, 184, 0.5)', fontFamily: 'monospace', userSelect: 'all', cursor: 'text' }}>{data.traceId}</span>
                      </div>
                    )}
                    <div style={S.resultCard}>
                      {data.answer.startsWith('[Error]')
                        ? <span style={{ color: '#ff4d4f' }}>{data.answer}</span>
                        : <div class="markdown-body inspection-history-md" style={S.markdownWrap} innerHTML={answerHtml} />
                      }
                    </div>
                  </div>
                </div>
              </>
            )}
          </div>

          {/* 可拖动浮标：和我讨论，与告警分析页一致 */}
          {!isPending && !discussDrawerOpen.value && (
            <Tooltip title="和我讨论" placement="left">
              <div
                style={{
                  ...S.discussFab,
                  top: `${discussFabPos.value.top}px`,
                  right: `${discussFabPos.value.right}px`,
                  cursor: discussFabDragging.value ? 'grabbing' : 'pointer',
                }}
                onClick={() => {
                  if (!discussFabJustDragged.value) openDiscussDrawer();
                }}
                onMousedown={startDiscussFabDrag}
                role="button"
                tabindex={0}
                onKeydown={(e: KeyboardEvent) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault();
                    openDiscussDrawer();
                  }
                }}
              >
                <CommentOutlined style={{ fontSize: '18px' }} />
              </div>
            </Tooltip>
          )}
        </div>
      );
    };

    const renderDiscussDrawer = () => {
      const slot = discussSlot.value;
      const msgs = slot.messages;

      return (
        <Drawer
          class="discuss-drawer"
          placement="right"
          width={discussDrawerWidth.value}
          open={discussDrawerOpen.value}
          onClose={() => { discussDrawerOpen.value = false; stopDiscussPolling(); }}
          bodyStyle={{ padding: 0, display: 'flex', flexDirection: 'column', height: '100%' }}
          v-slots={{
            title: () => {
              const detail = detailData.value;
              const name = detail?.taskName || detail?.taskId || '巡检任务';
              const time = formatTime(detail?.timestamp);
              return (
                <div style={{ minWidth: 0 }}>
                  <div style={{ fontSize: '16px', fontWeight: 600, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }} title={name}>
                    {name}
                  </div>
                </div>
              );
            },
            extra: () => {
              const hasRealDiscussion = discussSlot.value.messages.some((m) => m.role === 'user');
              if (!hasRealDiscussion) return null;
              return (
                <Tooltip title="分享讨论">
                  <Button
                    type="text"
                    size="small"
                    icon={<ShareAltOutlined />}
                    style={{ color: 'var(--color-gray)' }}
                    onClick={async () => {
                      const detail = detailData.value;
                      if (!detail?.traceId) return;
                      try {
                        const res = await ChatResource.createShare({
                          shareType: 'inspection_discuss',
                          ticketId: detail.traceId,
                        });
                        const status = res?.data?.status;
                        if (status?.code !== 0) {
                          message.error(status?.detail || '分享失败');
                          return;
                        }
                        const shareUrl = `${window.location.origin}/share/${res.data.body.shareId}`;
                        await navigator.clipboard.writeText(shareUrl);
                        message.success('分享链接已复制到剪贴板');
                      } catch {
                        message.error('分享失败');
                      }
                    }}
                  />
                </Tooltip>
              );
            },
          }}
        >
          {/* Messages */}
          <div
            ref={discussDrawerBodyRef}
            style={{ flex: 1, overflowY: 'auto', padding: '16px', display: 'flex', flexDirection: 'column', gap: '16px' }}
            onScroll={onDiscussBodyScroll}
          >
            {discussHistoryLoading.value ? (
              <div style={{ display: 'flex', justifyContent: 'center', padding: '32px' }}>
                <Spin size="small" />
              </div>
            ) : msgs.length === 0 ? (
              <div style={{ textAlign: 'center', color: 'var(--color-gray)', padding: '40px 0', fontSize: 'var(--text-sm)' }}>
                基于本次巡检结果，向 Agent 提问
              </div>
            ) : (
              msgs.map((msg, idx) => (
                msg.isSystemNotification ? (() => {
                  const lastNl = msg.content.lastIndexOf('\n\n');
                  const body = lastNl > 0 ? msg.content.slice(0, lastNl) : msg.content;
                  const footer = lastNl > 0 ? msg.content.slice(lastNl + 2) : '';
                  return (
                    <div key={msg.id} class="msg-group" style={S.discussMessageBot}>
                      <div
                        class="markdown-body inspection-history-md"
                        style={{ fontSize: 'var(--text-sm)' }}
                        innerHTML={renderMarkdown(body)}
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
                  style={msg.role === 'user' ? S.discussMessageUser : S.discussMessageBot}
                >
                  {msg.role === 'user'
                    ? (
                      <>
                        {msg.imageUrls && msg.imageUrls.length > 0 && (
                          <div style={{ display: 'flex', flexWrap: 'wrap' as const, gap: '6px', marginBottom: msg.content ? '6px' : '0' }}>
                            <Image.PreviewGroup>
                              {msg.imageUrls.map((url: string, i: number) => (
                                <Image
                                  key={i}
                                  src={url}
                                  alt={`图片${i + 1}`}
                                  width={160}
                                  style={{ maxHeight: '160px', borderRadius: 'var(--radius-sm)', objectFit: 'cover' as const, cursor: 'pointer' }}
                                />
                              ))}
                            </Image.PreviewGroup>
                          </div>
                        )}
                        {msg.content}
                      </>
                    )
                    : (
                        <>
                          {msg.toolCalls && msg.toolCalls.length > 0 && (() => {
                            const isExpanded = expandedDiscussToolCalls.value.has(msg.id);
                            const stats = countDiscussToolCalls(msg.toolCalls);
                            const subagent = msg.toolCalls.find((tc) => tc.isSubagent);
                            const summaryText = subagent
                              ? (subagent.agent || subagent.tool)
                                + (subagent.summary ? ` — ${subagent.summary.length > 60 ? subagent.summary.slice(0, 60) + '...' : subagent.summary}` : '')
                              : '工具调用';
                            return (
                              <div style={S.discussThinkingWrapper}>
                                <div
                                  style={{ cursor: 'pointer' }}
                                  onClick={() => toggleDiscussToolCalls(msg.id)}
                                >
                                  <div style={S.discussThinkingSummary}>
                                    <div style={S.discussThinkingIcon}>
                                      {stats.anyRunning
                                        ? <LoadingOutlined style={{ color: 'var(--color-primary)' }} />
                                        : <CheckCircleOutlined style={{ color: 'var(--color-primary)' }} />}
                                    </div>
                                    <div style={S.discussThinkingText}>{summaryText}</div>
                                    {stats.total > 0 && (
                                      <div style={S.discussThinkingExpand}>
                                        {isExpanded ? <DownOutlined /> : <RightOutlined />}
                                      </div>
                                    )}
                                  </div>
                                  <div style={S.discussThinkingStatus}>
                                    {stats.anyRunning
                                      ? (stats.runningTool
                                        ? `正在执行 ${stats.runningTool}` + (stats.total > 1 ? ` · ${stats.completed}/${stats.total}` : '')
                                        : '正在准备...')
                                      : `已完成 ${stats.total} 个步骤`}
                                  </div>
                                  {isExpanded && (
                                    <div style={S.discussThinkingDetails}>
                                      {groupDiscussToolCalls(msg.toolCalls).map((g) => (
                                        <div key={g.tool} style={S.discussThinkingDetailItem}>
                                          <CheckCircleOutlined style={{ fontSize: '10px', color: 'var(--color-primary)', flexShrink: 0 }} />
                                          <span style={S.discussThinkingToolName}>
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
                              class="markdown-body inspection-history-md"
                              style={{ fontSize: 'var(--text-sm)', marginTop: msg.toolCalls?.length ? '8px' : 0 }}
                              innerHTML={renderMarkdown(msg.content)}
                            />
                          ) : msg.isStreaming ? (
                            <div style={{ marginTop: msg.toolCalls?.length ? '8px' : 0, color: 'var(--color-gray)', fontSize: 'var(--text-sm)' }}>
                              <div class="typing-indicator"><span class="dot" /><span class="dot" /><span class="dot" /></div>
                            </div>
                          ) : null}
                          {msg.content && !msg.isStreaming && (
                            <div
                              style={{
                                display: 'flex',
                                alignItems: 'center',
                                marginTop: '6px',
                                gap: '12px',
                                flexWrap: 'wrap',
                              }}
                            >
                              <div
                                class="msg-copy-btn"
                                style={{
                                  display: 'flex',
                                  alignItems: 'center',
                                  gap: '4px',
                                  cursor: 'pointer',
                                  fontSize: '12px',
                                  color: 'var(--color-gray)',
                                  opacity: 0,
                                  transition: 'opacity 0.15s ease',
                                  userSelect: 'none',
                                }}
                                onClick={() => copyDiscussMessage(msg.id, msg.content)}
                              >
                                {discussCopiedId.value === msg.id
                                  ? <><CheckOutlined style={{ fontSize: '12px', color: 'var(--color-primary)' }} /> <span style={{ color: 'var(--color-primary)' }}>已复制</span></>
                                  : <CopyOutlined style={{ fontSize: '12px' }} />}
                              </div>
                              {idx !== 0 && msg.traceId && (
                                <div
                                  class={discussFeedbackSet.value.has(msg.traceId) ? 'msg-feedback-done' : 'msg-copy-btn'}
                                  style={{
                                    display: 'flex',
                                    alignItems: 'center',
                                    gap: '4px',
                                    cursor: discussFeedbackLoading.value === msg.traceId ? 'wait' : 'pointer',
                                    fontSize: '12px',
                                    color: discussFeedbackSet.value.has(msg.traceId) ? 'var(--color-primary)' : 'var(--color-gray)',
                                    transition: 'opacity 0.15s ease',
                                    userSelect: 'none',
                                  }}
                                  onClick={() => msg.traceId && submitDiscussFeedback(msg.traceId)}
                                >
                                  {discussFeedbackSet.value.has(msg.traceId)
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
          <div
            style={{
              flexShrink: 0,
              padding: '16px',
              paddingTop: '16px',
              borderTop: '1px solid var(--color-border)',
            }}
          >
            <ChatInput
              value={discussInputValue.value}
              imageUrls={discussImageUrls.value}
              disabled={discussSendLoading.value || !!discussSlot.value.pendingTraceId}
              placeholder="报告有问题，和我讨论一下吧…"
              rows={1}
              onSend={sendDiscussMessage}
              onValueChange={(val: string) => { discussInputValue.value = val; }}
              onImageUrlsChange={(urls: string[]) => { discussImageUrls.value = urls; }}
            />
          </div>
        </Drawer>
      );
    };

    /* ── Main render ── */
    return () => (
      <div style={S.page}>
        {/* Filter bar */}
        <div style={S.filterBar}>
          <Button
            type="text"
            icon={<LeftOutlined />}
            onClick={() => router.push('/inspection')}
            style={{ marginRight: '4px' }}
          >
            返回
          </Button>

          <span style={S.filterLabel}>
            <SearchOutlined />
            任务
          </span>
          <Select
            v-model:value={selectedTaskId.value}
            placeholder="全部任务，可输入搜索"
            allowClear
            showSearch
            filterOption={false}
            optionFilterProp="label"
            style={{ width: '220px' }}
            loading={tasksLoading.value}
            options={taskOptions.value.map((t) => ({ label: t.name, value: t.id }))}
            onSearch={onTaskSearch}
          />

          <span style={{ ...S.filterLabel, marginLeft: '8px' }}>
            运行模式
          </span>
          <Select
            v-model:value={selectedRunMode.value}
            placeholder="全部"
            allowClear
            style={{ width: '120px' }}
            options={[
              { label: '定时', value: 'scheduled' },
              { label: '试跑', value: 'manual' },
              { label: '持续触发', value: 'burst' },
            ]}
          />

          <span style={{ ...S.filterLabel, marginLeft: '8px' }}>
            <CalendarOutlined />
            时间范围
          </span>
          <Select
            v-model:value={rangeMode.value}
            style={{ width: '140px' }}
            options={[
              ...PRESET_DEFS.map((p) => ({ label: p.label, value: p.value })),
              { label: '自定义', value: 'custom' },
            ]}
          />
          {rangeMode.value === 'custom' && (
            <RangePicker
              v-model:value={timeRange.value}
              showTime={{ format: 'HH:mm' }}
              format="YYYY-MM-DD HH:mm"
              style={{ width: '360px' }}
            />
          )}

          <Button
            type="primary"
            icon={<SearchOutlined />}
            onClick={handleSearch}
            loading={loading.value}
          >
            查询
          </Button>
        </div>

        {/* Content: left list + right detail */}
        <div style={S.content}>
          {renderLeftPanel()}
          {renderRightPanel()}
        </div>

        {/* Discuss drawer */}
        {renderDiscussDrawer()}
      </div>
    );
  },
});
