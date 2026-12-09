import {
  CheckCircleOutlined,
  ClockCircleOutlined,
  DeleteOutlined,
  DownOutlined,
  FileTextOutlined,
  InfoCircleOutlined,
  LinkOutlined,
  LoadingOutlined,
  PlusOutlined,
  RightOutlined,
  RobotOutlined,
  SendOutlined,
  ShareAltOutlined,
  UpOutlined,
} from '@ant-design/icons-vue';
import {
  Button,
  Image,
  Input,
  Modal,
  Segmented,
  Select,
  Spin,
  Tooltip,
  message,
} from 'ant-design-vue';
import { Marked } from 'marked';
import { computed, defineComponent, nextTick, onBeforeUnmount, onMounted, onUnmounted, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';

import { ChatInput } from '@/components/ChatInput';
import ChatResource from '@/resources/chat';
import InspectionResource from '@/resources/inspection';
import SopHarnessResource from '@/resources/sop-harness';

import type { StreamEventDTO, ToolCall } from '@/pages/console/types';

const marked = new Marked({ breaks: true, gfm: true });
const renderMarkdown = (md: string): string => {
  const html = marked.parse(md);
  return typeof html === 'string' ? html : '';
};

const SOP_BEGIN = '<!-- SOP_BEGIN -->';
const SOP_END = '<!-- SOP_END -->';

const extractSopContent = (content: string): string => {
  const endIdx = content.lastIndexOf(SOP_END);
  if (endIdx !== -1) {
    const beginIdx = content.lastIndexOf(SOP_BEGIN, endIdx);
    if (beginIdx !== -1 && beginIdx < endIdx) {
      return content.slice(beginIdx + SOP_BEGIN.length, endIdx).trim();
    }
  }
  return '';
};

/**
 * Scan assistant messages (newest first) and return the first non-empty SOP found.
 * Returns empty string only if no message contains SOP content.
 */
const findLatestSop = (messages: Array<{ role: string; content: string }>): string => {
  for (let i = messages.length - 1; i >= 0; i--) {
    const msg = messages[i];
    if (msg.role !== 'assistant' || !msg.content) continue;
    const sop = extractSopContent(msg.content);
    if (sop) return sop;
  }
  return '';
};

const INSPECTION_BEGIN = '<!-- INSPECTION_INSTRUCTION_BEGIN -->';
const INSPECTION_END = '<!-- INSPECTION_INSTRUCTION_END -->';

const extractInspectionContent = (content: string): string => {
  const endIdx = content.lastIndexOf(INSPECTION_END);
  if (endIdx !== -1) {
    const beginIdx = content.lastIndexOf(INSPECTION_BEGIN, endIdx);
    if (beginIdx !== -1 && beginIdx < endIdx) {
      return content.slice(beginIdx + INSPECTION_BEGIN.length, endIdx).trim();
    }
  }
  return '';
};

const findLatestInspection = (messages: Array<{ role: string; content: string }>): string => {
  for (let i = messages.length - 1; i >= 0; i--) {
    const msg = messages[i];
    if (msg.role !== 'assistant' || !msg.content) continue;
    const body = extractInspectionContent(msg.content);
    if (body) return body;
  }
  return '';
};

function resolveHarnessMode(q: Record<string, unknown>): 'sop' | 'inspection' {
  const mode = String(q.mode || '');
  if (mode === 'inspection') return 'inspection';
  if (mode === 'sop') return 'sop';
  if (String(q.from || '') === 'inspection') return 'inspection';
  return 'sop';
}

/* ──────────────────── Styles ──────────────────── */

const S: Record<string, any> = {
  page: {
    height: 'calc(100vh - 64px)',
    display: 'flex',
    flexDirection: 'column',
    backgroundColor: '#fafafa',
  },
  body: {
    flex: 1,
    display: 'flex',
    gap: '0',
    overflow: 'hidden',
  },
  /* Left panel: config + result */
  leftPanel: {
    flex: 1,
    display: 'flex',
    flexDirection: 'column',
    overflow: 'hidden',
  },
  configBar: {
    padding: '0 28px',
    display: 'flex',
    gap: '12px',
    alignItems: 'center',
    backgroundColor: 'var(--color-white, #fff)',
    borderBottom: '1px solid var(--color-border, #e5e5ea)',
    flexShrink: 0,
    minHeight: '56px',
  },
  configLabel: {
    fontSize: 'var(--text-sm, 14px)',
    color: 'var(--color-gray, #8a8a8e)',
    fontWeight: 500,
    whiteSpace: 'nowrap' as const,
  },
  resultArea: {
    flex: 1,
    overflowY: 'auto',
    padding: '24px',
  },
  emptyResult: {
    display: 'flex',
    flexDirection: 'column',
    alignItems: 'center',
    justifyContent: 'center',
    height: '100%',
    gap: '12px',
    color: '#8c8c8c',
  },
  resultCard: {
    backgroundColor: '#fff',
    borderRadius: '8px',
    border: '1px solid #f0f0f0',
    padding: '24px',
  },
  /* Drag handle between panels */
  dragHandle: {
    width: '5px',
    cursor: 'col-resize',
    backgroundColor: '#f0f0f0',
    transition: 'background-color 0.15s',
    flexShrink: 0,
    position: 'relative' as const,
  },
  /* Right panel: chat */
  rightPanel: {
    display: 'flex',
    flexDirection: 'column',
    backgroundColor: '#fff',
    overflow: 'hidden',
    position: 'relative' as const,
    flexShrink: 0,
  },
  chatHeader: {
    padding: '0 16px',
    borderBottom: '1px solid var(--color-border, #e5e5ea)',
    display: 'flex',
    alignItems: 'center',
    gap: '8px',
    fontWeight: 600,
    fontSize: 'var(--text-sm, 14px)',
    color: '#1a1a2e',
    flexShrink: 0,
    minHeight: '42px',
  },
  chatHeaderActions: {
    marginLeft: 'auto',
    display: 'flex',
    alignItems: 'center',
    gap: '4px',
  },
  headerIconBtn: {
    display: 'inline-flex',
    alignItems: 'center',
    justifyContent: 'center',
    width: '28px',
    height: '28px',
    borderRadius: '6px',
    border: 'none',
    background: 'none',
    cursor: 'pointer',
    color: '#8c8c8c',
    fontSize: '14px',
    transition: 'all 0.15s',
  },
  /* History dropdown */
  historyDropdown: {
    position: 'absolute' as const,
    top: '42px',
    left: '0',
    right: '0',
    maxHeight: '420px',
    backgroundColor: '#fff',
    borderRadius: '0 0 8px 8px',
    boxShadow: '0 6px 16px rgba(0,0,0,0.12)',
    zIndex: 100,
    display: 'flex',
    flexDirection: 'column',
    borderTop: '1px solid #f0f0f0',
    overflow: 'hidden',
  },
  historyList: {
    flex: 1,
    overflow: 'auto',
    padding: '6px 8px',
  },
  chatMessages: {
    flex: 1,
    overflowY: 'auto',
    padding: '16px 20px',
    display: 'flex',
    flexDirection: 'column',
    gap: '16px',
  },
  chatInputArea: {
    padding: '12px 16px',
    borderTop: '1px solid #f0f0f0',
  },
  msgUser: {
    alignSelf: 'flex-end',
    maxWidth: '85%',
    backgroundColor: '#e8f4fd',
    borderRadius: '12px 12px 2px 12px',
    padding: '10px 14px',
    whiteSpace: 'pre-wrap' as const,
    fontSize: '13px',
    lineHeight: '1.6',
    color: '#1a1a2e',
    wordBreak: 'break-word' as const,
  },
  msgAssistant: {
    alignSelf: 'flex-start',
    maxWidth: '90%',
    fontSize: '13px',
    lineHeight: '1.6',
    color: '#1a1a2e',
    wordBreak: 'break-word' as const,
  },
  thinkingWrapper: {
    marginBottom: '8px',
    padding: '8px 12px',
    borderLeft: '2px solid var(--color-primary, #1677ff)',
    borderRadius: '0 6px 6px 0',
    fontSize: '13px',
    lineHeight: '1.5',
    transition: 'background-color 0.15s ease',
    userSelect: 'none' as const,
  },
  thinkingSummary: {
    display: 'flex',
    alignItems: 'flex-start',
    gap: '6px',
  },
  thinkingSummaryIcon: {
    width: '16px',
    height: '16px',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    flexShrink: 0,
    marginTop: '1px',
    fontSize: '12px',
  },
  thinkingSummaryText: {
    flex: 1,
    color: '#1a1a2e',
    fontWeight: 500,
    fontSize: '12px',
    overflow: 'hidden',
    textOverflow: 'ellipsis',
    display: '-webkit-box',
    WebkitLineClamp: 2,
    WebkitBoxOrient: 'vertical' as const,
    lineHeight: '1.4',
  },
  thinkingExpandIcon: {
    flexShrink: 0,
    fontSize: '10px',
    color: '#8c8c8c',
    marginTop: '2px',
    transition: 'transform 0.2s ease',
  },
  thinkingStatus: {
    fontSize: '11px',
    color: '#8c8c8c',
    paddingLeft: '22px',
    marginTop: '2px',
  },
  thinkingDetails: {
    marginTop: '6px',
    paddingTop: '6px',
    paddingLeft: '22px',
    borderTop: '1px solid #f0f0f0',
  },
  thinkingDetailItem: {
    display: 'flex',
    alignItems: 'center',
    gap: '6px',
    padding: '2px 0',
    fontSize: '11px',
    color: '#8c8c8c',
  },
  thinkingToolName: {
    fontFamily: 'monospace',
    fontSize: '11px',
    fontWeight: 500,
    color: '#1a1a2e',
  },
  dateGroup: {
    marginBottom: '8px',
  },
  dateLabel: {
    fontSize: '11px',
    color: '#8c8c8c',
    marginBottom: '4px',
    paddingLeft: '8px',
    letterSpacing: '0.3px',
  },
  sessionItem: {
    display: 'flex',
    alignItems: 'center',
    gap: '6px',
    padding: '8px',
    marginBottom: '2px',
    borderRadius: '6px',
    cursor: 'pointer',
    transition: 'all 0.15s ease',
    position: 'relative' as const,
    overflow: 'hidden' as const,
  },
  sessionItemActive: {
    backgroundColor: '#e6f4ff',
  },
  sessionContent: {
    flex: 1,
    minWidth: 0,
  },
  sessionTitle: {
    fontSize: '13px',
    fontWeight: 500,
    color: '#1a1a2e',
    overflow: 'hidden',
    textOverflow: 'ellipsis',
    whiteSpace: 'nowrap' as const,
  },
  sessionMeta: {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: '4px',
    marginTop: '2px',
  },
  sessionAgent: {
    fontSize: '11px',
    color: '#8c8c8c',
    overflow: 'hidden',
    textOverflow: 'ellipsis',
    whiteSpace: 'nowrap' as const,
    flex: 1,
    minWidth: 0,
  },
  sessionTime: {
    fontSize: '10px',
    color: '#bfbfbf',
    flexShrink: 0,
  },
  sessionDeleteBtn: {
    display: 'none',
    fontSize: '12px',
    color: '#bfbfbf',
    cursor: 'pointer',
    padding: '2px 4px',
    borderRadius: '4px',
    flexShrink: 0,
  },
  /* Write-back modal */
  writeField: {
    display: 'flex',
    flexDirection: 'column',
    gap: '4px',
    marginBottom: '16px',
  },
  writeLabel: {
    fontSize: '13px',
    fontWeight: 500,
    color: '#1a1a2e',
  },
};

/* ──────────────────── Component ──────────────────── */

export default defineComponent({
  name: 'SopHarnessPage',
  setup() {
    const route = useRoute();
    const router = useRouter();

    /* ── Harness mode: SOP vs 巡检指令 ── */
    const harnessMode = ref<'sop' | 'inspection'>(resolveHarnessMode(route.query as Record<string, unknown>));
    const harnessSource = computed(() => (harnessMode.value === 'inspection' ? 'inspection_harness' : 'sop_harness'));

    /* ── URL query params ── */
    const fromPage = computed(() => (route.query.from as string) || '');
    const initAgentName = computed(() => (route.query.agentName as string) || '');
    const initSopLink = computed(() => (route.query.sopLink as string) || '');
    const initInstruction = ref('');
    const initTaskId = computed(() => (route.query.taskId as string) || '');

    /* ── Agent selection ── */
    const agentOptions = ref<Array<{ label: string; value: string }>>([]);
    const agentLoading = ref(false);
    const selectedAgent = ref('');

    /* ── State persistence ── */
    const CACHE_KEY = 'sop_harness_state';
    const saveState = () => {
      try {
        sessionStorage.setItem(CACHE_KEY, JSON.stringify({
          sessionId: chatSessionId.value,
          mode: harnessMode.value,
          agent: selectedAgent.value,
          taskId: selectedInspectionTaskId.value,
          checking: executabilityChecking.value,
          sopLink: sopLink.value,
        }));
      } catch { /* quota */ }
    };

    /* ── SOP input ── */
    const sopLink = ref('');

    /* ── Inspection: 任务列表与写回目标 ── */
    const inspectionTasks = ref<Array<{ label: string; value: string; agentName: string; instruction: string }>>([]);
    const inspectionTasksLoading = ref(false);
    const selectedInspectionTaskId = ref('');
    const originalInstructionExpanded = ref(false);

    /* ── Executability check ── */
    const executabilityChecking = ref(false);
    const checkSuggestionModalVisible = ref(false);

    /* ── Session history ── */
    interface SopSession {
      id: string;
      title: string;
      timestamp: Date;
      agentName?: string;
      answered?: boolean;
    }
    const sessions = ref<SopSession[]>([]);
    const sessionsLoading = ref(false);
    const historyOpen = ref(false);

    /* ── Panel resize ── */
    const PANEL_DEFAULT = 420;
    const PANEL_MIN = 300;
    const PANEL_MAX = 800;
    const chatPanelWidth = ref(PANEL_DEFAULT);
    const isDragging = ref(false);

    const onDragStart = (e: MouseEvent) => {
      e.preventDefault();
      isDragging.value = true;
      const startX = e.clientX;
      const startW = chatPanelWidth.value;

      const onMove = (ev: MouseEvent) => {
        const delta = startX - ev.clientX;
        chatPanelWidth.value = Math.min(PANEL_MAX, Math.max(PANEL_MIN, startW + delta));
      };
      const onUp = () => {
        isDragging.value = false;
        document.removeEventListener('mousemove', onMove);
        document.removeEventListener('mouseup', onUp);
      };
      document.addEventListener('mousemove', onMove);
      document.addEventListener('mouseup', onUp);
    };

    /* ── Chat state ── */
    interface ChatMsg {
      id: string;
      role: 'user' | 'assistant';
      content: string;
      toolCalls?: ToolCall[];
      isStreaming?: boolean;
      imageUrls?: string[];
    }
    const chatMessages = ref<ChatMsg[]>([]);
    const chatInputValue = ref('');
    const chatImageUrls = ref<string[]>([]);
    const chatSessionId = ref('');
    const chatPendingTraceId = ref('');
    const chatSending = ref(false);
    const chatMessagesRef = ref<HTMLElement | null>(null);
    let pollTimer: ReturnType<typeof setInterval> | null = null;
    const POLL_INTERVAL = 2000;

    /** 左侧预览：按模式从助手消息提取 SOP 或巡检指令正文 */
    const previewBody = computed(() => {
      const msgs = chatMessages.value.map(m => ({ role: m.role, content: m.content }));
      if (harnessMode.value === 'inspection') {
        return findLatestInspection(msgs);
      }
      return findLatestSop(msgs);
    });

    /* ── Tool calls collapse/expand ── */
    const expandedToolCalls = ref(new Set<string>());

    const toggleToolCalls = (msgId: string) => {
      const s = expandedToolCalls.value;
      if (s.has(msgId)) {
        s.delete(msgId);
      } else {
        s.add(msgId);
      }
      expandedToolCalls.value = new Set(s);
    };

    const countToolCalls = (toolCalls: ToolCall[]) => {
      let total = 0;
      let completed = 0;
      let runningTool = '';
      let anyRunning = false;
      for (const tc of toolCalls) {
        if (tc.isSubagent) {
          if (tc.status === 'running') anyRunning = true;
          if (tc.children) {
            for (const child of tc.children) {
              total++;
              if (child.status === 'completed') completed++;
              if (child.status === 'running') {
                runningTool = child.tool;
                anyRunning = true;
              }
            }
          }
        } else {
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

    const groupToolCalls = (toolCalls: ToolCall[]) => {
      const map = new Map<string, { count: number; status: string }>();
      const leaves: ToolCall[] = [];
      for (const tc of toolCalls) {
        if (tc.isSubagent && tc.children) {
          leaves.push(...tc.children);
        } else if (!tc.isSubagent) {
          leaves.push(tc);
        }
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
      const groups: { tool: string; count: number; status: string }[] = [];
      for (const [tool, info] of map) {
        groups.push({ tool, ...info });
      }
      return groups;
    };

    /* ── Write-back modal ── */
    const writeModalVisible = ref(false);
    const writeParentLink = ref('');
    const writeTitle = ref('');
    const writeLoading = ref(false);
    const writeResultUrl = ref('');
    const inspectionWriteLoading = ref(false);

    /* ══════════════ Init ══════════════ */

    const fetchAgentOptions = async () => {
      agentLoading.value = true;
      try {
        const res = await ChatResource.listAgents({ hideLoading: true });
        const body = res?.data?.body ?? res?.data ?? {};
        const raw = Array.isArray(body.data) ? body.data : [];
        agentOptions.value = raw.map((item: any) => ({
          label: String(item.label || item.agentName || ''),
          value: String(item.agentName || ''),
        }));
      } catch (e) {
        console.error('Failed to fetch agents:', e);
      } finally {
        agentLoading.value = false;
      }
    };

    const fetchAgentTools = async (agentName: string) => {
      if (!agentName) return;
      try {
        await SopHarnessResource.getAgentTools({
          params: { agentName },
          hideLoading: true,
        });
      } catch (e) {
        console.error('Failed to fetch agent tools:', e);
      }
    };

    const onClickOutsideHistory = (e: MouseEvent) => {
      if (!historyOpen.value) return;
      const target = e.target as HTMLElement;
      if (target.closest('.sop-history-dropdown') || target.closest('.sop-header-icon-btn[title="对话历史"]')) return;
      historyOpen.value = false;
    };

    onMounted(async () => {
      document.addEventListener('click', onClickOutsideHistory, true);
      window.addEventListener('beforeunload', onBeforeUnloadHandler);

      // Restore cached state if no explicit URL params are driving navigation
      let cachedSessionId = '';
      const hasExplicitNav = !!(initTaskId.value || initAgentName.value || initSopLink.value
        || (route.query.from as string));
      if (!hasExplicitNav) {
        try {
          const raw = sessionStorage.getItem(CACHE_KEY);
          if (raw) {
            const cached = JSON.parse(raw);
            if (cached.mode) harnessMode.value = cached.mode;
            if (cached.agent) selectedAgent.value = cached.agent;
            if (cached.taskId) selectedInspectionTaskId.value = cached.taskId;
            if (cached.checking) executabilityChecking.value = cached.checking;
            if (cached.sopLink) sopLink.value = cached.sopLink;
            cachedSessionId = cached.sessionId || '';
          }
        } catch { /* ignore */ }
      }

      if (!harnessMode.value) {
        harnessMode.value = resolveHarnessMode(route.query as Record<string, unknown>);
      }
      if (initTaskId.value && !selectedInspectionTaskId.value) {
        selectedInspectionTaskId.value = initTaskId.value;
      }
      // 从 sessionStorage 读取（巡检页跳转带来的）初始指令，读后清除
      try {
        const stored = sessionStorage.getItem('sop_harness_instruction');
        if (stored) {
          initInstruction.value = stored;
          sessionStorage.removeItem('sop_harness_instruction');
        }
      } catch { /* ignore */ }
      // 兼容 URL query 传 instruction（向后兼容 Agent 广场等场景）
      const qInstruction = (route.query.instruction as string) || '';
      if (qInstruction && !initInstruction.value) {
        initInstruction.value = qInstruction;
      }
      await fetchAgentOptions();
      if (harnessMode.value === 'inspection') {
        await fetchInspectionTasks();
        if (selectedInspectionTaskId.value) {
          const task = inspectionTasks.value.find(t => t.value === selectedInspectionTaskId.value);
          if (task?.agentName && !selectedAgent.value) selectedAgent.value = task.agentName;
          if (task?.instruction && !initInstruction.value) {
            initInstruction.value = task.instruction;
            originalInstructionExpanded.value = true;
          }
        }
      }
      // SOP mode: use URL param or first available agent; inspection mode agent is derived from task
      if (!selectedAgent.value && harnessMode.value === 'sop') {
        if (initAgentName.value) {
          selectedAgent.value = initAgentName.value;
        } else if (agentOptions.value.length > 0) {
          selectedAgent.value = agentOptions.value[0].value;
        }
      }
      if (initSopLink.value) {
        sopLink.value = initSopLink.value;
      }
      if (selectedAgent.value) {
        await fetchAgentTools(selectedAgent.value);
      }
      await fetchSessions();

      // Restore previous session conversation
      if (cachedSessionId) {
        await selectSession(cachedSessionId);
      }
    });

    watch(
      () => route.query,
      (q) => {
        harnessMode.value = resolveHarnessMode(q as Record<string, unknown>);
        const tid = String((q as Record<string, string>).taskId || '');
        if (tid) selectedInspectionTaskId.value = tid;
      },
      { deep: true },
    );

    const onBeforeUnloadHandler = () => saveState();

    onBeforeUnmount(() => {
      document.removeEventListener('click', onClickOutsideHistory, true);
      window.removeEventListener('beforeunload', onBeforeUnloadHandler);
      saveState();
    });

    watch(selectedAgent, (val, oldVal) => {
      if (val) fetchAgentTools(val);
      if (val && oldVal && val !== oldVal && harnessMode.value === 'sop') {
        switchToAgent(val);
      }
    });

    watch(harnessMode, async (m) => {
      if (m === 'inspection') {
        writeModalVisible.value = false;
        await fetchInspectionTasks();
        if (selectedInspectionTaskId.value && !initInstruction.value) {
          const task = inspectionTasks.value.find(t => t.value === selectedInspectionTaskId.value);
          if (task?.instruction) {
            initInstruction.value = task.instruction;
            originalInstructionExpanded.value = true;
          }
        }
      }
    });

    watch(selectedInspectionTaskId, (tid) => {
      if (harnessMode.value !== 'inspection' || !tid) return;
      const task = inspectionTasks.value.find(t => t.value === tid);
      if (task) {
        initInstruction.value = task.instruction || '';
        originalInstructionExpanded.value = !!task.instruction;
      }
      if (task?.agentName) {
        const agentChanged = task.agentName !== selectedAgent.value;
        if (agentChanged) selectedAgent.value = task.agentName;
        switchToAgent(task.agentName);
      }
    });

    const fetchInspectionTasks = async () => {
      inspectionTasksLoading.value = true;
      try {
        const res = await InspectionResource.listTasks({
          params: { page: 1, pageSize: 100 },
          hideLoading: true,
        });
        const data = res?.data?.body?.data || [];
        inspectionTasks.value = data.map((t: { id?: string; name?: string; agentName?: string; instruction?: string }) => ({
          label: String(t.name || t.id || ''),
          value: String(t.id || ''),
          agentName: String(t.agentName || ''),
          instruction: String(t.instruction || ''),
        })).filter((x: { value: string }) => x.value);
      } catch (e) {
        console.error('Failed to fetch inspection tasks:', e);
      } finally {
        inspectionTasksLoading.value = false;
      }
    };

    const onHarnessModeChange = (val: string | number) => {
      const m = val as 'sop' | 'inspection';
      if (m === harnessMode.value) return;
      harnessMode.value = m;
      startNewChat();
      router.replace({
        path: route.path,
        query: { ...route.query, mode: m } as Record<string, string>,
      });
      void fetchSessions();
    };

    /* ══════════════ Session history ══════════════ */

    const THREE_WEEKS_MS = 21 * 24 * 60 * 60 * 1000;

    const fetchSessions = async () => {
      sessionsLoading.value = true;
      try {
        const now = Date.now();
        const res = await ChatResource.listSessions({
          params: { startTime: now - THREE_WEEKS_MS, endTime: now, source: harnessSource.value },
          hideLoading: true,
        });
        const data = res?.data?.body?.data || [];
        sessions.value = data.map((s: any) => {
          const ts = s.latestTime ? new Date(s.latestTime) : (s.startTime ? new Date(s.startTime) : new Date());
          const question = s.question || '新对话';
          return {
            id: s.sessionId,
            title: question.slice(0, 30) + (question.length > 30 ? '...' : ''),
            timestamp: ts,
            agentName: s.agentName ?? undefined,
            answered: s.answered !== false,
          } as SopSession;
        });
      } catch (e) {
        console.error('Failed to fetch sessions:', e);
      } finally {
        sessionsLoading.value = false;
      }
    };

    const selectSession = async (sessionId: string) => {
      if (sessionId === chatSessionId.value) { historyOpen.value = false; return; }
      historyOpen.value = false;
      stopPolling();
      chatPendingTraceId.value = '';
      chatSending.value = false;
      chatSessionId.value = sessionId;
      chatMessages.value = [];
      expandedToolCalls.value = new Set();

      try {
        const res = await ChatResource.getSessionDetail({
          params: { sessionId, source: harnessSource.value },
          hideLoading: true,
        });
        const msgs = res?.data?.body?.messages || [];
        chatMessages.value = msgs.map((m: any, idx: number) => ({
          id: m.traceId ? `${m.traceId}-${m.role}` : `msg-${idx}`,
          role: m.role,
          content: m.content || '',
          imageUrls: m.imageUrls || undefined,
        }));
        const lastMsg = msgs[msgs.length - 1];
        if (lastMsg && lastMsg.role === 'user' && lastMsg.traceId) {
          chatPendingTraceId.value = lastMsg.traceId;
          chatMessages.value.push({
            id: `${lastMsg.traceId}-assistant`,
            role: 'assistant',
            content: '',
            isStreaming: true,
            toolCalls: [],
          });
          chatSending.value = true;
          startPolling();
        }

        scrollChatToBottom();
      } catch (e) {
        console.error('Failed to load session:', e);
        message.error('加载对话记录失败');
      }
    };

    const startNewChat = () => {
      stopPolling();
      chatSessionId.value = '';
      chatPendingTraceId.value = '';
      chatMessages.value = [];
      chatInputValue.value = '';
      chatImageUrls.value = [];
      chatSending.value = false;
      expandedToolCalls.value = new Set();
    };

    const switchToAgent = async (agentName: string) => {
      await fetchSessions();
      const match = sessions.value.find(s => s.agentName === agentName);
      if (match) {
        await selectSession(match.id);
      } else {
        startNewChat();
      }
    };

    const deleteSession = async (sessionId: string) => {
      try {
        await ChatResource.deleteSessions({ sessionIds: [sessionId], source: harnessSource.value });
        sessions.value = sessions.value.filter(s => s.id !== sessionId);
        if (chatSessionId.value === sessionId) {
          startNewChat();
        }
      } catch (e) {
        console.error('Failed to delete session:', e);
        message.error('删除失败');
      }
    };

    const formatSessionTime = (date: Date): string => {
      const now = new Date();
      const diff = now.getTime() - date.getTime();
      if (diff < 60_000) return '刚刚';
      if (diff < 3600_000) return `${Math.floor(diff / 60_000)}分钟前`;
      if (diff < 86400_000) return `${Math.floor(diff / 3600_000)}小时前`;
      return `${date.getMonth() + 1}/${date.getDate()}`;
    };

    const filteredSessions = computed(() => {
      const agent = selectedAgent.value;
      if (!agent) return sessions.value;
      return sessions.value.filter(s => s.agentName === agent);
    });

    const groupedSessions = computed(() => {
      const now = new Date();
      const todayStart = new Date(now.getFullYear(), now.getMonth(), now.getDate());
      const threeDaysAgo = new Date(todayStart.getTime() - 2 * 86400_000);

      const today: SopSession[] = [];
      const recent: SopSession[] = [];
      const older: SopSession[] = [];

      for (const s of filteredSessions.value) {
        if (s.timestamp >= todayStart) today.push(s);
        else if (s.timestamp >= threeDaysAgo) recent.push(s);
        else older.push(s);
      }
      return { today, recent, older };
    });

    /* ══════════════ Chat ══════════════ */

    const scrollChatToBottom = () => {
      nextTick(() => {
        const el = chatMessagesRef.value;
        if (el) el.scrollTop = el.scrollHeight;
      });
    };

    const mapEventsToToolCalls = (events: StreamEventDTO[]): ToolCall[] => {
      const calls: ToolCall[] = [];
      const runMap = new Map<string, ToolCall>();
      for (const evt of events) {
        const runId = evt.run_id || `evt-${calls.length}`;
        if (evt.type === 'subagent_start') {
          const tc: ToolCall = {
            id: runId, tool: evt.agent || 'subagent', status: 'running',
            isSubagent: true, agent: evt.agent, summary: evt.summary,
            parentId: evt.parent_id || undefined, children: [],
          };
          runMap.set(runId, tc);
          calls.push(tc);
        } else if (evt.type === 'subagent_end') {
          const existing = runMap.get(runId);
          if (existing) existing.status = 'completed';
        } else if (evt.type === 'tool_start') {
          const tc: ToolCall = {
            id: runId, tool: evt.tool || 'unknown', status: 'running',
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

    const buildNestedToolCalls = (flat: ToolCall[]): ToolCall[] => {
      const topLevel: ToolCall[] = [];
      const subagentMap = new Map<string, ToolCall>();
      for (const tc of flat) {
        if (tc.isSubagent) { subagentMap.set(tc.id, tc); tc.children = []; }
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

    const stopPolling = () => {
      if (pollTimer) {
        clearInterval(pollTimer);
        pollTimer = null;
      }
    };

    const pollPendingTrace = async () => {
      const traceId = chatPendingTraceId.value;
      if (!traceId) return;
      try {
        const res = await ChatResource.getPendingTrace({
          params: { traceId },
          hideLoading: true,
        });
        const trace = res?.data?.body?.trace;
        if (!trace) return;

        if (trace.answered) {
          stopPolling();
          chatPendingTraceId.value = '';
          chatSending.value = false;

          // Preserve tool calls before reloading (same pattern as console)
          let finalToolCalls: ToolCall[] | undefined;
          if (trace.events && trace.events.length > 0) {
            const flat = mapEventsToToolCalls(trace.events);
            finalToolCalls = buildNestedToolCalls(flat);
            const markDone = (tcs: ToolCall[]) => {
              for (const tc of tcs) {
                tc.status = 'completed';
                if (tc.children) markDone(tc.children);
              }
            };
            markDone(finalToolCalls);
          } else {
            const lastMsg = chatMessages.value[chatMessages.value.length - 1];
            if (lastMsg?.role === 'assistant' && lastMsg.toolCalls?.length) {
              finalToolCalls = lastMsg.toolCalls;
            }
          }

          // Reload full conversation to get final answer
          try {
            const detailRes = await ChatResource.getSessionDetail({
              params: { sessionId: chatSessionId.value, source: harnessSource.value },
              hideLoading: true,
            });
            const msgs = detailRes?.data?.body?.messages || [];
            const rebuilt: ChatMsg[] = msgs.map((m: any, idx: number) => ({
              id: m.traceId ? `${m.traceId}-${m.role}` : `msg-${idx}`,
              role: m.role,
              content: m.content || '',
              imageUrls: m.imageUrls || undefined,
            }));
            if (rebuilt.length > 0) {
              chatMessages.value = rebuilt;
            }
          } catch { /* keep existing messages */ }

          // Re-attach tool calls to the last assistant message
          if (finalToolCalls && finalToolCalls.length > 0) {
            const lastAssistant = [...chatMessages.value].reverse().find(m => m.role === 'assistant');
            if (lastAssistant) {
              lastAssistant.toolCalls = finalToolCalls;
            }
          }

          scrollChatToBottom();
          fetchSessions();

          if (executabilityChecking.value) {
            executabilityChecking.value = false;
          }

          return;
        }

        // Streaming: update tool calls
        const lastMsg = chatMessages.value[chatMessages.value.length - 1];
        if (lastMsg?.role === 'assistant' && trace.events?.length) {
          const flat = mapEventsToToolCalls(trace.events);
          lastMsg.toolCalls = buildNestedToolCalls(flat);
        }
        scrollChatToBottom();
      } catch { /* silent */ }
    };

    const startPolling = () => {
      if (pollTimer) return;
      pollTimer = setInterval(pollPendingTrace, POLL_INTERVAL);
    };

    interface SendChatOpts {
      autoMessage?: string;
      overrideAgentName?: string;
    }

    const sendChatWithOptions = async (opts?: SendChatOpts) => {
      const query = opts?.autoMessage ?? chatInputValue.value.trim();
      if (!query || chatSending.value) return;

      const currentImages = opts?.autoMessage ? [] : [...chatImageUrls.value];
      const isFirstMessage = chatMessages.value.length === 0;
      const agentName = opts?.overrideAgentName || selectedAgent.value || 'default';
      chatSending.value = true;
      if (!opts?.autoMessage) {
        chatInputValue.value = '';
        chatImageUrls.value = [];
      }

      const tempUserMsgId = `tmp-user-${Date.now()}`;
      chatMessages.value.push({
        id: tempUserMsgId,
        role: 'user',
        content: query,
        imageUrls: currentImages.length > 0 ? currentImages : undefined,
      });
      scrollChatToBottom();

      try {
        const payload: Record<string, any> = {
          question: query,
          sessionId: chatSessionId.value || '',
          agentName,
          source: harnessSource.value,
          harnessMode: harnessMode.value,
        };
        if (currentImages.length > 0) payload.imageUrls = currentImages;
        if (isFirstMessage) {
          if (harnessMode.value === 'sop') {
            if (sopLink.value) payload.sopLink = sopLink.value;
            const scene = fromPage.value === 'alert' ? 'alert'
              : fromPage.value === 'inspection' ? 'inspection' : 'agent_square';
            payload.fromScene = scene;
          } else {
            payload.fromScene = 'inspection';
            if (initInstruction.value) payload.inspectionInstruction = initInstruction.value;
          }
        }
        const res = await ChatResource.sendMessage(payload);
        const body = res?.data?.body;
        if (!body?.traceId || !body?.sessionId) throw new Error('Invalid response');

        const isNewSession = !chatSessionId.value;
        chatSessionId.value = body.sessionId;
        chatPendingTraceId.value = body.traceId;

        if (isNewSession) {
          sessions.value.unshift({
            id: body.sessionId,
            title: (query || '新对话').slice(0, 30) + ((query || '新对话').length > 30 ? '...' : ''),
            timestamp: new Date(),
            agentName: agentName || undefined,
            answered: false,
          });
        }

        const userMsg = chatMessages.value.find(m => m.id === tempUserMsgId);
        if (userMsg) userMsg.id = `${body.traceId}-user`;

        chatMessages.value.push({
          id: `${body.traceId}-assistant`,
          role: 'assistant',
          content: '',
          isStreaming: true,
          toolCalls: [],
        });
        scrollChatToBottom();
        startPolling();
      } catch (e: any) {
        console.error('Send failed:', e);
        const idx = chatMessages.value.findIndex(m => m.id === tempUserMsgId);
        if (idx !== -1) chatMessages.value.splice(idx, 1);
        const status = e?.response?.data?.status;
        message.error(status?.detail || '发送失败，请重试');
        chatSending.value = false;
        if (!opts?.autoMessage) chatInputValue.value = query;
        if (executabilityChecking.value) executabilityChecking.value = false;
      }
    };

    const sendChat = () => sendChatWithOptions();

    const handleShareChat = async () => {
      if (!chatSessionId.value || chatMessages.value.length === 0) {
        message.warning('暂无可分享的对话内容');
        return;
      }
      try {
        const res = await ChatResource.createShare({
          shareType: harnessSource.value,
          sessionId: chatSessionId.value,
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
    };

    onUnmounted(() => {
      stopPolling();
    });

    /* ══════════════ Start optimization ══════════════ */

    const startOptimize = () => {
      if (harnessMode.value === 'inspection' && !selectedInspectionTaskId.value) {
        message.warning('请先选择巡检任务');
        return;
      }
      if (!selectedAgent.value) {
        message.warning('请先选择 Agent');
        return;
      }
      if (harnessMode.value === 'inspection') {
        const parts: string[] = [];
        if (initInstruction.value) {
          parts.push(`请按固定大纲优化以下巡检指令，输出完整新版：\n${initInstruction.value}`);
        } else {
          parts.push('我还没有巡检指令，请按固定大纲引导我从零编写一份');
        }
        chatInputValue.value = parts.join('\n');
        nextTick(() => sendChat());
        return;
      }
      const parts: string[] = [];
      if (sopLink.value) {
        parts.push(`请优化这个飞书 SOP 文档: ${sopLink.value}`);
      } else if (initInstruction.value) {
        parts.push(`请将以下内容优化为 LLM 可执行 SOP:\n${initInstruction.value}`);
      } else {
        parts.push('我还没有 SOP，请引导我从零创建一份');
      }
      chatInputValue.value = parts.join('\n');
      nextTick(() => sendChat());
    };

    /* ══════════════ Write to Feishu ══════════════ */

    const openWriteModal = () => {
      if (previewBody.value) {
        checkSuggestionModalVisible.value = true;
      } else {
        writeParentLink.value = sopLink.value || '';
        writeTitle.value = '';
        writeResultUrl.value = '';
        writeModalVisible.value = true;
      }
    };

    const doOpenWriteFeishuModal = () => {
      checkSuggestionModalVisible.value = false;
      writeParentLink.value = sopLink.value || '';
      writeTitle.value = '';
      writeResultUrl.value = '';
      writeModalVisible.value = true;
    };

    const handleWriteToInspectionTask = () => {
      if (!selectedInspectionTaskId.value) {
        message.warning('请先选择巡检任务');
        return;
      }
      if (!previewBody.value) {
        message.warning('请先在对话中生成或优化巡检指令');
        return;
      }
      checkSuggestionModalVisible.value = true;
    };

    const doWriteToInspectionTask = () => {
      const tid = selectedInspectionTaskId.value;
      const taskLabel = inspectionTasks.value.find(t => t.value === tid)?.label || tid;
      checkSuggestionModalVisible.value = false;
      Modal.confirm({
        title: '确认写入巡检任务',
        content: `将覆盖任务「${taskLabel}」的现有巡检指令，是否继续？`,
        okText: '确认写入',
        cancelText: '取消',
        onOk: async () => {
          inspectionWriteLoading.value = true;
          try {
            await InspectionResource.updateTask({
              taskId: tid,
              instruction: previewBody.value,
            });
            message.success('已写入巡检任务');
          } catch (e: any) {
            const d = e?.response?.data?.status?.detail ?? e?.data?.status?.detail;
            message.error(d || '写入失败');
          } finally {
            inspectionWriteLoading.value = false;
          }
        },
      });
    };

    const startExecutabilityCheck = () => {
      checkSuggestionModalVisible.value = false;
      executabilityChecking.value = true;
      const isSop = harnessMode.value === 'sop';
      const label = isSop ? 'SOP' : '巡检指令';
      const checkPrompt = [
        `请对以下${label}做一次完整的可执行性检查。`,
        '',
        '检查要求：',
        `1. 逐步骤验证：对${label}中每个步骤/检查项，实际调用对应的工具（APM、Grafana、拓扑、日志等）进行验证`,
        '2. 数据源可达性：验证涉及的数据库、表、指标是否存在且可查询',
        '3. 工具可用性：确认引用的工具名是否正确、参数是否合理',
        '4. 汇总问题：列出所有发现的问题及修正建议',
        '',
        '输出要求：',
        '- 如果所有步骤均可执行，在末尾添加标记 <!-- CHECK_PASS -->',
        '- 如果存在问题，在末尾添加标记 <!-- CHECK_ISSUES:N -->（N 为问题数量）',
        '',
        `待检查的${label}：`,
        previewBody.value,
      ].join('\n');
      sendChatWithOptions({ autoMessage: checkPrompt });
    };

    const handleWrite = async () => {
      const parentLink = writeParentLink.value.trim();
      const title = writeTitle.value.trim();
      if (!parentLink) { message.warning('请输入目标飞书目录链接'); return; }
      if (!title) { message.warning('请输入文档标题'); return; }

      writeLoading.value = true;
      try {
        const res = await SopHarnessResource.writeToFeishu({
          parentWikiLink: parentLink,
          title,
          content: previewBody.value,
        });
        const status = res?.data?.status;
        if (status?.code !== 0) {
          message.error(status?.detail || '写入失败');
          return;
        }
        const url = res?.data?.body?.url;
        writeResultUrl.value = url || '';
        message.success('SOP 已成功写入飞书');
      } catch (e) {
        console.error('Write to Feishu failed:', e);
        message.error('写入飞书失败，请重试');
      } finally {
        writeLoading.value = false;
      }
    };

    /* ══════════════ Render ══════════════ */

    const renderSessionItem = (s: SopSession) => {
      const isActive = s.id === chatSessionId.value;
      return (
        <div
          key={s.id}
          class="session-item"
          style={{ ...S.sessionItem, ...(isActive ? S.sessionItemActive : {}) }}
          onClick={() => selectSession(s.id)}
        >
          <div style={S.sessionContent}>
            <div style={S.sessionTitle}>{s.title}</div>
            <div style={S.sessionMeta}>
              <span style={S.sessionAgent}>{s.agentName || ''}</span>
              <span style={S.sessionTime}>{formatSessionTime(s.timestamp)}</span>
            </div>
          </div>
          <span
            class="session-del-icon"
            style={S.sessionDeleteBtn}
            onClick={(e: Event) => { e.stopPropagation(); deleteSession(s.id); }}
          >
            <DeleteOutlined />
          </span>
        </div>
      );
    };

    const renderThinkingBlock = (msg: ChatMsg) => {
      if (!msg.toolCalls || msg.toolCalls.length === 0) return null;
      const isExpanded = expandedToolCalls.value.has(msg.id);
      const stats = countToolCalls(msg.toolCalls);
      const subagent = msg.toolCalls.find(tc => tc.isSubagent);
      const summaryText = subagent
        ? (subagent.agent || subagent.tool)
          + (subagent.summary
            ? ` — ${subagent.summary.length > 60 ? subagent.summary.slice(0, 60) + '...' : subagent.summary}`
            : '')
        : '工具调用';

      return (
        <div class="thinking-block" style={S.thinkingWrapper}>
          <div style={{ cursor: 'pointer' }} onClick={() => toggleToolCalls(msg.id)}>
            <div style={S.thinkingSummary}>
              <div style={S.thinkingSummaryIcon}>
                {stats.anyRunning
                  ? <LoadingOutlined style={{ color: 'var(--color-primary, #1677ff)' }} />
                  : <CheckCircleOutlined style={{ color: 'var(--color-primary, #1677ff)' }} />}
              </div>
              <div style={S.thinkingSummaryText}>
                {summaryText}
              </div>
              {stats.total > 0 && (
                <div style={S.thinkingExpandIcon}>
                  {isExpanded ? <DownOutlined /> : <RightOutlined />}
                </div>
              )}
            </div>
            <div style={S.thinkingStatus}>
              {stats.anyRunning
                ? (stats.runningTool
                  ? `正在执行 ${stats.runningTool}` + (stats.total > 1 ? ` · ${stats.completed}/${stats.total}` : '')
                  : '正在准备...')
                : `已完成 ${stats.total} 个步骤`}
            </div>
            {isExpanded && (
              <div style={S.thinkingDetails}>
                {groupToolCalls(msg.toolCalls!).map(g => (
                  <div key={g.tool} style={S.thinkingDetailItem}>
                    <CheckCircleOutlined style={{ fontSize: '10px', color: 'var(--color-primary, #1677ff)', flexShrink: 0 }} />
                    <span style={S.thinkingToolName}>
                      {g.tool}{g.count > 1 ? ` ×${g.count}` : ''}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      );
    };

    return () => (
      <div style={{ ...S.page, ...(isDragging.value ? { userSelect: 'none', cursor: 'col-resize' } : {}) }}>
        {/* 顶部 configBar 贯穿全宽 */}
        <div style={S.configBar}>
          <Segmented
            value={harnessMode.value}
            options={[
              { label: 'SOP 优化', value: 'sop' },
              { label: '巡检指令', value: 'inspection' },
            ]}
            onChange={onHarnessModeChange}
          />
          {harnessMode.value === 'sop' ? (
            <>
              <span style={{ ...S.configLabel, display: 'inline-flex', alignItems: 'center', gap: '4px' }}>
                Agent
                <Tooltip overlayInnerStyle={{ textAlign: 'justify' }} title="优化结果将基于所选 Agent 的可用工具及 MCP 生成，建议选择最终执行该 SOP 的 Agent">
                  <InfoCircleOutlined style={{ fontSize: '13px', color: '#bfbfbf', cursor: 'help' }} />
                </Tooltip>
              </span>
              <Select
                v-model:value={selectedAgent.value}
                style={{ width: '200px' }}
                options={agentOptions.value}
                loading={agentLoading.value}
                showSearch
                optionFilterProp="label"
                placeholder="选择 Agent"
              />
              <span style={S.configLabel}>飞书 SOP</span>
              <Input
                v-model:value={sopLink.value}
                placeholder="粘贴链接以优化，留空则从零编写"
                style={{ flex: 1, maxWidth: '360px' }}
              />
            </>
          ) : (
            <>
              <span style={{ ...S.configLabel, display: 'inline-flex', alignItems: 'center', gap: '4px' }}>
                巡检任务
                <Tooltip title="指令优化基于所选任务绑定的 Agent 及其工具，请选择目标任务后再开始">
                  <InfoCircleOutlined style={{ fontSize: '13px', color: '#bfbfbf', cursor: 'help' }} />
                </Tooltip>
              </span>
              <Select
                v-model:value={selectedInspectionTaskId.value}
                style={{ width: '280px' }}
                options={inspectionTasks.value}
                loading={inspectionTasksLoading.value}
                showSearch
                optionFilterProp="label"
                placeholder="请选择巡检任务（必选）"
              />
              {selectedAgent.value && (
                <span style={{ fontSize: '12px', color: '#8c8c8c' }}>Agent: {selectedAgent.value}</span>
              )}
            </>
          )}

          <Button
            type="primary"
            icon={<SendOutlined />}
            onClick={startOptimize}
            disabled={chatSending.value || (harnessMode.value === 'inspection' && !selectedInspectionTaskId.value)}
          >
            开始优化
          </Button>
          {harnessMode.value === 'sop' ? (
            <Button type="primary" icon={<FileTextOutlined />} onClick={openWriteModal}>
              写入飞书
            </Button>
          ) : (
            <Button
              type="primary"
              loading={inspectionWriteLoading.value}
              disabled={!previewBody.value || !selectedInspectionTaskId.value}
              onClick={handleWriteToInspectionTask}
            >
              写入巡检任务
            </Button>
          )}
        </div>

        <div style={S.body}>
          {/* Left: result */}
          <div style={S.leftPanel}>
            {/* Result area */}
            <div style={S.resultArea}>
              {/* 巡检模式 + 有原始指令时，展示可折叠的原始指令卡片 */}
              {harnessMode.value === 'inspection' && initInstruction.value && (
                <div style={{
                  marginBottom: '16px',
                  backgroundColor: '#fffbe6',
                  border: '1px solid #ffe58f',
                  borderRadius: '8px',
                  overflow: 'hidden',
                }}>
                  <div
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      gap: '8px',
                      padding: '10px 16px',
                      userSelect: 'none',
                      fontSize: '13px',
                      fontWeight: 500,
                      color: '#8c6d1f',
                    }}
                  >
                    <span
                      style={{ flex: 1, cursor: 'pointer' }}
                      onClick={() => { originalInstructionExpanded.value = !originalInstructionExpanded.value; }}
                    >
                      原始巡检指令
                      {originalInstructionExpanded.value
                        ? <UpOutlined style={{ fontSize: '11px', marginLeft: '6px' }} />
                        : <DownOutlined style={{ fontSize: '11px', marginLeft: '6px' }} />}
                    </span>
                    <span
                      style={{ fontSize: '12px', color: '#8c8c8c', cursor: 'pointer', flexShrink: 0 }}
                      onClick={(e: Event) => { e.stopPropagation(); initInstruction.value = ''; originalInstructionExpanded.value = false; }}
                    >
                      <DeleteOutlined style={{ marginRight: '2px' }} />清除
                    </span>
                  </div>
                  {originalInstructionExpanded.value && (
                    <div
                      class="markdown-body"
                      style={{
                        padding: '8px 16px 12px',
                        fontSize: '13px',
                        lineHeight: '1.6',
                        color: '#333',
                        borderTop: '1px solid #ffe58f',
                        maxHeight: '300px',
                        overflowY: 'auto',
                      }}
                      innerHTML={renderMarkdown(initInstruction.value)}
                    />
                  )}
                </div>
              )}
              {previewBody.value ? (
                <div style={S.resultCard}>
                  <div
                    class="markdown-body"
                    innerHTML={renderMarkdown(previewBody.value)}
                  />
                </div>
              ) : (
                <div style={S.emptyResult}>
                  <FileTextOutlined style={{ fontSize: '48px' }} />
                  <span style={{ fontSize: '14px' }}>
                    {chatSending.value
                      ? '正在生成中...'
                      : (harnessMode.value === 'inspection'
                        ? (!selectedInspectionTaskId.value
                          ? '请先在上方选择巡检任务，再开始编写或优化指令'
                          : (initInstruction.value
                            ? '点击「开始优化」将基于原始指令进行优化，清除后可从零编写'
                            : '当前无原始指令，点击「开始优化」将引导你从零编写一份'))
                        : (sopLink.value
                          ? '点击「开始优化」将读取飞书文档后进行优化'
                          : '未填写飞书链接，点击「开始优化」将引导你从零编写一份 SOP'))}
                  </span>
                  {chatSending.value && <Spin />}
                </div>
              )}
            </div>
          </div>

          {/* Drag handle */}
          <div
            class="sop-drag-handle"
            style={S.dragHandle}
            onMousedown={onDragStart}
          />

          {/* Right: chat panel */}
          <div style={{ ...S.rightPanel, width: `${chatPanelWidth.value}px` }}>
            <div style={S.chatHeader}>
              <RobotOutlined />
              对话
              <div style={S.chatHeaderActions}>
                <Tooltip title="分享对话">
                  <button
                    style={{
                      ...S.headerIconBtn,
                      ...((!chatSessionId.value || chatMessages.value.length === 0) ? { opacity: 0.4, cursor: 'not-allowed' } : {}),
                    }}
                    disabled={!chatSessionId.value || chatMessages.value.length === 0}
                    onClick={handleShareChat}
                    class="sop-header-icon-btn"
                  >
                    <ShareAltOutlined />
                  </button>
                </Tooltip>
                <button
                  style={S.headerIconBtn}
                  title="新对话"
                  onClick={startNewChat}
                  class="sop-header-icon-btn"
                >
                  <PlusOutlined />
                </button>
                <button
                  style={S.headerIconBtn}
                  title="对话历史"
                  onClick={() => { historyOpen.value = !historyOpen.value; }}
                  class="sop-header-icon-btn"
                >
                  <ClockCircleOutlined />
                </button>
              </div>
            </div>
            {historyOpen.value && (
              <div class="sop-history-dropdown" style={S.historyDropdown}>
                <div style={S.historyList}>
                  {sessionsLoading.value && filteredSessions.value.length === 0 && (
                    <div style={{ textAlign: 'center', padding: '20px 0', color: '#bfbfbf' }}>
                      <LoadingOutlined />
                    </div>
                  )}
                  {groupedSessions.value.today.length > 0 && (
                    <div style={S.dateGroup}>
                      <div style={S.dateLabel}>今天</div>
                      {groupedSessions.value.today.map(s => renderSessionItem(s))}
                    </div>
                  )}
                  {groupedSessions.value.recent.length > 0 && (
                    <div style={S.dateGroup}>
                      <div style={S.dateLabel}>最近三天</div>
                      {groupedSessions.value.recent.map(s => renderSessionItem(s))}
                    </div>
                  )}
                  {groupedSessions.value.older.length > 0 && (
                    <div style={S.dateGroup}>
                      <div style={S.dateLabel}>更早</div>
                      {groupedSessions.value.older.map(s => renderSessionItem(s))}
                    </div>
                  )}
                  {!sessionsLoading.value && filteredSessions.value.length === 0 && (
                    <div style={{ textAlign: 'center', padding: '20px 0', color: '#bfbfbf', fontSize: '12px' }}>
                      暂无历史对话
                    </div>
                  )}
                </div>
              </div>
            )}
            <div ref={chatMessagesRef} style={S.chatMessages}>
              {chatMessages.value.length === 0 && (
                <div style={{ textAlign: 'center', color: '#bfbfbf', padding: '40px 0', fontSize: '13px' }}>
                  点击「开始优化」或直接输入问题
                </div>
              )}
              {chatMessages.value.map((msg) => {
                if (msg.role === 'user') {
                  return (
                    <div style={S.msgUser} key={msg.id}>
                      {msg.imageUrls && msg.imageUrls.length > 0 && (
                        <div style={{ display: 'flex', flexWrap: 'wrap' as const, gap: '6px', marginBottom: msg.content ? '8px' : '0' }}>
                          <Image.PreviewGroup>
                            {msg.imageUrls.map((url, i) => (
                              <Image
                                key={i}
                                src={url}
                                alt={`图片${i + 1}`}
                                width={200}
                                style={{ maxHeight: '200px', borderRadius: '6px', objectFit: 'cover' as const, cursor: 'pointer' }}
                              />
                            ))}
                          </Image.PreviewGroup>
                        </div>
                      )}
                      {msg.content}
                    </div>
                  );
                }
                return (
                  <div style={S.msgAssistant} key={msg.id}>
                    {renderThinkingBlock(msg)}
                    {msg.isStreaming && !msg.content ? (
                      <div style={{ display: 'flex', alignItems: 'center', gap: '8px', color: '#bfbfbf' }}>
                        <LoadingOutlined /> 思考中...
                      </div>
                    ) : msg.content ? (
                      <div class="markdown-body" innerHTML={renderMarkdown(msg.content)} />
                    ) : null}
                  </div>
                );
              })}
            </div>
            <div style={S.chatInputArea}>
              <ChatInput
                value={chatInputValue.value}
                imageUrls={chatImageUrls.value}
                disabled={chatSending.value || (harnessMode.value === 'inspection' && !selectedInspectionTaskId.value)}
                placeholder={harnessMode.value === 'inspection' && !selectedInspectionTaskId.value ? '请先选择巡检任务' : '输入你的问题...'}
                rows={1}
                onSend={sendChat}
                onValueChange={(val: string) => { chatInputValue.value = val; }}
                onImageUrlsChange={(urls: string[]) => { chatImageUrls.value = urls; }}
              />
            </div>
          </div>
        </div>

        {/* ── Check suggestion Modal ── */}
        <Modal
          title={harnessMode.value === 'sop' ? '写入飞书' : '写入巡检任务'}
          open={checkSuggestionModalVisible.value}
          onCancel={() => { checkSuggestionModalVisible.value = false; }}
          footer={null}
          width={480}
        >
          <div style={{ padding: '8px 0 20px' }}>
            {harnessMode.value === 'inspection' && (
              <div style={{ marginBottom: '16px' }}>
                <span style={{ fontWeight: 500 }}>目标任务：</span>
                {inspectionTasks.value.find(t => t.value === selectedInspectionTaskId.value)?.label || selectedInspectionTaskId.value}
              </div>
            )}
            <div style={{
              padding: '12px 16px',
              backgroundColor: '#fffbe6',
              border: '1px solid #ffe58f',
              borderRadius: '6px',
              fontSize: '13px',
              lineHeight: '1.6',
              color: '#8c6d1f',
            }}>
              强烈建议在写入前进行一次可执行性检查，验证{harnessMode.value === 'sop' ? ' SOP ' : '指令'}中每个步骤的工具和数据源是否可用。
            </div>
          </div>
          <div style={{ display: 'flex', justifyContent: 'flex-end', gap: '8px' }}>
            <Button onClick={harnessMode.value === 'sop' ? doOpenWriteFeishuModal : doWriteToInspectionTask}>
              直接写入
            </Button>
            <Button type="primary" onClick={startExecutabilityCheck}>
              开始检查
            </Button>
          </div>
        </Modal>

        {/* ── Write Feishu Modal（仅 SOP 模式打开） ── */}
        <Modal
          title="写入飞书"
          open={writeModalVisible.value && harnessMode.value === 'sop'}
          onCancel={() => { writeModalVisible.value = false; }}
          footer={null}
          width={520}
        >
          {writeResultUrl.value ? (
            <div style={{ textAlign: 'center', padding: '20px 0' }}>
              <div style={{ fontSize: '16px', fontWeight: 600, color: '#52c41a', marginBottom: '12px' }}>
                写入成功
              </div>
              <a href={writeResultUrl.value} target="_blank" rel="noopener noreferrer">
                <LinkOutlined /> 打开飞书文档
              </a>
            </div>
          ) : (
            <>
              {!previewBody.value && (
                <div style={{ padding: '8px 0 16px', color: '#faad14', fontSize: '13px' }}>
                  暂无可写入的 SOP 内容，请先在对话中完成优化
                </div>
              )}
              <div style={S.writeField}>
                <span style={S.writeLabel}>目标飞书目录链接</span>
                <Input
                  v-model:value={writeParentLink.value}
                  placeholder="https://xxx.feishu.cn/wiki/..."
                />
                <span style={{ fontSize: '12px', color: '#8c8c8c' }}>
                  新文档将创建在此目录下
                </span>
              </div>
              <div style={S.writeField}>
                <span style={S.writeLabel}>文档标题</span>
                <Input
                  v-model:value={writeTitle.value}
                  placeholder="如：XXX 服务告警处理 SOP"
                />
              </div>
              <div style={{ display: 'flex', justifyContent: 'flex-end', gap: '8px' }}>
                <Button onClick={() => { writeModalVisible.value = false; }}>取消</Button>
                <Button type="primary" loading={writeLoading.value} disabled={!previewBody.value} onClick={handleWrite}>
                  写入
                </Button>
              </div>
            </>
          )}
        </Modal>
      </div>
    );
  },
});
