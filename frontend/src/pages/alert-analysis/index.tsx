import {
  AlertOutlined,
  CalendarOutlined,
  CheckCircleFilled,
  CheckCircleOutlined,
  CheckOutlined,
  CommentOutlined,
  CopyOutlined,
  DislikeFilled,
  DislikeOutlined,
  DownOutlined,
  FileTextOutlined,
  FormOutlined,
  LikeFilled,
  LikeOutlined,
  LinkOutlined,
  LoadingOutlined,
  ReloadOutlined,
  RightOutlined,
  RobotOutlined,
  SearchOutlined,
  ShareAltOutlined,
  TagsOutlined,
  ToolOutlined,
} from '@ant-design/icons-vue';
import {
  Button,
  DatePicker,
  Drawer,
  Image,
  Input,
  Modal,
  Pagination,
  Select,
  Spin,
  Tag,
  Tabs,
  Tooltip,
  message,
} from 'ant-design-vue';
import dayjs from 'dayjs';
import utc from 'dayjs/plugin/utc';
import timezone from 'dayjs/plugin/timezone';
import { computed, defineComponent, nextTick, onMounted, onUnmounted, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { AiSparkIcon, VersionIcon } from '@/components/common-icons';
import { storeToRefs } from 'pinia';

// 配置 dayjs 使用时区插件
dayjs.extend(utc);
dayjs.extend(timezone);

// 中国上海时区
const SHANGHAI_TZ = 'Asia/Shanghai';

/** Rhino 告警处理页：ticketIds 为当前选中工单 ID */
const RHINO_PROCESS_URL_TEMPLATE = 'https://rhino.fintopia.tech/alert/govern/process?ticketIds=';

import AlertAnalysisResource from '@/resources/alert-analysis';
import BizResource from '@/resources/biz';
import { ChatInput } from '@/components/ChatInput';
import ChatResource from '@/resources/chat';
import ReportResource from '@/resources/report';


import type { StreamEventDTO, ToolCall } from '@/pages/console/types';

import TicketProcessForm from './components/TicketProcessForm';
import GroupTagsDrawer from './components/GroupTagsDrawer';
import { renderMarkdown } from './markdown';
import { styles } from './styles';
import { useUserStore } from '@/.max/plugin-layout/user';
import {
  BUSINESS_LINE_TAG_COLOR,
  FREE_TAG_COLOR,
} from '@/constants/business-lines';

/* ──────────────────── Types ──────────────────── */

interface AnalysisItem {
  ticketId: string;
  query: string;
  answer: string;
  agentName?: string;
  traceId?: string;
  version?: string;
  updatedAt?: string;
  timestamp?: string;
  metadata?: Record<string, any>;
  reportStatus?: 'done' | 'pending' | 'none';
  alertLevel?: string;
  feedback?: string;
  reportFeedback?: string;
  ticketProcessStatus?: 'FINISH' | 'PROCESSING' | string;
  /** 分析耗时（毫秒）。分析中/无法计算时为 null，前端不展示 */
  durationMs?: number | null;
}

interface AlertGroup {
  id: string;
  name: string;
}

/* ──────────────────── Helpers ──────────────────── */

const { RangePicker } = DatePicker;
const DEFAULT_TICKET_PAGE_SIZE = 20;
/** 工单列表分页可选每页条数 */
const TICKET_PAGE_SIZE_OPTIONS = ['10', '20', '50', '100'];
const STORAGE_KEY_GROUP = 'atticus_alert_analysis_group';
const STORAGE_KEY_RANGE = 'atticus_alert_analysis_range';
const STORAGE_KEY_FEEDBACK = 'atticus_alert_analysis_feedback';
const STORAGE_KEY_ANALYSIS = 'atticus_alert_analysis_status';
type FeedbackFilter = 'all' | 'feedback' | 'no_feedback';
type AnalysisFilter = 'all' | 'analyzed' | 'not_analyzed';
const POLL_INTERVAL_MS = 4000;

function formatTime(dateStr?: string): string {
  if (!dateStr) return '';
  const d = dayjs(dateStr);
  if (!d.isValid()) return '';
  const now = dayjs();
  if (d.isSame(now, 'day')) return d.format('HH:mm');
  if (d.isSame(now, 'year')) return d.format('MM-DD HH:mm');
  return d.format('YYYY-MM-DD HH:mm');
}

/** 耗时格式化：与巡检历史 (inspection/history) 口径一致：<60s 显示秒，否则分/时。 */
function formatDurationMs(ms: number): string {
  const totalSec = Math.round(ms / 1000);
  if (totalSec < 60) return `${totalSec}s`;
  const totalMin = Math.floor(totalSec / 60);
  const s = totalSec % 60;
  if (totalMin < 60) return s > 0 ? `${totalMin}m${s}s` : `${totalMin}m`;
  const h = Math.floor(totalMin / 60);
  const m = totalMin % 60;
  return m > 0 ? `${h}h${m}m` : `${h}h`;
}

function truncate(text: string, max = 80): string {
  if (!text) return '';
  return text.length > max ? text.slice(0, max) + '…' : text;
}

/** 规则名：仅从 metadata.configName 取，绝不展示 request_log 的 query */
function getAlertName(item: AnalysisItem): string {
  return truncate(item?.metadata?.configName ?? '', 60) || `#${item?.ticketId ?? ''}`;
}

function reportStatusLabel(status?: string): string {
  switch (status) {
    case 'done':
      return '已出';
    case 'pending':
      return '报告中';
    case 'none':
      return '未出';
    default:
      return '—';
  }
}

function ticketProcessStatusLabel(status?: string): string {
  switch (status) {
    case 'FINISH':
      return '已处理';
    case 'PROCESSING':
      return '未处理';
    default:
      return '';
  }
}

/* ──────────────────── Component ──────────────────── */

export default defineComponent({
  name: 'AlertAnalysisPage',
  setup() {
    const route = useRoute();
    const router = useRouter();

    /* ── Filter state ── */
    const selectedGroup = ref<string | undefined>(undefined);
    const nowShanghai = dayjs.tz(dayjs(), SHANGHAI_TZ);
    const timeRange = ref<[dayjs.Dayjs, dayjs.Dayjs]>([
      nowShanghai.subtract(24, 'hour'),
      nowShanghai
    ]);

    const PRESET_DEFS: Array<{ label: string; value: string; hours?: number; days?: number }> = [
      { label: '最近1小时', value: '1h', hours: 1 },
      { label: '最近6小时', value: '6h', hours: 6 },
      { label: '最近24小时', value: '24h', hours: 24 },
      { label: '最近3天', value: '3d', days: 3 },
      { label: '最近7天', value: '7d', days: 7 },
    ];
    const savedRange = typeof localStorage !== 'undefined' ? localStorage.getItem(STORAGE_KEY_RANGE) : null;
    const rangeMode = ref<string>(
      savedRange && (PRESET_DEFS.some((d) => d.value === savedRange) || savedRange === 'custom')
        ? savedRange
        : '24h',
    );
    watch(rangeMode, (val) => {
      if (typeof localStorage !== 'undefined') localStorage.setItem(STORAGE_KEY_RANGE, val);
      if (val !== 'custom' && selectedGroup.value && !isLoadingByTicketId.value) {
        fetchTickets(1);
      }
    });
    watch(timeRange, () => {
      if (rangeMode.value === 'custom' && selectedGroup.value && !isLoadingByTicketId.value) {
        fetchTickets(1);
      }
    });

    const savedFeedback = typeof localStorage !== 'undefined' ? localStorage.getItem(STORAGE_KEY_FEEDBACK) : null;
    const feedbackFilter = ref<FeedbackFilter>(
      savedFeedback === 'feedback' || savedFeedback === 'no_feedback' ? savedFeedback : 'all',
    );
    watch(feedbackFilter, (val) => {
      if (typeof localStorage !== 'undefined') localStorage.setItem(STORAGE_KEY_FEEDBACK, val);
      if (selectedGroup.value && !isLoadingByTicketId.value) {
        fetchTickets(1);
      }
    });

    const savedAnalysis = typeof localStorage !== 'undefined' ? localStorage.getItem(STORAGE_KEY_ANALYSIS) : null;
    const analysisFilter = ref<AnalysisFilter>(
      savedAnalysis === 'analyzed' || savedAnalysis === 'not_analyzed' ? savedAnalysis : 'all',
    );
    watch(analysisFilter, (val) => {
      if (typeof localStorage !== 'undefined') localStorage.setItem(STORAGE_KEY_ANALYSIS, val);
      if (selectedGroup.value && !isLoadingByTicketId.value) {
        fetchTickets(1);
      }
    });

    const alertGroups = ref<AlertGroup[]>([]);
    const groupsLoading = ref(false);
    const groupTagsDrawerOpen = ref(false);

    /* ── 值班组可编辑映射（成员权限，头部 + Drawer 共用） ── */
    const editableGroupMap = ref<Record<string, boolean>>({});

    const fetchEditableGroups = async () => {
      try {
        const res = await AlertAnalysisResource.listGroupTagsMembers({ hideLoading: true });
        const body = res?.data?.body ?? res?.data ?? {};
        editableGroupMap.value = (body.editable || {}) as Record<string, boolean>;
      } catch {
        editableGroupMap.value = {};
      }
    };

    const canEditCurrentGroup = computed(
      () => !!selectedGroup.value && !!editableGroupMap.value[String(selectedGroup.value)],
    );

    /* ── 当前值班组业务线 + 标签（头部只读展示） ── */
    const currentGroupLine = ref<string | undefined>(undefined);
    const currentGroupTags = ref<string[]>([]);
    const currentGroupTagsLoading = ref(false);

    const fetchCurrentGroupTags = async (groupId?: string) => {
      if (!groupId) {
        currentGroupLine.value = undefined;
        currentGroupTags.value = [];
        return;
      }
      currentGroupTagsLoading.value = true;
      try {
        const res = await AlertAnalysisResource.getGroupTags({
          groupId,
          hideLoading: true,
        });
        const code = res?.data?.status?.code;
        const body = res?.data?.body ?? res?.data ?? {};
        // 该组无记录时后端返回 code != 0，视为空
        const ok = code === 0 || code === undefined;
        currentGroupLine.value = ok ? (body.business_line || undefined) : undefined;
        currentGroupTags.value = ok ? (body.tags || []) : [];
      } catch {
        currentGroupLine.value = undefined;
        currentGroupTags.value = [];
      } finally {
        currentGroupTagsLoading.value = false;
      }
    };

    /* ── Ticket list state ── */
    const loading = ref(false);
    const tickets = ref<AnalysisItem[]>([]);
    const total = ref(0);
    const currentPage = ref(1);
    const ticketPageSize = ref(DEFAULT_TICKET_PAGE_SIZE);
    const selectedTicketId = ref<string | null>(null);
    const hoveredTicketId = ref<string | null>(null);
    const ticketSearchKeyword = ref('');

    /* ── Detail state ── */
    const detailLoading = ref(false);
    const detailData = ref<AnalysisItem | null>(null);
    const feedbackSet = ref(new Set<string>());
    const feedbackLoading = ref<string | null>(null);
    const reanalyzing = ref(false);

    /* ── Report-level feedback (有用/待改进) ── */
    const reportFeedbackLoading = ref<string | null>(null);

    /* ── Report version switching state ── */
    const reportVersions = ref<Array<{ reportId: string; version: number; createdAt?: string; createdBy?: string; agentName?: string; reportFeedback?: string }>>([]);
    const selectedReportId = ref<string | null>(null);
    const reportVersionLoading = ref(false);
    /** 正在重新分析的工单 ID，用于切换工单时只对当前工单显示「分析中」 */
    const reanalyzingTicketId = ref<string | null>(null);
    const pollingTimer = ref<ReturnType<typeof setInterval> | null>(null);
    const isLoadingByTicketId = ref(false); // 标记是否正在通过 ticketId 加载页面

    /* ── Ticket form detail state ── */
    const ticketFormDetail = ref<any>(null);
    const ticketFormDetailLoading = ref(false);

    const isReportAdopted = computed(() => {
      const data = detailData.value;
      if (!data || !ticketFormDetail?.value) return false;
      return (
        ticketFormDetail?.value?.atticusReportVersion === data.version &&
        ticketFormDetail?.value?.atticusTraceId === data.traceId
      );
    });

    /* ── Agent selection state ── */
    const agentOptions = ref<Array<{ label: string; value: string }>>([]);
    const agentLoading = ref(false);
    const reanalyzeModalVisible = ref(false);
    const tempSelectedAgentName = ref<string | undefined>(undefined);

    /* ── Tab 切换状态 ── */
    const currentTab = ref<'report' | 'form'>('report');

    /* ── Form ref ── */
    const ticketFormRef = ref<any>(null);

    /* ── Discuss drawer state (工单背景对话，与 Agent 广场同款 Drawer) ── */
    const discussDrawerOpen = ref(false);
    /** 抽屉宽度：打开时与右侧报告区同宽 */
    const discussDrawerWidth = ref(800);
    /** 浮标在右侧详情区内的位置（top/right 像素），可拖动，默认在分享按钮下方、稍偏左 */
    const discussFabPos = ref({ top: 56, right: 44 });
    const discussFabDragging = ref(false);
    const discussFabJustDragged = ref(false);
    const rightPanelRef = ref<HTMLElement | null>(null);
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
    /** 按工单维度的讨论数据，展示时只看 selectedTicketId 对应的 slot */
    const discussDataByTicketId = ref<Record<string, DiscussSlot>>({});
    const expandedDiscussToolCalls = ref(new Set<string>());
    const discussHistoryLoading = ref(false);
    const discussSendLoading = ref(false);
    const discussInputValue = ref('');
    const discussImageUrls = ref<string[]>([]);
    const discussPendingTraceId = ref<string | null>(null);
    const discussPendingTicketId = ref<string | null>(null);
    const discussPollTimer = ref<ReturnType<typeof setInterval> | null>(null);
    const discussDrawerBodyRef = ref<HTMLElement | null>(null);
    const { user } = storeToRefs(useUserStore());
    /** 当前选中工单的讨论 slot，展示与发消息都只依赖 selectedTicketId */
    const currentDiscussSlot = computed(() => {
      const tid = selectedTicketId.value;
      return tid ? discussDataByTicketId.value[tid] : undefined;
    });
    const setDiscussSlot = (tid: string, slot: Partial<DiscussSlot> | null) => {
      const next = { ...discussDataByTicketId.value };
      if (slot === null) {
        delete next[tid];
      } else {
        const prev = next[tid];
        next[tid] = {
          messages: prev?.messages ?? [],
          sessionId: prev?.sessionId ?? null,
          hasHistory: prev?.hasHistory ?? false,
          pendingTraceId: prev?.pendingTraceId ?? null,
          ...slot,
        };
      }
      discussDataByTicketId.value = next;
    };
    /** 用户是否在底部（未手动向上滑看历史），用于决定新消息/轮询时是否自动滚到底部 */
    const discussUserAtBottom = ref(true);
    const DISCUSS_SCROLL_THRESHOLD = 80;

    const onDiscussBodyScroll = () => {
      const el = discussDrawerBodyRef.value;
      if (el) {
        discussUserAtBottom.value =
          el.scrollTop + el.clientHeight >= el.scrollHeight - DISCUSS_SCROLL_THRESHOLD;
      }
    };

    /** force: 发消息等明确需要滚到底部；不传则仅当用户本来在底部时才滚，避免打断看历史 */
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

    /* ── Fetch alert groups ── */
    const fetchGroups = async (skipRestoreGroup = false) => {
      groupsLoading.value = true;
      try {
        const res = await AlertAnalysisResource.listGroups({
          hideLoading: true,
        });
        const body = res?.data?.body ?? res?.data ?? {};
        alertGroups.value = Array.isArray(body.data) ? body.data : [];
        // 如果 URL 中有 ticketId，跳过从 localStorage 恢复 groupId（loadPageByTicketId 会设置）
        if (!skipRestoreGroup) {
          const saved = typeof localStorage !== 'undefined' ? localStorage.getItem(STORAGE_KEY_GROUP) : null;
          if (saved && alertGroups.value.some((g) => g.id === saved)) {
            selectedGroup.value = saved;
          }
        }
      } catch {
        // Silently fail — groups are optional
      } finally {
        groupsLoading.value = false;
      }
    };

    /* ── Fetch tickets（必须已选值班组）── */
    const fetchTickets = async (page = 1) => {
      if (!selectedGroup.value) return;
      loading.value = true;
      try {
        const params: Record<string, any> = {
          groupId: selectedGroup.value,
          page,
          pageSize: ticketPageSize.value,
          feedbackFilter: feedbackFilter.value,
          analysisFilter: analysisFilter.value,
        };
        const presetDef = PRESET_DEFS.find((d) => d.value === rangeMode.value);
        if (presetDef) {
          const n = dayjs.tz(dayjs(), SHANGHAI_TZ);
          const s = presetDef.hours ? n.subtract(presetDef.hours, 'hour') : n.subtract(presetDef.days!, 'day');
          params.startTime = s.valueOf();
          params.endTime = n.valueOf();
        } else {
          const [start, end] = timeRange.value;
          if (start) {
            params.startTime = dayjs.tz(start.format('YYYY-MM-DD HH:mm:ss'), SHANGHAI_TZ).valueOf();
          }
          if (end) {
            params.endTime = dayjs.tz(end.format('YYYY-MM-DD HH:mm:ss'), SHANGHAI_TZ).valueOf();
          }
        }

        const res = await AlertAnalysisResource.listTickets({
          params,
          hideLoading: true,
        });
        const body = res?.data?.body ?? res?.data ?? {};
        const list = (Array.isArray(body.data) ? body.data : [])
        // 工单列表按时间倒序（最新在前）
        tickets.value = list.slice().sort((a: AnalysisItem, b: AnalysisItem) => {
          const ta = new Date(a.timestamp || a.updatedAt || 0).getTime();
          const tb = new Date(b.timestamp || b.updatedAt || 0).getTime();
          return tb - ta;
        });
        total.value = body.total ?? 0;
        currentPage.value = page;

        // 优先选择URL参数中的ticketId
        const urlTicketId = route.query.ticketId as string | undefined;
        if (urlTicketId && tickets.value.some((t: AnalysisItem) => t.ticketId === urlTicketId)) {
          // URL中的ticketId在当前页列表中，选中它
          selectTicket(urlTicketId);
        } else if (tickets.value.length > 0) {
          // 没有URL参数或找不到，选择第一个
          selectTicket(tickets.value[0].ticketId);
        } else {
          selectedTicketId.value = null;
          detailData.value = null;
        }
      } catch (e) {
        console.error('Failed to fetch tickets:', e);
        message.error('加载工单列表失败');
      } finally {
        loading.value = false;
      }
    };

    const formatTicketFormDetail = (detail: any) => {
      const formattedDetail = { ...detail };
      ['desc', 'reason', 'reach', 'processing', 'futurePlans'].forEach((field) => {
        formattedDetail[field] = formattedDetail[field] ?? '';
      });
      formattedDetail.responsibleUser = formattedDetail.responsibleUser ?? []
      formattedDetail.ticketId = String(formattedDetail.ticketId);
      formattedDetail.tags = formattedDetail.tags ?? [];
      return formattedDetail;
    }

    /* ── Fetch ticket form detail ── */
    const fetchTicketFormDetail = async (ticketId: string) => {
      if (!ticketId) return;
      ticketFormDetailLoading.value = true;
      try {
        const res = await AlertAnalysisResource.getTicketDetail({
          params: { ticketId },
          hideLoading: true,
        });
        const body = res?.data?.body ?? res?.data;
        if (body) {
          ticketFormDetail.value = {
            ...formatTicketFormDetail(body),
            handler: body.handler?.length ? body.handler : [user.value.mail],
            enableNotify: body.enableNotify ?? true,
          };
        }
      } catch (e) {
        console.error('Failed to fetch ticket detail:', e);
        message.error('加载工单详情失败');
        ticketFormDetail.value = null;
      } finally {
        ticketFormDetailLoading.value = false;
      }
    };

    /* ── Fetch analysis detail ── */
    const fetchDetail = async (ticketId: string) => {
      detailLoading.value = true;
      try {
        const res = await AlertAnalysisResource.getResult({
          params: { ticketId },
          hideLoading: true,
        });
        const body = res?.data?.body ?? res?.data;
        detailData.value = body ?? null;
        if (body?.traceId) {
          const next = new Set(feedbackSet.value);
          if (body.feedback) next.add(body.traceId);
          else next.delete(body.traceId);
          feedbackSet.value = next;
        }
        if (body?.traceId && !body?.answer && selectedTicketId.value === ticketId) {
          startPolling(ticketId);
        }
        if (ticketId) {
          fetchReportVersions(ticketId);
        }
      } catch (e) {
        console.error('Failed to fetch analysis result:', e);
        detailData.value = null;
      } finally {
        detailLoading.value = false;
      }
    };

    const fetchReportVersions = async (ticketId: string) => {
      try {
        const res = await ReportResource.listVersions({
          params: { ticketId, reportType: 'alert_report' },
          hideLoading: true,
        });
        const body = res?.data?.body;
        const items = Array.isArray(body?.data) ? body.data : [];
        reportVersions.value = items;
        if (items.length > 0) {
          selectedReportId.value = items[items.length - 1].reportId;
        } else {
          selectedReportId.value = null;
        }
      } catch {
        reportVersions.value = [];
        selectedReportId.value = null;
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
            version: String(body.version ?? ''),
            traceId: body.traceId || detailData.value.traceId,
            agentName: body.agentName || detailData.value.agentName,
            reportFeedback: body.reportFeedback,
            durationMs: body.durationMs ?? null,
          };
        }
      } catch {
        message.error('加载报告版本失败');
      } finally {
        reportVersionLoading.value = false;
      }
    };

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
        if (detailData.value?.traceId === traceId) {
          detailData.value = { ...detailData.value, feedback: isUseful ? undefined : 'useful' };
        }
      } catch {
        message.error('反馈提交失败');
      } finally {
        feedbackLoading.value = null;
      }
    };

    const submitReportFeedback = async (feedback: 'useful' | 'not_useful') => {
      const reportId = selectedReportId.value;
      if (!reportId || reportFeedbackLoading.value) return;
      const current = detailData.value?.reportFeedback;
      const nextFeedback = current === feedback ? 'none' : feedback;
      reportFeedbackLoading.value = reportId;
      try {
        await ReportResource.reportFeedback({ reportId, feedback: nextFeedback, feedbackBy: user.value?.mail || '' });
        if (detailData.value) {
          detailData.value = {
            ...detailData.value,
            reportFeedback: nextFeedback === 'none' ? undefined : nextFeedback,
          };
        }
        const idx = reportVersions.value.findIndex((v) => v.reportId === reportId);
        if (idx >= 0) {
          reportVersions.value[idx] = {
            ...reportVersions.value[idx],
            reportFeedback: nextFeedback === 'none' ? undefined : nextFeedback,
          };
        }
      } catch {
        message.error('反馈提交失败');
      } finally {
        reportFeedbackLoading.value = null;
      }
    };

    const stopPolling = () => {
      if (pollingTimer.value != null) {
        clearInterval(pollingTimer.value);
        pollingTimer.value = null;
      }
    };

    /** 按 ticketId 轮询 /result，有 answer 时更新详情并停止（/result 始终返回最新一条，无需 traceId 校验） */
    const startPolling = (ticketId: string) => {
      stopPolling();
      pollingTimer.value = setInterval(async () => {
        try {
          const res = await AlertAnalysisResource.getResult({
            params: { ticketId },
            hideLoading: true,
          });
          const body = res?.data?.body ?? res?.data;
          if (!body?.answer) return;
          detailData.value = body;
          if (body.traceId) {
            const next = new Set(feedbackSet.value);
            if (body.feedback) next.add(body.traceId);
            else next.delete(body.traceId);
            feedbackSet.value = next;
          }
          stopPolling();
        } catch {
          // ignore network errors, keep polling
        }
      }, POLL_INTERVAL_MS);
    };

    const selectTicket = (ticketId: string) => {
      selectedTicketId.value = ticketId;
      detailData.value = null; // 切换工单时立即清空，避免沿用上一工单的 isPending/分析中状态
      ticketFormDetail.value = null; // 同时清空表单详情
      fetchDetail(ticketId);
      fetchTicketFormDetail(ticketId);
    };

    const handleSearch = () => {
      currentPage.value = 1;
      fetchTickets(1);
    };

    const onPageChange = (page: number) => fetchTickets(page);

    const onTicketPageSizeChange = (_current: number, size: number) => {
      ticketPageSize.value = size;
      fetchTickets(1);
    };

    const filteredTickets = computed(() => {
      const keyword = ticketSearchKeyword.value.trim().toLowerCase();
      if (!keyword) return tickets.value;
      return tickets.value.filter((item) => {
        const processLabel = ticketProcessStatusLabel(item.ticketProcessStatus);
        const shownTexts = [
          getAlertName(item),
          formatTime(item.timestamp || item.updatedAt),
          `#${item.ticketId}`,
          item.metadata?.appName ?? item.agentName ?? '',
          item.alertLevel ?? '',
          processLabel,
          item.agentName ?? '',
        ];
        return shownTexts
          .join(' ')
          .toLowerCase()
          .includes(keyword);
      });
    });

    /* ── 选择/更换值班组后自动查询 ── */
    watch(selectedGroup, (g, oldG) => {
      if (typeof localStorage !== 'undefined') {
        if (g) localStorage.setItem(STORAGE_KEY_GROUP, g);
        else localStorage.removeItem(STORAGE_KEY_GROUP);
      }
      fetchCurrentGroupTags(g);
      if (!g) {
        tickets.value = [];
        total.value = 0;
        selectedTicketId.value = null;
        detailData.value = null;
        stopPolling();
        return;
      }
      // 如果正在通过 ticketId 加载页面，跳过自动查询
      if (isLoadingByTicketId.value) {
        return;
      }
      // 如果 URL 中有 ticketId，且 groupId 是从 localStorage 恢复的（首次加载），跳过自动查询
      const urlTicketId = route.query.ticketId as string | undefined;
      if (urlTicketId && oldG === undefined && g) {
        // 这是首次加载时从 localStorage 恢复的值，loadPageByTicketId 会处理
        return;
      }
      currentPage.value = 1;
      fetchTickets(1);
    });

    watch(selectedTicketId, () => {
      stopPolling();
      discussInputValue.value = '';
      discussImageUrls.value = [];
      currentTab.value = 'report';
    });

    const handleReanalyzeClick = () => {
      const tid = selectedTicketId.value;
      if (!tid) return;
      
      // 获取当前工单使用的 agentName（从详情数据或列表项中）
      const currentTicketAgentName =
        detailData.value?.agentName ||
        tickets.value.find((t) => t.ticketId === tid)?.agentName;
      
      // 初始化临时选择的 agentName：
      // 1. 优先使用当前工单的 agentName（如果在列表中）
      // 2. 如果当前工单的 agentName 不在列表中，则使用 "default"（如果在列表中）
      // 3. 如果列表中没有 "default"，则使用第一个选项
      if (agentOptions.value.length > 0) {
        let selectedValue: string | undefined = undefined;
        
        // 优先使用当前工单的 agentName
        if (currentTicketAgentName) {
          const found = agentOptions.value.find((opt) => opt.value === currentTicketAgentName);
          if (found) {
            selectedValue = found.value;
          }
        }
        
        // 如果当前工单的 agentName 不在列表中，尝试使用 "default"
        if (!selectedValue) {
          const defaultFound = agentOptions.value.find((opt) => opt.value === 'default');
          if (defaultFound) {
            selectedValue = defaultFound.value;
          }
        }
        
        // 如果都没有，使用第一个选项
        if (!selectedValue) {
          selectedValue = agentOptions.value[0]?.value;
        }
        
        tempSelectedAgentName.value = selectedValue;
      } else {
        tempSelectedAgentName.value = undefined;
      }
      
      reanalyzeModalVisible.value = true;
    };

    const handleReanalyzeConfirm = async () => {
      const tid = selectedTicketId.value;
      if (!tid) return;
      
      reanalyzeModalVisible.value = false;
      reanalyzing.value = true;
      reanalyzingTicketId.value = tid;
      try {
        const res = await AlertAnalysisResource.reanalyze({
          ticketId: tid,
          agentName: tempSelectedAgentName.value,
          hideLoading: true,
        });
        const ok = res?.data?.status?.code === 0;
        if (ok) {
          message.success('已提交重新分析，请稍后刷新查看');
          // 仅当用户未切换工单时才刷新详情并轮询，避免覆盖工单 B 的详情
          if (selectedTicketId.value === tid) {
            await fetchDetail(tid);
            startPolling(tid);
          }
        } else {
          message.error(res?.data?.status?.detail ?? '提交失败');
        }
      } catch (e) {
        console.error('Reanalyze failed:', e);
        message.error('提交重新分析失败');
      } finally {
        reanalyzing.value = false;
        reanalyzingTicketId.value = null;
      }
    };

    const handleReanalyzeCancel = () => {
      reanalyzeModalVisible.value = false;
      tempSelectedAgentName.value = undefined;
    };

    const handleShare = async () => {
      const tid = selectedTicketId.value;
      if (!tid) {
        message.warning('请先选择一个工单');
        return;
      }
      const url = `${window.location.origin}/alert-analysis?ticketId=${tid}`;
      try {
        await navigator.clipboard.writeText(url);
        message.success('链接已复制到剪贴板');
      } catch (e) {
        // 降级方案：使用传统方法
        const textArea = document.createElement('textarea');
        textArea.value = url;
        textArea.style.position = 'fixed';
        textArea.style.opacity = '0';
        document.body.appendChild(textArea);
        textArea.select();
        try {
          document.execCommand('copy');
          message.success('链接已复制到剪贴板');
        } catch (err) {
          message.error('复制失败，请手动复制链接');
        }
        document.body.removeChild(textArea);
      }
    };

    const handleCopyReport = async () => {
      const data = detailData.value;
      if (!data?.answer) {
        message.warning('暂无报告可复制');
        return;
      }
      try {
        await navigator.clipboard.writeText(data.answer);
        message.success('报告已复制到剪贴板');
      } catch {
        const textArea = document.createElement('textarea');
        textArea.value = data.answer;
        textArea.style.position = 'fixed';
        textArea.style.opacity = '0';
        document.body.appendChild(textArea);
        textArea.select();
        try {
          document.execCommand('copy');
          message.success('报告已复制到剪贴板');
        } catch {
          message.error('复制失败');
        }
        document.body.removeChild(textArea);
      }
    };

    /* ── Adopt logic (采纳逻辑) ── */
    const adoptLoading = ref(false);
    const preAdoptSnapshot = ref<Record<string, any> | null>(null);

    const pickDefinedEntries = <T extends Record<string, unknown>>(
      entries: Array<[keyof T, T[keyof T] | undefined]>,
    ) => {
      return Object.fromEntries(entries.filter(([, value]) => value !== undefined)) as Partial<T>;
    };

    const buildAdoptFormData = (body: {
      description?: string | null;
      reasonLabel?: string | null;
      reason?: string | null;
      impact?: string | null;
      process?: string | null;
      improvement?: string | null;
    }) => {
      return pickDefinedEntries<Record<string, any>>([
        ['desc', body.description ?? undefined],
        ['tags', body.reasonLabel ? [body.reasonLabel] : undefined],
        ['reason', body.reason ?? undefined],
        ['reach', body.impact ?? undefined],
        ['processing', body.process ?? undefined],
        ['futurePlans', body.improvement ?? undefined],
      ]);
    };

    const handleAdoptToForm = async () => {
      const data = detailData.value;
      const tid = selectedTicketId.value;
      if (!data?.traceId || !tid) {
        message.warning('缺少必要参数，无法采纳');
        return;
      }

      adoptLoading.value = true;
      try {
        const res = await AlertAnalysisResource.adoptToForm({
          traceId: data.traceId,
          ticketId: tid,
          reasonLabels: ticketFormRef.value?.getReasonTagValues?.() || [],
        });
        const body = res?.data?.body;

        if (!body) {
          message.warning('未获取到可采纳的内容');
          return;
        }
        const currentFormData = ticketFormRef.value?.getFormData?.();

        // 保存当前表单数据和元数据快照
        preAdoptSnapshot.value = {
          formData: currentFormData,
          atticusAgentName: ticketFormDetail.value?.atticusAgentName,
          atticusReportVersion: ticketFormDetail.value?.atticusReportVersion,
          atticusTraceId: ticketFormDetail.value?.atticusTraceId,
        };

        // 构建采纳数据并更新表单
        const adoptData = {
          handler: currentFormData.handler,
          enableNotify: currentFormData.enableNotify,
          ...buildAdoptFormData({...body})
        }
        ticketFormRef.value?.updateFormData?.(adoptData);

        ticketFormDetail.value = {
          ...adoptData,
          atticusAgentName: data?.agentName,
          atticusReportVersion: data?.version,
          atticusTraceId: data?.traceId,
        };

        message.success('已采纳 AI 分析结果到表单');
        currentTab.value = 'form';

        if (detailData.value?.reportFeedback !== 'useful') {
          submitReportFeedback('useful');
        }
      } catch (e) {
        console.error('Adopt failed:', e);
        message.error('采纳失败，请稍后重试');
      } finally {
        adoptLoading.value = false;
      }
    };

    const handleRevokeAdopt = () => {
      if (!preAdoptSnapshot.value) return;

      // 恢复表单数据
      ticketFormRef.value?.updateFormData?.(preAdoptSnapshot.value.formData || {});

      // 恢复元数据
      ticketFormDetail.value = {
        ...(preAdoptSnapshot.value.formData || {}),
        atticusAgentName: preAdoptSnapshot.value.atticusAgentName,
        atticusReportVersion: preAdoptSnapshot.value.atticusReportVersion,
        atticusTraceId: preAdoptSnapshot.value.atticusTraceId,
      };

      preAdoptSnapshot.value = null;
      message.info('已撤回采纳');
    };

    /* ── Discuss drawer: load history (user_id + ticketId + source=alert_discuss) ── */
    const DISCUSS_POLL_INTERVAL_MS = 2000;

    const stopDiscussPolling = () => {
      if (discussPollTimer.value != null) {
        clearInterval(discussPollTimer.value);
        discussPollTimer.value = null;
      }
      discussPendingTraceId.value = null;
      discussPendingTicketId.value = null;
    };

    /** 仅停止轮询定时器，不清空 pending 状态；关闭抽屉时调用，便于再次打开后恢复 */
    const clearDiscussPollingTimerOnly = () => {
      if (discussPollTimer.value != null) {
        clearInterval(discussPollTimer.value);
        discussPollTimer.value = null;
      }
    };

    const fetchDiscussHistory = async () => {
      const tid = selectedTicketId.value;
      if (!tid) return;
      const prevSlot = discussDataByTicketId.value[tid];
      discussHistoryLoading.value = true;
      try {
        const res = await ChatResource.getAlertDiscussHistory({
          params: { ticketId: tid },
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
        // 本工单 slot 里已有进行中的回答，合并回去并恢复轮询
        if (prevSlot?.pendingTraceId) {
          const pendingMsgs = prevSlot.messages.filter((m) => m.traceId === prevSlot.pendingTraceId);
          if (pendingMsgs.length > 0) {
            messages = [...messages, ...pendingMsgs];
            pendingTraceId = prevSlot.pendingTraceId;
          }
        }
        // 切回来时重新判断：历史最后一条为用户且带 traceId 表示该轮尚未有回复，需轮询
        if (pendingTraceId === null && raw.length > 0) {
          const last = raw[raw.length - 1];
          if (last?.role === 'user' && last?.traceId) {
            pendingTraceId = last.traceId;
            messages.push({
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
        setDiscussSlot(tid, {
          messages,
          sessionId: hasHistory ? (body?.sessionId ?? null) : null,
          hasHistory,
          pendingTraceId,
        });
        const nextFeedback = new Set(discussFeedbackSet.value);
        (raw as any[]).forEach((m: any) => {
          if (m.traceId && m.feedback) nextFeedback.add(m.traceId);
        });
        discussFeedbackSet.value = nextFeedback;
        if (pendingTraceId) {
          discussPendingTicketId.value = tid;
          startDiscussPolling(pendingTraceId);
        }
      } catch (e) {
        console.error('Failed to fetch discuss history:', e);
        setDiscussSlot(tid, { messages: [], sessionId: null, hasHistory: false, pendingTraceId: null });
      } finally {
        discussHistoryLoading.value = false;
        if (discussDrawerOpen.value) scrollDiscussToBottom(true);
      }
    };

    /** 将 pendingTrace.events 转为 ToolCall 列表（与会话页一致） */
    const mapDiscussEventsToToolCalls = (events: StreamEventDTO[]): ToolCall[] => {
      const calls: ToolCall[] = [];
      const runMap = new Map<string, ToolCall>();
      for (const evt of events) {
        const runId = evt.run_id || '';
        if (evt.type === 'subagent_start') {
          const tc: ToolCall = {
            id: runId,
            tool: evt.agent ? `${evt.agent}` : 'subagent',
            status: 'running',
            inputSummary: evt.summary || undefined,
            parentId: evt.parent_id || undefined,
            isSubagent: true,
            agent: evt.agent || undefined,
            summary: evt.summary || undefined,
            children: [],
          };
          runMap.set(runId, tc);
          calls.push(tc);
        } else if (evt.type === 'subagent_end') {
          const existing = runMap.get(runId);
          if (existing) existing.status = 'completed';
        } else if (evt.type === 'tool_start') {
          const tc: ToolCall = {
            id: runId,
            tool: evt.tool || 'unknown',
            status: 'running',
            inputSummary: evt.input_summary || undefined,
            parentId: evt.parent_id || undefined,
          };
          runMap.set(runId, tc);
          calls.push(tc);
        } else if (evt.type === 'tool_end') {
          const existing = runMap.get(runId);
          if (existing) {
            existing.status = 'completed';
            existing.result = evt.result_preview || undefined;
          }
        }
      }
      return calls;
    };

    const buildNestedDiscussToolCalls = (flat: ToolCall[]): ToolCall[] => {
      const topLevel: ToolCall[] = [];
      const subagentMap = new Map<string, ToolCall>();
      for (const tc of flat) {
        if (tc.isSubagent) {
          subagentMap.set(tc.id, tc);
          tc.children = [];
        }
      }
      for (const tc of flat) {
        if (tc.parentId && subagentMap.has(tc.parentId)) {
          subagentMap.get(tc.parentId)!.children!.push(tc);
        } else {
          topLevel.push(tc);
        }
      }
      return topLevel;
    };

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

    const startDiscussPolling = (traceId: string) => {
      clearDiscussPollingTimerOnly();
      discussPendingTraceId.value = traceId;
      discussPollTimer.value = setInterval(async () => {
        const tid = discussPendingTicketId.value;
        if (!tid) return;
        try {
          const res = await ChatResource.getPendingTrace({
            params: { traceId: discussPendingTraceId.value! },
            hideLoading: true,
          });
          const body = res?.data?.body ?? res?.data;
          const trace = body?.trace;
          if (!trace) return;

          const slot = discussDataByTicketId.value[tid];
          if (!slot) return;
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
                  tcs.forEach((tc) => {
                    tc.status = 'completed';
                    if (tc.children?.length) markDone(tc.children);
                  });
                };
                markDone(toolCalls);
              }
              setDiscussSlot(tid, {
                messages: [...list.slice(0, lastIdx), { ...lastMsg, content: trace.answer, isStreaming: false, toolCalls }],
                pendingTraceId: null,
              });
              scrollDiscussToBottom();
            }
            // Agent 可能通过 write_report 更新了报告，刷新主面板
            if (selectedTicketId.value === tid) {
              fetchDetail(tid);
            }
            return;
          }

          if (lastMsg && lastMsg.role === 'assistant' && trace.events?.length) {
            const flat = mapDiscussEventsToToolCalls(trace.events);
            const toolCalls = buildNestedDiscussToolCalls(flat);
            setDiscussSlot(tid, {
              messages: [...list.slice(0, lastIdx), { ...lastMsg, toolCalls }],
            });
            scrollDiscussToBottom();
          }
        } catch {
          // ignore
        }
      }, DISCUSS_POLL_INTERVAL_MS);
    };

    const sendDiscussMessage = async () => {
      const query = discussInputValue.value.trim();
      const currentImages = [...discussImageUrls.value];
      const tid = selectedTicketId.value;
      const slot = currentDiscussSlot.value;
      if (!query && currentImages.length === 0) return;
      if (!tid || discussSendLoading.value || slot?.pendingTraceId) return;

      discussSendLoading.value = true;
      discussInputValue.value = '';
      discussImageUrls.value = [];

      try {
        const selectedItem = tickets.value.find((t: AnalysisItem) => t.ticketId === tid) ?? detailData.value;
        const ruleName = selectedItem ? getAlertName(selectedItem) : '';
        const meta = selectedItem?.metadata ?? {};
        const ticketContextLines = [
          ruleName && `规则：${ruleName}`,
          meta.appName && `服务：${meta.appName}`,
          selectedItem?.alertLevel && `级别：${selectedItem.alertLevel}`,
        ].filter(Boolean);
        const sessionIdToSend = slot?.hasHistory && slot?.sessionId ? slot.sessionId : undefined;
        const currentReportAgentName =
          (detailData.value?.agentName || selectedItem?.agentName || '').trim();
        const payload: Record<string, any> = {
          question: query,
          ticketId: tid,
          source: 'alert_discuss',
          sessionId: sessionIdToSend,
          agentName: currentReportAgentName || 'default',
          ticketContext: ticketContextLines.length ? ticketContextLines.join('\n') : undefined,
        };
        if (currentImages.length > 0) payload.imageUrls = currentImages;
        const sendRes = await ChatResource.sendMessage(payload);
        const body = sendRes?.data?.body;
        if (!body?.traceId || !body?.sessionId) throw new Error('Invalid response');

        discussPendingTicketId.value = tid;
        const prevMessages = slot?.messages ?? [];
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
        setDiscussSlot(tid, {
          messages: newMessages,
          sessionId: body.sessionId,
          hasHistory: true,
          pendingTraceId: body.traceId,
        });
        startDiscussPolling(body.traceId);
        scrollDiscussToBottom(true); // 刚发消息，强制滚到底部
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

    const openDiscussDrawer = () => {
      discussDrawerOpen.value = true;
      discussUserAtBottom.value = true;
      nextTick(() => {
        const w = rightPanelRef.value?.clientWidth;
        if (typeof w === 'number' && w > 0) discussDrawerWidth.value = Math.round(w * 0.88);
      });
      const tid = selectedTicketId.value;
      if (!tid) return;
      const slot = discussDataByTicketId.value[tid];
      if (slot?.pendingTraceId) {
        discussPendingTicketId.value = tid;
        startDiscussPolling(slot.pendingTraceId);
        return;
      }
      fetchDiscussHistory();
    };

    const FAB_SIZE = 40;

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

    const closeDiscussDrawer = () => {
      discussDrawerOpen.value = false;
      clearDiscussPollingTimerOnly();
    };

    /* ── Fetch agent options ── */
    const fetchAgentOptions = async () => {
      agentLoading.value = true;
      try {
        const res = await ChatResource.listAgents();
        const body = res?.data?.body ?? {};
        const raw = Array.isArray(body.data) ? body.data : [];
        agentOptions.value = raw.map((item: any) => ({
          label: String(item.label || item.agentName || ''),
          value: String(item.agentName || ''),
        }));
      } catch (e) {
        console.error('Failed to fetch agent options:', e);
      } finally {
        agentLoading.value = false;
      }
    };

    /* ── 通过 ticketId 加载页面信息 ── */
    const loadPageByTicketId = async (ticketId: string) => {
      try {
        isLoadingByTicketId.value = true;
        loading.value = true;
        
        // 直接通过 ticketIds 查询 ticket（不传 groupId，如果 rhino 支持的话）
        const ticketRes = await AlertAnalysisResource.listTickets({
          params: {
            ticketIds: ticketId,
            page: 1,
            pageSize: 1,
          },
          hideLoading: true,
        });
        const ticketBody = ticketRes?.data?.body ?? ticketRes?.data ?? {};
        const ticketItems = Array.isArray(ticketBody.data) ? ticketBody.data : [];
        
        if (ticketItems.length > 0) {
          // 从响应中获取 groupId
          const groupId = ticketBody.groupId;
          if (groupId) {
            // 设置值班组（此时 watch 会被跳过，因为 isLoadingByTicketId 为 true）
            selectedGroup.value = groupId;
          }
          
          // 只显示这一个 ticket
          tickets.value = ticketItems;
          total.value = 1;
          currentPage.value = 1;
          // 选中并加载详情
          selectTicket(ticketId);
        } else {
          // 如果查询不到，至少加载详情
          selectedTicketId.value = ticketId;
          fetchDetail(ticketId);
        }
      } catch (e) {
        console.error('Failed to load page by ticketId:', e);
        message.error('加载页面失败');
      } finally {
        isLoadingByTicketId.value = false;
        loading.value = false;
      }
    };

    watch(
      [selectedTicketId, discussDrawerOpen],
      ([tid, open]) => {
        if (!tid || !open) return;
        const slot = discussDataByTicketId.value[tid];
        if (slot?.pendingTraceId) {
          discussPendingTicketId.value = tid;
          startDiscussPolling(slot.pendingTraceId);
          scrollDiscussToBottom(true);
          return;
        }
        fetchDiscussHistory();
      },
    );

    /* ── Lifecycle ── */
    onMounted(async () => {
      fetchAgentOptions();
      fetchEditableGroups();
      const urlTicketId = route.query.ticketId as string | undefined;
      // 如果 URL 中有 ticketId，先设置标志，避免 watch 触发
      if (urlTicketId) {
        isLoadingByTicketId.value = true;
        // 跳过从 localStorage 恢复 groupId
        fetchGroups(true).then(() => {
          loadPageByTicketId(urlTicketId);
        });
      } else {
        fetchGroups();
      }
    });
    onUnmounted(() => {
      stopPolling();
      stopDiscussPolling();
    });

    /* ══════════════ Sub-renders ══════════════ */

    const openRhinoProcessPage = () => {
      const tid = selectedTicketId.value;
      if (!tid) return;
      const url = `${RHINO_PROCESS_URL_TEMPLATE}${encodeURIComponent(tid)}`;
      window.open(url, '_blank', 'noopener,noreferrer');
    };

    const goToSopHarness = () => {
      const detail = detailData.value;
      const ticket = tickets.value.find((t) => t.ticketId === selectedTicketId.value);
      const currentAgentName =
        detail?.agentName || ticket?.agentName || agentOptions.value[0]?.value || '';
      const sopLink =
        detail?.metadata?.sopLink || ticket?.metadata?.sopLink || '';
      const query: Record<string, string> = { from: 'alert' };
      if (currentAgentName) query.agentName = currentAgentName;
      if (sopLink) query.sopLink = sopLink;
      router.push({ path: '/sop-harness', query });
    };

    const renderGroupTagsInfo = () => {
      if (!selectedGroup.value) return null;
      const hasContent = !!currentGroupLine.value || currentGroupTags.value.length > 0;
      const editable = canEditCurrentGroup.value;
      return (
        <div
          style={{ ...styles.groupTagsRow, cursor: editable ? 'pointer' : 'default' }}
          title={editable ? '点击编辑业务线 / 标签' : undefined}
          onClick={editable ? () => { groupTagsDrawerOpen.value = true; } : undefined}
        >
          <span style={styles.groupTagsLabel}>
            <TagsOutlined style={{ marginRight: '4px' }} />
            业务线 / 标签
          </span>
          <div style={styles.groupTagsChips}>
            {currentGroupTagsLoading.value ? (
              <span style={styles.groupTagsEmpty}>加载中…</span>
            ) : hasContent ? (
              <>
                {!!currentGroupLine.value && (
                  <Tag color={BUSINESS_LINE_TAG_COLOR} style={{ marginInlineEnd: 0 }}>
                    {currentGroupLine.value}
                  </Tag>
                )}
                {currentGroupTags.value.map((t) => (
                  <Tag key={t} color={FREE_TAG_COLOR} style={{ marginInlineEnd: 0 }}>
                    {t}
                  </Tag>
                ))}
                {editable && (
                  <span style={{ color: '#1677ff' }}>点击设置</span>
                )}
              </>
            ) : (
              <span style={styles.groupTagsEmpty}>
                未填业务线
                {editable && (
                  <>
                    {' · '}
                    <span style={{ color: '#1677ff' }}>点击设置</span>
                  </>
                )}
              </span>
            )}
          </div>
        </div>
      );
    };

    const renderFilterBar = () => (
      <div style={styles.headerBar}>
      <div style={styles.filterBar}>
        <span style={styles.filterLabel}>
          <AlertOutlined style={{ marginRight: '4px' }} />
          值班组
        </span>
        <Select
          v-model:value={selectedGroup.value}
          placeholder="请选择值班组"
          allowClear
          showSearch
          optionFilterProp="label"
          filterOption={(input: string, opt: unknown) => {
            const o = opt as { label?: string; value?: string | number | null } | undefined;
            const label = (o?.label ?? '').toLowerCase();
            const value = (o?.value ?? '').toString().toLowerCase();
            const kw = input.trim().toLowerCase();
            return !kw || label.includes(kw) || value.includes(kw);
          }}
          style={{ width: '220px' }}
          loading={groupsLoading.value}
          options={alertGroups.value.map((g) => ({ label: g.name, value: g.id }))}
        />

        <span style={{ ...styles.filterLabel, marginLeft: '8px' }}>
          <CalendarOutlined style={{ marginRight: '4px' }} />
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

        <span style={{ ...styles.filterLabel, marginLeft: '8px' }}>
          <CommentOutlined style={{ marginRight: '4px' }} />
          反馈状态
        </span>
        <Select
          v-model:value={feedbackFilter.value}
          style={{ width: '120px' }}
          options={[
            { label: '全部', value: 'all' },
            { label: '已反馈', value: 'feedback' },
            { label: '未反馈', value: 'no_feedback' },
          ]}
        />

        <span style={{ ...styles.filterLabel, marginLeft: '8px' }}>
          <RobotOutlined style={{ marginRight: '4px' }} />
          分析状态
        </span>
        <Select
          v-model:value={analysisFilter.value}
          style={{ width: '120px' }}
          options={[
            { label: '全部', value: 'all' },
            { label: '已分析', value: 'analyzed' },
            { label: '未分析', value: 'not_analyzed' },
          ]}
        />

        <Button
          type="primary"
          icon={<SearchOutlined />}
          onClick={handleSearch}
          loading={loading.value}
        >
          查询
        </Button>
      </div>
      {renderGroupTagsInfo()}
      </div>
    );

    const renderTicketCard = (item: AnalysisItem) => {
      const isActive = selectedTicketId.value === item.ticketId;
      const isHovered = hoveredTicketId.value === item.ticketId;

      const cardStyle = {
        ...styles.ticketCard,
        ...(isActive ? styles.ticketCardActive : {}),
        ...(!isActive && isHovered ? styles.ticketCardHover : {}),
      };

      const levelStyle =
        item.alertLevel === 'ERROR'
          ? styles.ticketTagError
          : item.alertLevel === 'WARN'
            ? styles.ticketTagWarn
            : item.alertLevel === 'CLEAR'
              ? styles.ticketTagClear
              : null;
      const processStatusLabel = ticketProcessStatusLabel(item.ticketProcessStatus);
      const processStatusStyle =
        item.ticketProcessStatus === 'FINISH'
          ? styles.ticketTagProcessed
          : item.ticketProcessStatus === 'PROCESSING'
            ? styles.ticketTagUnprocessed
            : null;

      return (
        <div
          key={item.ticketId}
          style={cardStyle}
          onMouseenter={() => (hoveredTicketId.value = item.ticketId)}
          onMouseleave={() => (hoveredTicketId.value = null)}
          onClick={() => selectTicket(item.ticketId)}
        >
          <div style={styles.ticketCardHeader}>
            <span style={styles.ticketTitle}>{getAlertName(item)}</span>
            <span style={styles.ticketTime}>
              {formatTime(item.timestamp || item.updatedAt)}
            </span>
          </div>
          <div style={styles.ticketSubtitleRow}>
            <span style={styles.ticketSubtitle}>#{item.ticketId}</span>
            {(item.metadata?.appName ?? item.agentName) && (
              <span style={styles.ticketServiceName} title={item.metadata?.appName ?? item.agentName}>
                {item.metadata?.appName ?? item.agentName}
              </span>
            )}
          </div>
          <div style={styles.ticketMeta}>
            <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
              {item.alertLevel && levelStyle && (
                <span style={{ ...styles.ticketTag, ...levelStyle }}>
                  {item.alertLevel}
                </span>
              )}
              {processStatusLabel && processStatusStyle && (
                <span style={{ ...styles.ticketTag, ...processStatusStyle }}>
                  {processStatusLabel}
                </span>
              )}
            </div>
            {item.agentName && (
              <span style={{ ...styles.ticketTag, ...styles.ticketTagApp }}>
                {item.agentName}
              </span>
            )}
          </div>
        </div>
      );
    };

    const renderLeftPanel = () => (
      <div style={styles.leftPanel}>
        <div style={styles.leftHeader}>
          <span style={styles.leftTitle}>工单列表</span>
          {total.value > 0 && <span style={styles.leftCount}>{total.value} 条</span>}
        </div>
        <div style={styles.leftSearchBar}>
          <Input
            v-model:value={ticketSearchKeyword.value}
            placeholder="搜索当页列表"
            allowClear
            size="small"
            v-slots={{
              prefix: () => <SearchOutlined style={{ color: 'var(--color-gray)' }} />,
            }}
          />
        </div>

        {loading.value ? (
          <div style={styles.loadingWrap}>
            <Spin />
          </div>
        ) : tickets.value.length === 0 ? (
          <div style={styles.emptyState}>
            <FileTextOutlined style={styles.emptyIcon} />
            <span style={styles.emptyText}>
              {selectedGroup.value ? '暂无工单数据' : '请先选择值班组'}
            </span>
          </div>
        ) : filteredTickets.value.length === 0 ? (
          <div style={styles.emptyState}>
            <FileTextOutlined style={styles.emptyIcon} />
            <span style={styles.emptyText}>未找到匹配的工单</span>
          </div>
        ) : (
          <div style={styles.ticketList}>
            {filteredTickets.value.map((item) => renderTicketCard(item))}
          </div>
        )}

        {!loading.value && total.value > 0 && (
          <div style={styles.paginationBar}>
            <Pagination
              current={currentPage.value}
              pageSize={ticketPageSize.value}
              total={total.value}
              showSizeChanger
              pageSizeOptions={TICKET_PAGE_SIZE_OPTIONS}
              showTotal={(t, range) => `${range[0]}-${range[1]} / ${t}`}
              size="small"
              onChange={onPageChange}
              onShowSizeChange={onTicketPageSizeChange}
            />
          </div>
        )}
      </div>
    );

    const renderRightPanel = () => {
      if (!selectedTicketId.value) {
        return (
          <div style={styles.rightPanel}>
            <div style={styles.emptyState}>
              <AlertOutlined style={styles.emptyIcon} />
              <span style={styles.emptyText}>选择左侧工单查看解析详情</span>
            </div>
          </div>
        );
      }

      if (detailLoading.value) {
        return (
          <div style={styles.rightPanel}>
            <div style={styles.loadingWrap}>
              <Spin tip="加载解析结果…" />
            </div>
          </div>
        );
      }

      const data = detailData.value;
      const selectedItem = tickets.value.find((t) => t.ticketId === selectedTicketId.value);
      // 右侧标题和顶部信息一律以列表项（Rhino 返回的数据）为准，保证字段来自 queryAlertVOList
      const titleSource = selectedItem ?? data ?? null;
      const ruleName = titleSource ? getAlertName(titleSource) : `Ticket #${selectedTicketId.value}`;
      const alertLevelVal = selectedItem?.alertLevel ?? titleSource?.metadata?.alertLevel;
      const levelStyle =
        alertLevelVal === 'ERROR'
          ? styles.detailTitleLevelError
          : alertLevelVal === 'WARN'
            ? styles.detailTitleLevelWarn
            : alertLevelVal === 'CLEAR'
              ? styles.detailTitleLevelClear
              : null;

      const meta = selectedItem?.metadata ?? data?.metadata ?? {};
      // 用 body.traceId 判断是否有 request_log；有 log 无 answer 即为分析中
      const hasRequestLog = !!data?.traceId;
      const isPending = hasRequestLog && !data?.answer;
      const hasReportContent = Boolean((data?.answer ?? '').trim());
      const reanalyzingForCurrent = reanalyzing.value && selectedTicketId.value === reanalyzingTicketId.value;
      const reanalyzeBtnDisabled = reanalyzingForCurrent || isPending;

      const triggerTime =
        meta.startTime != null
          ? formatTime(new Date(meta.startTime).toISOString())
          : (selectedItem?.timestamp || selectedItem?.updatedAt)
            ? formatTime(selectedItem?.timestamp || selectedItem?.updatedAt)
            : null;

      const durationText =
        typeof data?.durationMs === 'number' && data.durationMs > 0
          ? formatDurationMs(data.durationMs)
          : null;

      const infoRows = [
        { label: '服务名', value: meta.appName ?? selectedItem?.agentName },
        { label: '触发时间', value: triggerTime },
        { label: '触发次数', value: meta.activeTimes != null ? `${meta.activeTimes} 次` : null },
        { label: '值班人', value: meta.owner },
        { label: '分析耗时', value: durationText },
      ].filter((r) => r.value != null && r.value !== '');

      const renderDetailHeader = () => (
        <div style={styles.detailHeader}>
          <div style={styles.detailHeaderRow}>
            <div style={styles.detailTitleRow}>
              {!!alertLevelVal && !!levelStyle && (
                <span style={{ ...styles.detailTitleLevel, ...levelStyle }}>
                  {alertLevelVal}
                </span>
              )}
              <span style={styles.detailTitleRule}>{ruleName}</span>
            </div>
            <div style={{ display: 'flex', gap: '8px', alignItems: 'center', flexWrap: 'nowrap', flex: 'none', justifyContent: 'flex-end' }}>
              <Button
                type="primary"
                size="small"
                icon={<ReloadOutlined spin={isPending || reanalyzingForCurrent} />}
                loading={reanalyzingForCurrent}
                disabled={reanalyzeBtnDisabled}
                onClick={handleReanalyzeClick}
              >
                {isPending || reanalyzingForCurrent ? '分析中…' : '重新分析'}
              </Button>
              {!!data?.answer && (
                <Button
                  size="small"
                  icon={<CopyOutlined />}
                  onClick={handleCopyReport}
                >
                  复制
                </Button>
              )}
              <Button
                size="small"
                icon={<ShareAltOutlined />}
                onClick={handleShare}
              >
                分享
              </Button>
              <Tooltip title="优化该告警关联的 SOP，使其更适合 LLM 自动执行">
                <Button
                  size="small"
                  icon={<ToolOutlined />}
                  onClick={goToSopHarness}
                >
                  优化 SOP
                </Button>
              </Tooltip>
              <Button
                size="small"
                icon={<LinkOutlined />}
                onClick={openRhinoProcessPage}
              >
                Rhino
              </Button>
            </div>
          </div>
          {infoRows.length > 0 && (
            <div style={styles.detailInfoBlock}>
              {infoRows.map((r) => (
                <div key={r.label} style={styles.detailInfoItem}>
                  <span style={styles.detailInfoLabel}>{r.label}</span>
                  <span style={styles.detailInfoValue}>{r.value}</span>
                </div>
              ))}
            </div>
          )}
        </div>
      );

      const renderReportTab = () => {
        if (!data?.answer) {
          return (
            <div style={styles.emptyState}>
              <FileTextOutlined style={styles.emptyIcon} />
              <span style={styles.emptyText}>
                {isPending ? '报告正在生成中，请稍候…' : '暂无解析结果'}
              </span>
            </div>
          );
        }

        return (
          <div style={styles.detailBody}>
            <div style={styles.reportWrap}>
              <div
                style={styles.markdownCard}
                class="markdown-body alert-analysis-md"
                innerHTML={renderMarkdown(data.answer)}
              />
              {!!data.traceId && (
                <div style={{ position: 'absolute', top: '12px', right: '16px', zIndex: 1 }}>
                  <span style={{ fontSize: '11px', color: 'rgba(148, 163, 184, 0.5)', fontFamily: 'var(--font-mono)', userSelect: 'all', cursor: 'text' }}>{data.traceId}</span>
                </div>
              )}
            </div>
          </div>
        );
      };

      const handleFormSubmitSuccess = () => {
        fetchTicketFormDetail(selectedTicketId.value || '');
        const tid = selectedTicketId.value;
        if (tid) {
          const idx = tickets.value.findIndex((t) => t.ticketId === tid);
          if (idx >= 0) {
            tickets.value[idx] = { ...tickets.value[idx], ticketProcessStatus: 'FINISH' };
          }
        }
      };

      return (
        <div ref={rightPanelRef} style={{ ...styles.rightPanel, position: 'relative' }}>
          {renderDetailHeader()}
          <div class="px-7 pt-2">
            <Tabs
              v-model:activeKey={currentTab.value}
              size="small"
              class="compact-tabs"
              style={{ marginBottom: 0 }}
              v-slots={{
                rightExtra: () => (
                  <div class="flex items-center space-x-2">
                    {currentTab.value === 'report' && reportVersions.value.length > 0 ? (
                      <div class="flex items-center pl-2 pr-1 py-0.5 rounded-md bg-[#f8fafc] border border-[#e2e8f0] transition-colors hover:bg-[#f1f5f9]">
                        <VersionIcon className="text-slate-400" size={14} />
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
                          <span class="font-mono font-medium text-[#64748b] px-1.5" style={{ fontSize: '13px' }}>
                            v{reportVersions.value[0]?.version ?? detailData.value?.version}
                          </span>
                        )}
                      </div>
                    ) : null}
                    {currentTab.value === 'report' && selectedReportId.value && detailData.value?.answer ? (
                      <span style={{
                        display: 'inline-flex', alignItems: 'center', gap: '2px',
                        border: '1px solid #e8e8e8', borderRadius: '4px', padding: '0 2px',
                        height: '24px',
                      }}>
                        <Tooltip title={detailData.value?.reportFeedback === 'useful' ? '取消有用' : '有用'}>
                          <Button
                            size="small"
                            type="text"
                            style={{
                              padding: '0 6px', height: '22px', lineHeight: '22px',
                              color: detailData.value?.reportFeedback === 'useful' ? '#52c41a' : '#8c8c8c',
                            }}
                            loading={reportFeedbackLoading.value === selectedReportId.value}
                            onClick={() => submitReportFeedback('useful')}
                          >
                            {detailData.value?.reportFeedback === 'useful' ? <LikeFilled /> : <LikeOutlined />}
                          </Button>
                        </Tooltip>
                        <span style={{ width: '1px', height: '14px', background: '#e8e8e8' }} />
                        <Tooltip title={detailData.value?.reportFeedback === 'not_useful' ? '取消' : '待改进'}>
                          <Button
                            size="small"
                            type="text"
                            style={{
                              padding: '0 6px', height: '22px', lineHeight: '22px',
                              color: detailData.value?.reportFeedback === 'not_useful' ? '#fa8c16' : '#8c8c8c',
                            }}
                            loading={reportFeedbackLoading.value === selectedReportId.value}
                            onClick={() => submitReportFeedback('not_useful')}
                          >
                            {detailData.value?.reportFeedback === 'not_useful' ? <DislikeFilled /> : <DislikeOutlined />}
                          </Button>
                        </Tooltip>
                      </span>
                    ) : null}
                    {detailData.value?.answer && currentTab.value === 'form'? (
                      !isReportAdopted.value ? (
                        <Button
                          type="primary"
                          size="small"
                          loading={adoptLoading.value}
                          disabled={adoptLoading.value}
                          onClick={handleAdoptToForm}
                          class={adoptLoading.value ? 'bg-[#69b1ff] border-[#69b1ff]' : ''}
                        >
                          {!adoptLoading.value ? <AiSparkIcon className="mr-1" /> : null}
                          {adoptLoading.value ? '正在采纳' : '采纳AI分析到表单'}
                        </Button>
                      ) : (
                        <Button
                          size="small"
                          onClick={handleRevokeAdopt}
                          class="text-xs font-bold bg-[#bbf7d0] border-[#86efac] hover:!bg-[#bbf7d0] hover:!text-[#166534] hover:!border-[#86efac]"
                        >
                          <CheckCircleFilled class="mr-1" />
                          已采纳 · 撤回
                        </Button>
                      )
                    ) : null}
                  </div>
                ),
              }}
            >
              <Tabs.TabPane key="report">
                {{
                  tab: () => (
                    <span class="flex items-center gap-1.5 px-3">
                      <AiSparkIcon className="relative top-[-1px]" />
                      AI 分析报告
                      {isReportAdopted.value ? (
                        <Tag
                          style={{ border: 0, borderRadius: '8px' }}
                          class="flex font-bold items-center text-[11px] text-[#15803d] bg-[#dcfce7]"
                        >
                          <CheckOutlined style={{ marginRight: '3px' }} />
                          已采纳
                        </Tag>
                      ) : null}
                    </span>
                  ),
                }}
              </Tabs.TabPane>
              <Tabs.TabPane key="form">
                {{
                  tab: () => (
                    <span class="flex items-center gap-1.5 px-3">
                      <FormOutlined />
                      处理工单
                    </span>
                  ),
                }}
              </Tabs.TabPane>
            </Tabs>
          </div>
          <div class="flex-1 overflow-y-auto">
            {currentTab.value === 'report' ? (
              renderReportTab()
            ) : (
              <TicketProcessForm
                ref={ticketFormRef}
                ticketId={selectedTicketId.value}
                ticketDetail={ticketFormDetail.value}
                ticketDetailLoading={ticketFormDetailLoading.value || adoptLoading.value}
                onSubmitSuccess={handleFormSubmitSuccess}
                onRefreshTicketDetail={() => fetchTicketFormDetail(selectedTicketId.value || '')}
              />
            )}
          </div>
          {/* 有报告正文时才显示「和我讨论」浮标 */}
          {hasReportContent ? (
            <Tooltip title="和我讨论" placement="left">
              <div
                style={{
                  ...styles.discussFab,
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
          ) : null}
        </div>
      );
    };

    /* ══════════════ Render ══════════════ */

    return () => (
      <div style={styles.container}>
        {renderFilterBar()}
        <GroupTagsDrawer
          open={groupTagsDrawerOpen.value}
          editableMap={editableGroupMap.value}
          defaultSearch={
            alertGroups.value.find((g) => g.id === selectedGroup.value)?.name || ''
          }
          onUpdate:open={(v: boolean) => {
            groupTagsDrawerOpen.value = v;
            // 关闭抽屉后刷新头部当前组标签（可能在抽屉里改过）
            if (!v) fetchCurrentGroupTags(selectedGroup.value);
          }}
        />
        <div style={styles.mainContent}>
          {renderLeftPanel()}
          {renderRightPanel()}
        </div>
        <Modal
          title="重新分析"
          open={reanalyzeModalVisible.value}
          onOk={handleReanalyzeConfirm}
          onCancel={handleReanalyzeCancel}
          confirmLoading={reanalyzing.value}
          okText="确认"
          cancelText="取消"
        >
          <div style={{ padding: '8px 0' }}>
            <div style={{ marginBottom: '12px', color: 'var(--color-gray)' }}>
              请选择用于分析的 Agent：
            </div>
            <Select
              v-model:value={tempSelectedAgentName.value}
              placeholder="选择 Agent"
              style={{ width: '100%' }}
              loading={agentLoading.value}
              options={agentOptions.value}
              allowClear
            />
          </div>
        </Modal>

        {/* 工单讨论抽屉：与 Agent 广场同款 Drawer */}
        <Drawer
          open={discussDrawerOpen.value}
          onClose={closeDiscussDrawer}
          width={discussDrawerWidth.value}
          class="discuss-drawer"
          bodyStyle={{ paddingTop: 0, paddingBottom: 16, display: 'flex', flexDirection: 'column', overflow: 'hidden' }}
          headerStyle={{ paddingBottom: 16, borderBottom: '1px solid var(--color-border)' }}
          footerStyle={{ paddingTop: 16, borderTop: '1px solid var(--color-border)' }}
          v-slots={{
            title: () => {
              const dsSource = tickets.value.find((t: AnalysisItem) => t.ticketId === selectedTicketId.value) ?? detailData.value;
              const dsRuleName = dsSource ? getAlertName(dsSource) : `#${selectedTicketId.value || ''}`;
              return (
                <div style={{ display: 'flex', alignItems: 'center', gap: '12px' }}>
                  <CommentOutlined style={{ fontSize: '20px', color: 'var(--color-primary)' }} />
                  <div style={{ flex: 1, minWidth: 0 }}>
              
                    <div
                      style={{
                        fontSize: '13px',
                        color: 'var(--color-gray)',
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                        whiteSpace: 'nowrap',
                      }}
                      title={dsRuleName}
                    >
                      {dsRuleName}
                    </div>
                  </div>
                </div>
              );
            },
            extra: () => {
              const hasRealDiscussion = (currentDiscussSlot.value?.messages ?? []).some((m) => m.role === 'user');
              if (!hasRealDiscussion) return null;
              return (
                <Tooltip title="分享讨论">
                  <Button
                    type="text"
                    size="small"
                    icon={<ShareAltOutlined />}
                    style={{ color: 'var(--color-gray)' }}
                    onClick={async () => {
                      const tid = selectedTicketId.value;
                      if (!tid) return;
                      try {
                        const res = await ChatResource.createShare({
                          shareType: 'alert_discuss',
                          ticketId: tid,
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
            default: () => (
              <div
                ref={discussDrawerBodyRef}
                onScroll={onDiscussBodyScroll}
                style={{ flex: 1, overflowY: 'auto', padding: '16px 0', display: 'flex', flexDirection: 'column', gap: '16px' }}
              >
                {discussHistoryLoading.value ? (
                  <div style={{ display: 'flex', justifyContent: 'center', padding: '32px' }}>
                    <Spin size="small" />
                  </div>
                ) : (
                  (currentDiscussSlot.value?.messages ?? []).map((msg, idx) => (
                    msg.isSystemNotification ? (() => {
                      const lastNl = msg.content.lastIndexOf('\n\n');
                      const body = lastNl > 0 ? msg.content.slice(0, lastNl) : msg.content;
                      const footer = lastNl > 0 ? msg.content.slice(lastNl + 2) : '';
                      return (
                        <div key={msg.id} class="msg-group" style={styles.discussMessageBot}>
                          <div
                            class="markdown-body"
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
                      style={
                        msg.role === 'user'
                          ? styles.discussMessageUser
                          : styles.discussMessageBot
                      }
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
                                  <div style={styles.discussThinkingWrapper}>
                                    <div
                                      style={{ cursor: 'pointer' }}
                                      onClick={() => toggleDiscussToolCalls(msg.id)}
                                    >
                                      <div style={styles.discussThinkingSummary}>
                                        <div style={styles.discussThinkingIcon}>
                                          {stats.anyRunning
                                            ? <LoadingOutlined style={{ color: 'var(--color-primary)' }} />
                                            : <CheckCircleOutlined style={{ color: 'var(--color-primary)' }} />}
                                        </div>
                                        <div style={styles.discussThinkingText}>{summaryText}</div>
                                        {stats.total > 0 && (
                                          <div style={styles.discussThinkingExpand}>
                                            {isExpanded ? <DownOutlined /> : <RightOutlined />}
                                          </div>
                                        )}
                                      </div>
                                      <div style={styles.discussThinkingStatus}>
                                        {stats.anyRunning
                                          ? (stats.runningTool
                                            ? `正在执行 ${stats.runningTool}` + (stats.total > 1 ? ` · ${stats.completed}/${stats.total}` : '')
                                            : '正在准备...')
                                          : `已完成 ${stats.total} 个步骤`}
                                      </div>
                                      {isExpanded && (
                                        <div style={styles.discussThinkingDetails}>
                                          {groupDiscussToolCalls(msg.toolCalls).map((g) => (
                                            <div key={g.tool} style={styles.discussThinkingDetailItem}>
                                              <CheckCircleOutlined style={{ fontSize: '10px', color: 'var(--color-primary)', flexShrink: 0 }} />
                                              <span style={styles.discussThinkingToolName}>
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
                                  class="markdown-body"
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
            ),
            footer: () => (
              <ChatInput
                value={discussInputValue.value}
                imageUrls={discussImageUrls.value}
                disabled={discussSendLoading.value || !!currentDiscussSlot.value?.pendingTraceId}
                placeholder="报告有问题，和我讨论一下吧…"
                rows={1}
                onSend={sendDiscussMessage}
                onValueChange={(val: string) => { discussInputValue.value = val; }}
                onImageUrlsChange={(urls: string[]) => { discussImageUrls.value = urls; }}
              />
            ),
          }}
        />
      </div>
    );
  },
});
