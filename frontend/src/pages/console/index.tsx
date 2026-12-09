import {
  AppstoreOutlined,
  CheckCircleOutlined,
  RobotOutlined,
  CheckOutlined,
  CopyOutlined,
  DeleteOutlined,
  DownOutlined,
  LikeOutlined,
  LikeFilled,
  LoadingOutlined,
  MessageOutlined,
  PlusOutlined,
  RightOutlined,
  ShareAltOutlined,
} from '@ant-design/icons-vue';
import { Button, Image, Input, Modal, Select, Spin, Switch, Tooltip, message } from 'ant-design-vue';
import { computed, defineComponent, nextTick, onMounted, onUnmounted, ref, watch } from 'vue';
import { useRoute } from 'vue-router';

import BizResource from '@/resources/biz';
import ChatResource from '@/resources/chat';
import { ChatInput } from '@/components/ChatInput';
import { fetchCurrentUser } from '@/utils/user-cache';
import { fetchViewers } from '@/utils/viewers-cache';

import type { ChatMessageDTO, Message, PendingTraceDTO, Session, SessionSummary, StreamEventDTO, ToolCall } from './types';
import { renderMarkdown } from './markdown';
import { styles } from './styles';

export default defineComponent({
  name: 'ChatPage',
  setup() {
    // --- Siri-style audio wave canvas ---
    const waveCanvasRef = ref<HTMLCanvasElement | null>(null);
    let waveAnimId: number | null = null;

    const initWaveCanvas = () => {
      if (waveAnimId !== null) return; // 防止重复初始化导致多重 requestAnimationFrame 循环
      const canvas = waveCanvasRef.value;
      if (!canvas) return;
      const ctx = canvas.getContext('2d');
      if (!ctx) return;

      const W = 480;
      const H = 160;
      const dpr = window.devicePixelRatio || 1;
      canvas.width = W * dpr;
      canvas.height = H * dpr;
      canvas.style.width = `${W}px`;
      canvas.style.height = `${H}px`;
      ctx.scale(dpr, dpr);

      const WAVE_Y = H * 0.62; // waves sit in the lower portion

      // Wave configs: each has two frequencies for richer curves
      const waves = [
        { amp: 18, freq1: 0.016, freq2: 0.008, speed: 0.024, color: [88, 70, 210], fillAlpha: 0.09, strokeAlpha: 0.28, width: 2.0 },
        { amp: 12, freq1: 0.024, freq2: 0.011, speed: 0.016, color: [118, 95, 225], fillAlpha: 0.06, strokeAlpha: 0.20, width: 1.5 },
        { amp: 8,  freq1: 0.032, freq2: 0.015, speed: 0.036, color: [150, 130, 240], fillAlpha: 0.04, strokeAlpha: 0.14, width: 1.0 },
      ];

      const getWaveY = (x: number, wave: typeof waves[0], time: number, breath: number) => {
        const env = Math.sin((x / W) * Math.PI);
        // Dual-frequency for organic, non-repetitive shape
        const y1 = Math.sin(x * wave.freq1 + time * wave.speed);
        const y2 = Math.sin(x * wave.freq2 - time * wave.speed * 0.7) * 0.4;
        return WAVE_Y + (y1 + y2) * wave.amp * env * breath;
      };

      // Floating fragments: letters of "Atticus" + geometric shapes
      type FragType = 'letter' | 'ring' | 'diamond' | 'cross' | 'dot' | 'triangle';
      interface Fragment {
        x: number; y: number; vx: number; vy: number;
        size: number; type: FragType; char?: string;
        rotation: number; rotSpeed: number;
        alpha: number; pulsePhase: number;
      }
      const fragments: Fragment[] = [];

      // Letters of "Atticus" — spread across the canvas, slightly larger
      const letters = ['A', 't', 't', 'i', 'c', 'u', 's'];
      for (let i = 0; i < letters.length; i++) {
        fragments.push({
          x: 30 + (i / letters.length) * (W - 60) + (Math.random() - 0.5) * 30,
          y: 12 + Math.random() * (H * 0.38),
          vx: (Math.random() - 0.5) * 0.18,
          vy: (Math.random() - 0.5) * 0.12,
          size: 16 + Math.random() * 6,
          type: 'letter',
          char: letters[i],
          rotation: (Math.random() - 0.5) * 0.4,
          rotSpeed: (Math.random() - 0.5) * 0.003,
          alpha: 0.25 + Math.random() * 0.2,
          pulsePhase: Math.random() * Math.PI * 2,
        });
      }

      // Geometric shapes mixed in
      const geoTypes: FragType[] = ['ring', 'diamond', 'cross', 'dot', 'triangle'];
      for (let i = 0; i < 6; i++) {
        fragments.push({
          x: 20 + Math.random() * (W - 40),
          y: 8 + Math.random() * (H * 0.42),
          vx: (Math.random() - 0.5) * 0.22,
          vy: (Math.random() - 0.5) * 0.16,
          size: 4 + Math.random() * 5,
          type: geoTypes[i % geoTypes.length],
          rotation: Math.random() * Math.PI * 2,
          rotSpeed: (Math.random() - 0.5) * 0.012,
          alpha: 0.2 + Math.random() * 0.2,
          pulsePhase: Math.random() * Math.PI * 2,
        });
      }

      const drawFragment = (f: Fragment, time: number) => {
        const pulse = 0.7 + 0.3 * Math.sin(time * 0.015 + f.pulsePhase);
        const a = f.alpha * pulse;
        ctx.save();
        ctx.translate(f.x, f.y);
        ctx.rotate(f.rotation);

        if (f.type === 'letter') {
          // Draw letter
          ctx.font = `600 ${f.size}px -apple-system, "PingFang SC", sans-serif`;
          ctx.textAlign = 'center';
          ctx.textBaseline = 'middle';
          ctx.fillStyle = `rgba(108, 92, 231, ${a})`;
          ctx.fillText(f.char!, 0, 0);
        } else {
          const sz = f.size * (0.9 + 0.1 * pulse);
          ctx.strokeStyle = `rgba(108, 92, 231, ${a})`;
          ctx.fillStyle = `rgba(108, 92, 231, ${a * 0.3})`;
          ctx.lineWidth = 1;

          switch (f.type) {
            case 'ring':
              ctx.beginPath();
              ctx.arc(0, 0, sz, 0, Math.PI * 2);
              ctx.stroke();
              break;
            case 'diamond':
              ctx.beginPath();
              ctx.moveTo(0, -sz); ctx.lineTo(sz * 0.7, 0);
              ctx.lineTo(0, sz); ctx.lineTo(-sz * 0.7, 0);
              ctx.closePath();
              ctx.stroke(); ctx.fill();
              break;
            case 'cross':
              ctx.beginPath();
              ctx.moveTo(-sz, 0); ctx.lineTo(sz, 0);
              ctx.moveTo(0, -sz); ctx.lineTo(0, sz);
              ctx.stroke();
              break;
            case 'dot':
              ctx.beginPath();
              ctx.arc(0, 0, sz * 0.5, 0, Math.PI * 2);
              ctx.fillStyle = `rgba(108, 92, 231, ${a})`;
              ctx.fill();
              break;
            case 'triangle':
              ctx.beginPath();
              ctx.moveTo(0, -sz);
              ctx.lineTo(sz * 0.87, sz * 0.5);
              ctx.lineTo(-sz * 0.87, sz * 0.5);
              ctx.closePath();
              ctx.stroke();
              break;
          }
        }
        ctx.restore();
      };

      let t = 0;

      const draw = () => {
        ctx.clearRect(0, 0, W, H);
        t += 1;
        const breath = 0.65 + 0.35 * Math.sin(t * 0.007);

        // Center glow behind waves
        const glowR = 55 + 12 * Math.sin(t * 0.01);
        const glow = ctx.createRadialGradient(W / 2, WAVE_Y, 0, W / 2, WAVE_Y, glowR);
        glow.addColorStop(0, `rgba(108, 92, 231, ${0.07 + 0.03 * Math.sin(t * 0.012)})`);
        glow.addColorStop(1, 'rgba(108, 92, 231, 0)');
        ctx.fillStyle = glow;
        ctx.fillRect(0, 0, W, H);

        // Draw floating fragments (letters + shapes)
        for (const f of fragments) {
          f.x += f.vx;
          f.y += f.vy;
          f.rotation += f.rotSpeed;
          if (f.x < 15 || f.x > W - 15) f.vx *= -1;
          if (f.y < 5 || f.y > H * 0.48) f.vy *= -1;
          drawFragment(f, t);
        }

        // Draw waves — gradient fill + stroke
        for (const wave of waves) {
          const [r, g, b] = wave.color;

          // Build wave path
          const points: [number, number][] = [];
          for (let x = 0; x <= W; x += 2) {
            points.push([x, getWaveY(x, wave, t, breath)]);
          }

          // Filled area: wave to bottom edge, with vertical gradient
          ctx.beginPath();
          ctx.moveTo(points[0][0], points[0][1]);
          for (const [px, py] of points) ctx.lineTo(px, py);
          ctx.lineTo(W, H);
          ctx.lineTo(0, H);
          ctx.closePath();
          const fillGrad = ctx.createLinearGradient(0, WAVE_Y - wave.amp, 0, H);
          fillGrad.addColorStop(0, `rgba(${r},${g},${b},${wave.fillAlpha})`);
          fillGrad.addColorStop(1, `rgba(${r},${g},${b},0)`);
          ctx.fillStyle = fillGrad;
          ctx.fill();

          // Stroke with horizontal gradient (bright center, fading edges)
          ctx.beginPath();
          ctx.moveTo(points[0][0], points[0][1]);
          for (const [px, py] of points) ctx.lineTo(px, py);
          const strokeGrad = ctx.createLinearGradient(0, 0, W, 0);
          strokeGrad.addColorStop(0, `rgba(${r},${g},${b},0)`);
          strokeGrad.addColorStop(0.3, `rgba(${r},${g},${b},${wave.strokeAlpha})`);
          strokeGrad.addColorStop(0.5, `rgba(${r},${g},${b},${wave.strokeAlpha * 1.3})`);
          strokeGrad.addColorStop(0.7, `rgba(${r},${g},${b},${wave.strokeAlpha})`);
          strokeGrad.addColorStop(1, `rgba(${r},${g},${b},0)`);
          ctx.strokeStyle = strokeGrad;
          ctx.lineWidth = wave.width;
          ctx.lineCap = 'round';
          ctx.lineJoin = 'round';
          ctx.stroke();
        }

        waveAnimId = requestAnimationFrame(draw);
      };

      draw();
    };

    const destroyWaveCanvas = () => {
      if (waveAnimId !== null) {
        cancelAnimationFrame(waveAnimId);
        waveAnimId = null;
      }
    };

    // State
    const sessions = ref<Session[]>([]);
    const sessionsLoading = ref(false);

    // 当前选中的 Agent（编码为 "agentType::agentName"）
    const BIZ_STORAGE_KEY = 'atticus-selected-biz';
    const storedBiz = localStorage.getItem(BIZ_STORAGE_KEY);
    const selectedApp = ref<string | undefined>(storedBiz || undefined);
    const lastSelectedApp = ref<string | undefined>(selectedApp.value);

    // 管理员模式：开 -> 使用 /send 接口；关 -> 使用 /open-send 接口
    // 仅对 admin_mode_users 工号白名单内的用户暴露开关；非白名单用户始终走 /open-send
    const ADMIN_MODE_STORAGE_KEY = 'atticus-admin-mode';
    const adminMode = ref<boolean>(localStorage.getItem(ADMIN_MODE_STORAGE_KEY) === '1');
    const canUseAdminMode = ref<boolean>(false);
    watch(adminMode, (val) => {
      localStorage.setItem(ADMIN_MODE_STORAGE_KEY, val ? '1' : '0');
    });

    async function fetchAdminModePermission() {
      try {
        const [user, viewers] = await Promise.all([
          fetchCurrentUser(),
          fetchViewers(),
        ]);
        const employeeNumber = (user?.employeeNumber ?? '').toString().trim();
        canUseAdminMode.value =
          !!employeeNumber && viewers.admin_mode.some((id: string) => (id || '').trim() === employeeNumber);
      } catch {
        canUseAdminMode.value = false;
      }
    }

    // Agent 列表来自后端 /atticus/chat/agents
    const agentOptions = ref<{ key: string; agentType: string; agentName: string; label: string }[]>([]);
    const agentLoading = ref(false);

    const currentSessionId = ref<string | null>(null);
    /** Independent trace-level state for the currently pending request.
     *  Trace polling depends ONLY on this ref — completely decoupled from
     *  the session list so that list polling can freely replace sessions
     *  without breaking the streaming/polling flow. */
    const currentPendingTraceId = ref<string | null>(null);
    const messages = ref<Message[]>([]);
    const messagesLoading = ref(false);
    const inputValue = ref('');
    const inputImageUrls = ref<string[]>([]);
    const isLoading = ref(false);
    const chatAreaRef = ref<HTMLDivElement | null>(null);
    
    // Persist selectedApp to localStorage
    watch(selectedApp, (val) => {
      if (val) {
        localStorage.setItem(BIZ_STORAGE_KEY, val);
      } else {
        localStorage.removeItem(BIZ_STORAGE_KEY);
      }
    });

    // 从后端加载 Agent 列表
    const fetchAgentOptions = async () => {
      agentLoading.value = true;
      try {
        const res = await ChatResource.listAgents();
        const body = res?.data?.body ?? {};
        const raw = Array.isArray(body.data) ? body.data : [];
        agentOptions.value = raw.map((item: any) => {
          const agentType = String(item.agentType || '');
          const agentName = String(item.agentName || '');
          const key = `${agentType}::${agentName}`;
          return {
            key,
            agentType,
            agentName,
            label: String(item.label || `${agentType}${agentName ? ` / ${agentName}` : ''}`),
          };
        });
      } catch (e) {
        console.error('Failed to fetch agent options:', e);
      } finally {
        agentLoading.value = false;
      }
    };

    const findAgentByKey = (key: string | undefined) =>
      agentOptions.value.find(opt => opt.key === key) || null;

    /**
     * 使用自定义 Option 子节点时，optionFilterProp="label" 在 ant-design-vue 中往往不生效，
     * 内置过滤会按 value（agentType::agentName）匹配，导致按展示名/中文搜索不到。
     */
    const filterAgentOption = (input: string, option: any) => {
      const q = input.trim().toLowerCase();
      if (!q) return true;
      if (!option) return false;
      const val = option.value as string | undefined;
      const row = val ? agentOptions.value.find(o => o.key === val) : null;
      const label = row?.label ?? String(option.label ?? '');
      const haystack = [label, row?.agentName, row?.agentType, val].filter(Boolean).join(' ').toLowerCase();
      return haystack.includes(q);
    };

    const getCurrentAgent = () => findAgentByKey(selectedApp.value);

    const parseAgentKey = (key: string | undefined) => {
      if (!key) return { agentType: undefined as string | undefined, agentName: undefined as string | undefined };
      const [agentType, agentName] = key.split('::');
      return {
        agentType: agentType || undefined,
        agentName: agentName || undefined,
      };
    };

    const applyAgentSelection = (val: string | undefined) => {
      selectedApp.value = val;
      lastSelectedApp.value = val;
    };

    const handleAgentChange = (val: any) => {
      const newVal = (val ?? undefined) as string | undefined;
      const hasActiveConversation =
        !!currentSessionId.value && messages.value.length > 0;

      if (hasActiveConversation && lastSelectedApp.value !== undefined && lastSelectedApp.value !== newVal) {
        Modal.confirm({
          title: '切换 Agent',
          content: '当前对话已经在进行中，切换 Agent 可能会造成部分上下文丢失，确定要切换吗？',
          okText: '确认切换',
          cancelText: '取消',
          async onOk() {
            applyAgentSelection(newVal);
          },
          onCancel() {
            applyAgentSelection(lastSelectedApp.value);
          },
        });
      } else {
        applyAgentSelection(newVal);
      }
    };
    
    // --- Session history helpers ---

    /** Format timestamp as relative time */
    const relativeTime = (date: Date): string => {
      const now = Date.now();
      const diff = now - date.getTime();
      const minutes = Math.floor(diff / 60000);
      if (minutes < 1) return '刚刚';
      if (minutes < 60) return `${minutes}分钟前`;
      const hours = Math.floor(minutes / 60);
      if (hours < 24) return `${hours}小时前`;
      const days = Math.floor(hours / 24);
      if (days === 1) return '昨天';
      if (days < 7) return `${days}天前`;
      return `${Math.floor(days / 7)}周前`;
    };

    /** Convert backend SessionSummary to frontend Session */
    const toSession = (s: SessionSummary): Session => {
      const ts = s.latestTime ? new Date(s.latestTime) : (s.startTime ? new Date(s.startTime) : new Date());
      const question = s.question || '新对话';
      const titleText = question.slice(0, 30) + (question.length > 30 ? '...' : '');
      return {
        id: s.sessionId,
        title: titleText,
        timestamp: ts,
        preview: question,
        agentName: s.agentName ?? undefined,
        answered: s.answered !== false,
      };
    };
    
    /** Fetch recent sessions from backend (last 3 weeks) */
    const fetchSessions = async () => {
      
      sessionsLoading.value = true;
      try {
        const now = Date.now();
        const threeWeeksAgo = now - 21 * 24 * 60 * 60 * 1000;
        
        const res = await ChatResource.listSessions({
          params: {
            startTime: threeWeeksAgo,
            endTime: now,
          },
        });
        
        if (res?.data?.body?.data) {
          const apiSessions = (res.data.body.data as SessionSummary[]).map(toSession);
          // Merge: keep local new sessions, replace backend ones
          const localNewSessions = sessions.value.filter(s => s.isLocal);
          sessions.value = [...localNewSessions, ...apiSessions];
        }
      } catch (e) {
        console.error('Failed to fetch sessions:', e);
      } finally {
        sessionsLoading.value = false;
      }
    };
    
    /** Load messages for a specific session.
     *  Also detects pending traceId: if the last message is from user
     *  (no assistant reply yet), its traceId is the one awaiting answer.
     */
    /**
     * Load messages for a specific session.
     * Also detects pending traceId: if the last message is from user
     * (no assistant reply yet), its traceId is the one awaiting answer.
     *
     * @param showLoading — if true, show the full-screen spinner while
     *   loading. Pass false when called from polling (avoids DOM
     *   destruction that resets scroll position).
     */
    const fetchSessionDetail = async (sessionId: string, showLoading = true) => {
      if (showLoading) messagesLoading.value = true;
      try {
        const res = await ChatResource.getSessionDetail({
          params: { sessionId },
        });
        
        if (res?.data?.body?.messages) {
          const rawMessages = res.data.body.messages as ChatMessageDTO[];
          const apiMessages = rawMessages.map(
            (m, idx) => ({
              id: m.traceId ? `${m.traceId}-${m.role}` : `${sessionId}-${idx}`,
              role: m.role,
              content: m.content,
              timestamp: m.timestamp ? new Date(m.timestamp) : new Date(),
              traceId: m.traceId || undefined,
              forkedFrom: m.forkedFrom || undefined,
              imageUrls: m.imageUrls || undefined,
            } as Message),
          );
          messages.value = apiMessages;
          scrollToBottom();

          // Restore feedback state from API response
          for (const m of rawMessages) {
            if (m.feedback && m.traceId) {
              feedbackSet.value.add(m.traceId);
            }
          }

          // Detect pending trace: last message is user → awaiting assistant reply
          const last = rawMessages[rawMessages.length - 1];
          if (last && last.role === 'user' && last.traceId) {
            currentPendingTraceId.value = last.traceId;

            // Add assistant placeholder so the polling handler has a
            // message to update with streaming events / content.
            messages.value.push({
              id: `${last.traceId}-assistant`,
              role: 'assistant',
              content: '',
              timestamp: new Date(),
              isStreaming: true,
              toolCalls: [],
              traceId: last.traceId,
            });
            scrollToBottom();
          } else {
            currentPendingTraceId.value = null;
          }
        }
      } catch (e) {
        console.error('Failed to fetch session detail:', e);
        message.error('加载对话记录失败');
      } finally {
        if (showLoading) {
          messagesLoading.value = false;
          // Chat area DOM is re-created after loading clears;
          // scroll in the next tick once Vue has rendered it.
          scrollToBottom();
        }
      }
    };
    
    const route = useRoute();

    onMounted(async () => {
      nextTick(() => initWaveCanvas());
      fetchAgentOptions();
      fetchAdminModePermission();
      await fetchSessions();

      const querySessionId = route.query.sessionId as string | undefined;
      if (querySessionId) {
        const exists = sessions.value.find(s => s.id === querySessionId);
        if (exists) {
          selectSession(querySessionId);
        }
      }
    });
    
    // --- Polling ---
    const POLL_INTERVAL = 5000; // 5 seconds (session list)
    const TRACE_POLL_INTERVAL = 2000; // 2 seconds (pending trace — faster for streaming)

    // 1) Session list polling — refreshes sidebar answered status
    let listPollTimer: ReturnType<typeof setInterval> | null = null;

    const hasPendingSessions = computed(() =>
      sessions.value.some(s => !s.isLocal && s.answered === false),
    );

    const pollSessionList = async () => {
      try {
        const now = Date.now();
        const threeWeeksAgo = now - 21 * 24 * 60 * 60 * 1000;
        const res = await ChatResource.listSessions({
          params: { startTime: threeWeeksAgo, endTime: now },
          hideLoading: true,
        });
        if (res?.data?.body?.data) {
          const apiSessions = (res.data.body.data as SessionSummary[]).map(toSession);
          // Simply replace — trace polling state lives in the independent
          // `currentPendingTraceId` ref, so no merge logic needed here.
          sessions.value = apiSessions;
        }
      } catch {
        // silent fail
      }
    };

    const startListPolling = () => {
      if (listPollTimer) return;
      listPollTimer = setInterval(async () => {
        await pollSessionList();
        if (!hasPendingSessions.value) stopListPolling();
      }, POLL_INTERVAL);
    };

    const stopListPolling = () => {
      if (listPollTimer) {
        clearInterval(listPollTimer);
        listPollTimer = null;
      }
    };

    watch(hasPendingSessions, (pending) => {
      if (pending) {
        startListPolling();
      } else {
        stopListPolling();
      }
    }, { immediate: true });

    // 空态与非空态切换时启停音波动画，避免无谓的 requestAnimationFrame 循环
    watch(
      () => messages.value.length,
      (newLen, oldLen) => {
        if (newLen > 0 && oldLen === 0) {
          destroyWaveCanvas();
        } else if (newLen === 0 && oldLen !== undefined && oldLen > 0) {
          nextTick(() => initWaveCanvas());
        }
      },
    );

    // 2) Pending trace polling — only when viewing a pending session
    let tracePollTimer: ReturnType<typeof setInterval> | null = null;

    /** Whether the currently viewed session is pending an answer.
     *  Depends ONLY on the independent `currentPendingTraceId` ref —
     *  completely decoupled from the session list. */
    const isViewingPendingSession = computed(() => {
      return currentPendingTraceId.value !== null;
    });

    /** Map backend StreamEventDTO[] into a flat ToolCall[] list */
    const mapEventsToToolCalls = (events: StreamEventDTO[]): ToolCall[] => {
      const calls: ToolCall[] = [];
      // Track run_id → ToolCall for updating status on _end events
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
          if (existing) {
            existing.status = 'completed';
          }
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

    /** Build nested tree: attach tools with parentId to their subagent's children */
    const buildNestedToolCalls = (flat: ToolCall[]): ToolCall[] => {
      const topLevel: ToolCall[] = [];
      const subagentMap = new Map<string, ToolCall>();

      // First pass: collect subagents
      for (const tc of flat) {
        if (tc.isSubagent) {
          subagentMap.set(tc.id, tc);
          tc.children = [];
        }
      }

      // Second pass: nest children or keep at top level
      for (const tc of flat) {
        if (tc.parentId && subagentMap.has(tc.parentId)) {
          subagentMap.get(tc.parentId)!.children!.push(tc);
        } else {
          topLevel.push(tc);
        }
      }

      return topLevel;
    };

    const pollCurrentPendingTrace = async () => {
      const traceId = currentPendingTraceId.value;
      const sessionId = currentSessionId.value;
      if (!traceId || !sessionId) return;

      try {
        const res = await ChatResource.getPendingTrace({
          params: { traceId },
          hideLoading: true,
        });
        const trace: PendingTraceDTO | undefined = res?.data?.body?.trace;

        if (!trace) return;

        if (trace.answered) {
          // Answer is final — preserve tool calls, then reload full
          // conversation.  The final poll response still carries events,
          // so we build tool calls from it; otherwise fall back to
          // whatever was accumulated during streaming.
          let finalToolCalls: ToolCall[] | undefined;
          if (trace.events && trace.events.length > 0) {
            const flat = mapEventsToToolCalls(trace.events);
            finalToolCalls = buildNestedToolCalls(flat);
            // Mark all as completed
            const markDone = (tcs: ToolCall[]) => {
              for (const tc of tcs) {
                tc.status = 'completed';
                if (tc.children) markDone(tc.children);
              }
            };
            markDone(finalToolCalls);
          } else {
            const lastMsg = messages.value[messages.value.length - 1];
            if (lastMsg?.role === 'assistant' && lastMsg.toolCalls?.length) {
              finalToolCalls = lastMsg.toolCalls;
            }
          }

          // Reload the full conversation (without spinner)
          await fetchSessionDetail(sessionId, false);

          // Re-attach tool calls to the last assistant message so the
          // user can still see what the AI did (collapsible section).
          if (finalToolCalls && finalToolCalls.length > 0) {
            const lastAssistant = [...messages.value].reverse().find(m => m.role === 'assistant');
            if (lastAssistant) {
              lastAssistant.toolCalls = finalToolCalls;
            }
          }
          return;
        }

        // --- Update assistant message in-place with streaming events ---
        const lastMsg = messages.value[messages.value.length - 1];
        if (!lastMsg || lastMsg.role !== 'assistant') return;

        // Update tool calls from events
        if (trace.events && trace.events.length > 0) {
          const flat = mapEventsToToolCalls(trace.events);
          lastMsg.toolCalls = buildNestedToolCalls(flat);
        }

        if (isNearBottom()) scrollToBottom();
      } catch {
        // silent fail
      }
    };

    const startTracePolling = () => {
      if (tracePollTimer) return;
      tracePollTimer = setInterval(pollCurrentPendingTrace, TRACE_POLL_INTERVAL);
    };

    const stopTracePolling = () => {
      if (tracePollTimer) {
        clearInterval(tracePollTimer);
        tracePollTimer = null;
      }
    };

    watch(isViewingPendingSession, (viewing) => {
      if (viewing) {
        startTracePolling();
      } else {
        stopTracePolling();
      }
    }, { immediate: true });

    onUnmounted(() => {
      destroyWaveCanvas();
      stopListPolling();
      stopTracePolling();
    });
    
    // Computed — split sessions into 3 date groups
    const todaySessions = computed(() => {
      const today = new Date().toDateString();
      return sessions.value.filter(s => s.timestamp.toDateString() === today);
    });
    
    const recentThreeDaysSessions = computed(() => {
      const now = new Date();
      const today = now.toDateString();
      const threeDaysAgo = new Date(now.getTime() - 3 * 24 * 60 * 60 * 1000);
      return sessions.value.filter(s => {
        const ds = s.timestamp.toDateString();
        return ds !== today && s.timestamp >= threeDaysAgo;
      });
    });
    
    const olderSessions = computed(() => {
      const threeDaysAgo = new Date(Date.now() - 3 * 24 * 60 * 60 * 1000);
      const today = new Date().toDateString();
      return sessions.value.filter(s => {
        const ds = s.timestamp.toDateString();
        return ds !== today && s.timestamp < threeDaysAgo;
      });
    });
    
    // Methods
    const scrollToBottom = () => {
      nextTick(() => {
        if (chatAreaRef.value) {
          chatAreaRef.value.scrollTop = chatAreaRef.value.scrollHeight;
        }
      });
    };

    /** 用户是否在底部附近（未主动上滑看历史）。流式更新时仅在此情况下自动滚到底部。 */
    const isNearBottom = (threshold = 80) => {
      const el = chatAreaRef.value;
      if (!el) return true;
      return el.scrollHeight - el.scrollTop - el.clientHeight <= threshold;
    };

    
    /** Reset UI to start a new chat (no session record until first message is sent) */
    const startNewChat = () => {
      currentPendingTraceId.value = null;
      currentSessionId.value = null;
      messages.value = [];
      selectedApp.value = undefined;
      lastSelectedApp.value = undefined;
      destroyWaveCanvas();
      nextTick(() => initWaveCanvas());
    };

    const selectSession = async (sessionId: string) => {
      if (currentSessionId.value === sessionId) return;
      // Clear pending trace FIRST so trace polling stops before we
      // switch context.  fetchSessionDetail will re-set it if the
      // target session has a pending trace.
      currentPendingTraceId.value = null;
      currentSessionId.value = sessionId;
      
      const session = sessions.value.find(s => s.id === sessionId);
      // Only fetch from API for backend sessions (not local new ones)
      if (session && !session.isLocal) {
        await fetchSessionDetail(sessionId);
      } else {
        messages.value = [];
      }
    };
    
    const sendMessage = async () => {
      const query = inputValue.value.trim();
      const currentImages = [...inputImageUrls.value];
      if (!query && currentImages.length === 0) return;
      if (isLoading.value || isViewingPendingSession.value) return;

      const isNewConversation = !currentSessionId.value;
      isLoading.value = true;
      inputValue.value = '';
      inputImageUrls.value = [];

      // --- Step 1: Call /send to get traceId & sessionId ---
      let traceId: string;
      let sessionId: string;
      try {
        const { agentType: agentTypeVal, agentName: agentNameVal } = parseAgentKey(selectedApp.value);
        // 只有白名单内的用户启用了开关时才走 /send；否则一律走 /open-send
        const useAdmin = canUseAdminMode.value && adminMode.value;
        const payload: Record<string, any> = {
          sessionId: currentSessionId.value || '',
          question: query,
          agentName: agentNameVal,
        };
        if (useAdmin) {
          payload.agentType = agentTypeVal || undefined;
        }
        if (currentImages.length > 0) payload.imageUrls = currentImages;
        const sendRes = useAdmin
          ? await ChatResource.sendMessage(payload)
          : await ChatResource.openChat(payload);
        const body = sendRes?.data?.body;
        if (!body?.traceId || !body?.sessionId) {
          throw new Error('Invalid response');
        }
        traceId = body.traceId;
        sessionId = body.sessionId;
      } catch (error: any) {
        console.error('Failed to send message:', error);
        const status = error?.response?.data?.status;
        const msg = status?.code === 10003 ? '请等待当前对话完成后再发送' : '发送失败，请重试';
        message.error(msg);
        isLoading.value = false;
        inputValue.value = query;
        inputImageUrls.value = currentImages;
        return;
      }

      // --- Step 2: Send succeeded — create session & messages in UI ---
      const titleText = (query || '[图片]').slice(0, 20) + ((query || '[图片]').length > 20 ? '...' : '');
      if (isNewConversation) {
        const { agentName: currentAgentName } = parseAgentKey(selectedApp.value);
        const newSession: Session = {
          id: sessionId,
          title: titleText,
          timestamp: new Date(),
          preview: query || '[图片]',
          agentName: currentAgentName,
          answered: false,
        };
        sessions.value.unshift(newSession);
        currentSessionId.value = sessionId;
        currentPendingTraceId.value = traceId;
      } else {
        const session = sessions.value.find(s => s.id === currentSessionId.value);
        if (session && session.title === '新对话') {
          session.title = titleText;
          session.preview = query || '[图片]';
          const { agentName: currentAgentName } = parseAgentKey(selectedApp.value);
          if (currentAgentName) {
            session.agentName = currentAgentName;
          }
        }
        // Mark session as pending answer (sidebar indicator)
        if (session) {
          session.answered = false;
        }
        currentPendingTraceId.value = traceId;
      }

      // Add user message
      const userMessage: Message = {
        id: `${traceId}-user`,
        role: 'user',
        content: query,
        timestamp: new Date(),
        traceId,
        imageUrls: currentImages.length > 0 ? currentImages : undefined,
      };
      messages.value.push(userMessage);
      scrollToBottom();

      // Add assistant message placeholder
      messages.value.push({
        id: `${traceId}-assistant`,
        role: 'assistant',
        content: '',
        timestamp: new Date(),
        isStreaming: true,
        toolCalls: [],
        traceId,
      });
      scrollToBottom();

      // Done — the pendingTrace polling (TRACE_POLL_INTERVAL) will
      // progressively update the assistant message with streaming
      // content and tool calls from Redis, then reload the full
      // conversation once answered=true.
      isLoading.value = false;
    };
    
    const handleQuickAction = (action: string) => {
      inputValue.value = action;
      sendMessage();
    };
    
    // Copy message content to clipboard
    const copiedId = ref<string | null>(null);
    const copyMessage = async (msgId: string, content: string) => {
      try {
        await navigator.clipboard.writeText(content);
        copiedId.value = msgId;
        setTimeout(() => {
          if (copiedId.value === msgId) copiedId.value = null;
        }, 1500);
      } catch {
        message.error('复制失败');
      }
    };

    // Feedback ("有用") state — toggle: 未点则标记有用，已点则取消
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
      } catch {
        message.error('反馈提交失败');
      } finally {
        feedbackLoading.value = null;
      }
    };

    // --- Tool calls collapse/expand ---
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

    /** Count total / completed / running tools across all tool calls */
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

    /** Group leaf tool calls by name with count (for expanded view) */
    const groupToolCalls = (toolCalls: ToolCall[]) => {
      const groups: { tool: string; count: number; status: string }[] = [];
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

      for (const [tool, info] of map) {
        groups.push({ tool, ...info });
      }

      return groups;
    };

    // --- Session deletion ---
    const deleteSession = async (sessionId: string, e?: MouseEvent) => {
      e?.stopPropagation();

      const session = sessions.value.find(s => s.id === sessionId);
      if (!session) return;

      // Local-only session — just remove from list
      if (session.isLocal) {
        sessions.value = sessions.value.filter(s => s.id !== sessionId);
        if (currentSessionId.value === sessionId) {
          currentSessionId.value = null;
          messages.value = [];
        }
        return;
      }

      try {
        await ChatResource.deleteSessions({
          sessionIds: [sessionId],
        });
        sessions.value = sessions.value.filter(s => s.id !== sessionId);
        if (currentSessionId.value === sessionId) {
          currentSessionId.value = null;
          messages.value = [];
        }
        message.success('已删除');
      } catch {
        message.error('删除失败');
      }
    };

    const clearGroupSessions = (groupList: Session[], groupLabel: string) => {
      const backendSessions = groupList.filter(s => !s.isLocal);
      if (backendSessions.length === 0) {
        message.info('暂无历史可清理');
        return;
      }

      Modal.confirm({
        title: `清理「${groupLabel}」的对话`,
        content: `确认删除「${groupLabel}」的 ${backendSessions.length} 条对话记录？数据可在后台恢复。`,
        okText: '确认清理',
        cancelText: '取消',
        okButtonProps: { danger: true },
        async onOk() {
          try {
            const ids = backendSessions.map(s => s.id);
            await ChatResource.deleteSessions({
              sessionIds: ids,
            });
            const idsSet = new Set(ids);
            sessions.value = sessions.value.filter(s => !idsSet.has(s.id));
            if (currentSessionId.value && idsSet.has(currentSessionId.value)) {
              currentSessionId.value = null;
              messages.value = [];
            }
            message.success('已清理');
          } catch {
            message.error('清理失败');
          }
        },
      });
    };

    // --- Share session ---
    const shareSession = async (sessionId: string, e?: MouseEvent) => {
      e?.stopPropagation();
      try {
        const res = await ChatResource.createShare({
          shareType: 'chat',
          sessionId,
        });
        const body = res?.data?.body;
        const status = res?.data?.status;
        if (status?.code !== 0) {
          message.error(status?.detail || '分享失败');
          return;
        }
        const shareUrl = `${window.location.origin}/share/${body.shareId}`;
        await navigator.clipboard.writeText(shareUrl);
        message.success('分享链接已复制到剪贴板');
      } catch {
        message.error('分享失败');
      }
    };

    
    // Render
    return () => (
      <div style={styles.container}>
        {/* Sidebar */}
        <div style={styles.sidebar}>
          <div style={styles.sidebarHeader}>
            <Button
              type="primary"
              style={styles.newChatBtn}
              onClick={startNewChat}
            >
              <PlusOutlined /> 新对话
            </Button>
          </div>
          
          <div style={styles.sessionList}>
            {sessionsLoading.value && sessions.value.length === 0 ? (
              <div style={{ textAlign: 'center', padding: '24px 0', color: 'var(--color-gray)' }}>
                <Spin size="small" />
                <div style={{ marginTop: '8px', fontSize: 'var(--text-xs)' }}>加载对话记录...</div>
              </div>
            ) : (
              <>
                {[
                  { label: '今天', list: todaySessions.value },
                  { label: '最近三天', list: recentThreeDaysSessions.value },
                  { label: '更早之前', list: olderSessions.value },
                ].map(group => group.list.length > 0 && (
                  <div style={styles.dateGroup} key={group.label}>
                    <div
                      class="date-group-header"
                      style={{
                        ...styles.dateLabel,
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                      }}
                    >
                      <span>{group.label}</span>
                      <span
                        class="group-clear-btn"
                        style={{
                          fontSize: '11px',
                          color: 'var(--color-gray)',
                          cursor: 'pointer',
                          opacity: 0,
                          transition: 'opacity 0.15s ease',
                          userSelect: 'none',
                          display: 'inline-flex',
                          alignItems: 'center',
                          gap: '2px',
                        }}
                        onClick={() => clearGroupSessions(group.list, group.label)}
                      >
                        <DeleteOutlined style={{ fontSize: '10px' }} /> 清理
                      </span>
                    </div>
                    {group.list.map(session => {
                      const isActive = currentSessionId.value === session.id;
                      return (
                        <div
                          key={session.id}
                          class="session-item"
                          style={{
                            ...styles.sessionItem,
                            ...(isActive ? styles.sessionItemActive : {}),
                          }}
                          onClick={() => selectSession(session.id)}
                        >
                          <div style={styles.sessionContent}>
                            <div style={styles.sessionTopRow}>
                              <div style={{
                                ...styles.sessionTitle,
                                ...(!session.answered ? { color: 'var(--color-gray)' } : {}),
                              }}>
                                {session.title}
                              </div>
                              <div class="session-time-or-delete" style={{ display: 'flex', alignItems: 'center', gap: '4px', flexShrink: 0 }}>
                                <span class="session-time-text" style={styles.sessionTime}>
                                  {relativeTime(session.timestamp)}
                                </span>
                                <span
                                  class="session-share-icon"
                                  title="分享"
                                  style={{
                                    display: 'none',
                                    cursor: 'pointer',
                                    color: 'var(--color-gray)',
                                    fontSize: '12px',
                                    lineHeight: 1,
                                    padding: '2px',
                                    borderRadius: '3px',
                                  }}
                                  onClick={(e: MouseEvent) => shareSession(session.id, e)}
                                >
                                  <ShareAltOutlined />
                                </span>
                                <span
                                  class="session-del-icon"
                                  title="删除"
                                  style={{
                                    display: 'none',
                                    cursor: 'pointer',
                                    color: 'var(--color-gray)',
                                    fontSize: '12px',
                                    lineHeight: 1,
                                    padding: '2px',
                                    borderRadius: '3px',
                                  }}
                                  onClick={(e: MouseEvent) => deleteSession(session.id, e)}
                                >
                                  <DeleteOutlined />
                                </span>
                              </div>
                            </div>
                            {!session.answered && (
                              <div style={styles.sessionBottomRow}>
                                <LoadingOutlined style={{ fontSize: '10px', color: 'var(--color-gray)', flexShrink: 0 }} />
                              </div>
                            )}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                ))}

                {!sessionsLoading.value && sessions.value.length === 0 && (
                  <div style={{
                    display: 'flex',
                    flexDirection: 'column',
                    alignItems: 'center',
                    padding: '32px 16px',
                    color: 'var(--color-gray)',
                    height: '100%',
                  }}>
                    <MessageOutlined style={{
                      fontSize: '36px',
                      color: 'var(--color-gray-light)',
                      marginBottom: '12px',
                    }} />
                    <div style={{
                      fontSize: 'var(--text-sm)',
                      fontWeight: '500',
                      color: 'var(--color-black)',
                      marginBottom: '6px',
                    }}>
                      还没有对话记录
                    </div>
                    <div style={{
                      fontSize: 'var(--text-xs)',
                      color: 'var(--color-gray)',
                      marginBottom: '24px',
                    }}>
                      点击上方「新对话」开始
                    </div>
                  </div>
                )}
              </>
            )}
          </div>
        </div>
        
        {/* Main Content */}
        <div style={styles.main}>
          {/* Top Agent selector - left header, spaced from content */}
          <div style={{ ...styles.modelBar, justifyContent: 'space-between' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-sm)' }}>
              <RobotOutlined style={{ fontSize: 16, color: 'var(--color-primary)' }} />
              <span style={styles.modelLabel}>当前 Agent</span>
              <Select
                class="console-agent-select"
                value={selectedApp.value}
                placeholder="default"
                allowClear
                showSearch
                filterOption={filterAgentOption}
                loading={agentLoading.value}
                style={{ maxWidth: 400 }}
                dropdownMatchSelectWidth={false}
                dropdownStyle={{ minWidth: 260, maxWidth: 360 }}
                dropdownClassName="agent-dropdown"
                suffixIcon={!agentLoading.value && <DownOutlined style={{ fontSize: '10px' }} />}
                onChange={handleAgentChange}
                options={agentOptions.value.map((opt) => ({
                  value: opt.key,
                  label: opt.label,
                }))}
                v-slots={{
                  option: (item: { label?: string }) => (
                    <div class="agent-option">
                      <div class="agent-option-name">{item.label}</div>
                    </div>
                  ),
                }}
              />
              {canUseAdminMode.value && (
                <Tooltip
                  title={
                    adminMode.value
                      ? '管理员模式已开启：当前可对话任意内容'
                      : '管理员模式已关闭：当前会根据问题进行拦截'
                  }
                >
                  <div
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      gap: '6px',
                      marginLeft: '8px',
                      fontSize: '12px',
                      color: 'var(--color-gray)',
                      userSelect: 'none',
                    }}
                  >
                    <span>管理员模式</span>
                    <Switch
                      size="small"
                      checked={adminMode.value}
                      onChange={(val: boolean) => { adminMode.value = val; }}
                    />
                  </div>
                </Tooltip>
              )}
            </div>
            {currentSessionId.value && messages.value.length > 0 && (
              <Tooltip title="分享此对话">
                <Button
                  type="text"
                  size="small"
                  icon={<ShareAltOutlined />}
                  style={{ color: 'var(--color-gray)', fontSize: '14px' }}
                  onClick={() => shareSession(currentSessionId.value!)}
                />
              </Tooltip>
            )}
          </div>

          {/* Empty State - Centered like ChatGPT */}
          {messagesLoading.value ? (
            <div style={{ flex: 1, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
              <Spin tip="加载对话记录..." />
            </div>
          ) : messages.value.length === 0 ? (
            <div style={styles.emptyStateWrapper}>
              <canvas
                ref={waveCanvasRef}
                style={{ marginBottom: 'var(--space-xl)' }}
              />
              <div style={styles.brandSubtitle}>有什么可以帮你？</div>
              
              {/* Centered Input — Qianwen style */}
              <div style={styles.centeredInputWrapper}>
                <ChatInput
                  value={inputValue.value}
                  imageUrls={inputImageUrls.value}
                  disabled={isLoading.value || isViewingPendingSession.value}
                  placeholder="输入你的问题..."
                  rows={1}
                  onSend={sendMessage}
                  onValueChange={(val: string) => { inputValue.value = val; }}
                  onImageUrlsChange={(urls: string[]) => { inputImageUrls.value = urls; }}
                />
              </div>
              
              {/* Quick Actions - subtle hints */}
              <div style={styles.quickActions}>
                <div
                  class="quick-action-btn"
                  style={styles.quickActionBtn}
                  onClick={() => handleQuickAction('cn-qa-yjob-schedule cpu为什么突增')}
                >
                  cn-qa-yjob-schedule cpu为什么突增
                </div>
                <div
                  class="quick-action-btn"
                  style={styles.quickActionBtn}
                  onClick={() => handleQuickAction('查看 alert-api 最近一小时的性能指标')}
                >
                  查看 alert-api 最近一小时的性能指标
                </div>
                <div
                  class="quick-action-btn"
                  style={styles.quickActionBtn}
                  onClick={() => handleQuickAction('分析cn-qa-yjob-schedule最近的错误日志')}
                >
                  分析cn-qa-yjob-schedule最近的错误日志
                </div>
                 <div
                  class="quick-action-btn"
                  style={styles.quickActionBtn}
                  onClick={() => handleQuickAction('hi')}
                >
                  知无不言...言无不尽...
                </div>
              </div>
            </div>
          ) : (
            <>
          {/* Chat Area - only shown when there are messages */}
          <div style={styles.chatArea} ref={chatAreaRef}>
            {
              messages.value.map((msg, msgIdx) => {
                const isUser = msg.role === 'user';
                const isForked = !!msg.forkedFrom;
                const prevMsg = msgIdx > 0 ? messages.value[msgIdx - 1] : null;
                const showForkedBanner = isForked && msgIdx === 0;
                const showForkedEnd = !isForked && prevMsg?.forkedFrom;

                return (
                  <>
                    {showForkedBanner && (
                      <div style={{
                        display: 'flex',
                        alignItems: 'center',
                        gap: '8px',
                        padding: '8px 12px',
                        marginBottom: '16px',
                        backgroundColor: 'rgba(108, 92, 231, 0.04)',
                        borderRadius: '8px',
                        borderLeft: '3px solid var(--color-primary)',
                        fontSize: '13px',
                        color: 'var(--color-gray)',
                      }}>
                        <ShareAltOutlined style={{ color: 'var(--color-primary)', fontSize: '14px' }} />
                        <span>以下内容来自 <b style={{ color: 'var(--color-black)' }}>{msg.forkedFrom!.originalUserName || msg.forkedFrom!.originalUserId}</b> 的分享</span>
                      </div>
                    )}
                    {showForkedEnd && (
                      <div style={{
                        display: 'flex',
                        alignItems: 'center',
                        gap: '8px',
                        margin: '8px 0 16px',
                        color: 'var(--color-gray)',
                        fontSize: '12px',
                      }}>
                        <div style={{ flex: 1, height: '1px', background: 'var(--color-border)' }} />
                        <span>以上为分享内容，以下为你的对话</span>
                        <div style={{ flex: 1, height: '1px', background: 'var(--color-border)' }} />
                      </div>
                    )}
                  <div
                    key={msg.id}
                    style={{
                      ...styles.messageWrapper,
                      ...(isUser ? styles.messageWrapperUser : styles.messageWrapperBot),
                      ...(isForked ? { opacity: 0.75 } : {}),
                    }}
                  >
                    {/* Message content */}
                    <div class="msg-group" style={isUser ? styles.messageContent : styles.messageContentBot}>
                      {/* Bot label — model name above message */}
                      {!isUser && (
                        <div style={styles.botLabel}>Atticus</div>
                      )}

                      {/* Thinking process — collapsible, above the bubble */}
                      {!isUser && msg.toolCalls && msg.toolCalls.length > 0 && (() => {
                        const isExpanded = expandedToolCalls.value.has(msg.id);
                        const stats = countToolCalls(msg.toolCalls!);
                        const subagent = msg.toolCalls!.find(tc => tc.isSubagent);
                        const summaryText = subagent
                          ? (subagent.agent || subagent.tool)
                            + (subagent.summary
                              ? ` — ${subagent.summary.length > 60 ? subagent.summary.slice(0, 60) + '...' : subagent.summary}`
                              : '')
                          : '工具调用';

                        return (
                          <div
                            class="thinking-block"
                            style={styles.thinkingWrapper}
                          >
                            <div
                              style={{ cursor: 'pointer' }}
                              onClick={() => toggleToolCalls(msg.id)}
                            >
                              <div style={styles.thinkingSummary}>
                                <div style={styles.thinkingSummaryIcon}>
                                  {stats.anyRunning
                                    ? <LoadingOutlined style={{ color: 'var(--color-primary)' }} />
                                    : <CheckCircleOutlined style={{ color: 'var(--color-primary)' }} />}
                                </div>
                                <div style={styles.thinkingSummaryText}>
                                  {summaryText}
                                </div>
                                {stats.total > 0 && (
                                  <div style={styles.thinkingExpandIcon}>
                                    {isExpanded ? <DownOutlined /> : <RightOutlined />}
                                  </div>
                                )}
                              </div>
                              <div style={styles.thinkingStatus}>
                                {stats.anyRunning
                                  ? (stats.runningTool
                                    ? `正在执行 ${stats.runningTool}` + (stats.total > 1 ? ` · ${stats.completed}/${stats.total}` : '')
                                    : '正在准备...')
                                  : `已完成 ${stats.total} 个步骤`}
                              </div>
                              {isExpanded && (
                                <div style={styles.thinkingDetails}>
                                  {groupToolCalls(msg.toolCalls!).map(g => (
                                    <div key={g.tool} style={styles.thinkingDetailItem}>
                                      <CheckCircleOutlined style={{ fontSize: '10px', color: 'var(--color-primary)', flexShrink: 0 }} />
                                      <span style={styles.thinkingToolName}>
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

                      {/* Answer bubble */}
                      <div
                        class={!isUser ? 'markdown-body' : ''}
                        style={{
                          ...styles.messageBubble,
                          ...(isUser ? styles.userBubble : styles.botBubble),
                        }}
                        {...(!isUser && msg.content && !msg.isStreaming
                          ? { innerHTML: renderMarkdown(msg.content) }
                          : {})}
                      >
                        {isUser ? (
                          <>
                            {msg.imageUrls && msg.imageUrls.length > 0 && (
                              <div style={{ display: 'flex', flexWrap: 'wrap' as const, gap: '6px', marginBottom: msg.content ? '8px' : '0' }}>
                                <Image.PreviewGroup>
                                  {msg.imageUrls.map((url, i) => (
                                    <Image
                                      key={i}
                                      src={url}
                                      alt={`图片${i + 1}`}
                                      width={200}
                                      style={{ maxHeight: '200px', borderRadius: 'var(--radius-sm)', objectFit: 'cover' as const, cursor: 'pointer' }}
                                    />
                                  ))}
                                </Image.PreviewGroup>
                              </div>
                            )}
                            {msg.content}
                          </>
                        ) : (msg.isStreaming
                            ? <div class="typing-indicator"><span class="dot" /><span class="dot" /><span class="dot" /></div>
                            : null)}
                      </div>
                      {/* Meta row: time + action icons below message */}
                      {msg.content && !msg.isStreaming && (
                        <div
                          style={{
                            display: 'flex',
                            alignItems: 'center',
                            marginTop: '6px',
                            gap: '12px',
                            justifyContent: isUser ? 'flex-end' : 'flex-start',
                          }}
                        >
                          {/* Timestamp */}
                          <span style={{ fontSize: '11px', color: 'var(--color-gray)', userSelect: 'none' }}>
                            {msg.timestamp.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', second: '2-digit' })}
                          </span>
                          {/* Copy */}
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
                            onClick={() => copyMessage(msg.id, msg.content)}
                          >
                            {copiedId.value === msg.id
                              ? <><CheckOutlined style={{ fontSize: '12px', color: 'var(--color-primary)' }} /> <span style={{ color: 'var(--color-primary)' }}>已复制</span></>
                              : <CopyOutlined style={{ fontSize: '12px' }} />}
                          </div>
                          {/* Feedback — assistant only，可再次点击取消 */}
                          {!isUser && msg.traceId && (
                            <Tooltip title={feedbackSet.value.has(msg.traceId!) ? '点击可取消' : undefined} placement="top">
                              <div
                                class={feedbackSet.value.has(msg.traceId!) ? 'msg-feedback-done' : 'msg-copy-btn'}
                                style={{
                                  display: 'flex',
                                  alignItems: 'center',
                                  gap: '4px',
                                  cursor: 'pointer',
                                  fontSize: '12px',
                                  color: feedbackSet.value.has(msg.traceId!) ? 'var(--color-primary)' : 'var(--color-gray)',
                                  transition: 'opacity 0.15s ease',
                                  userSelect: 'none',
                                }}
                                onClick={() => msg.traceId && submitFeedback(msg.traceId)}
                              >
                                {feedbackSet.value.has(msg.traceId!)
                                  ? <><LikeFilled style={{ fontSize: '12px' }} /> <span>已反馈</span></>
                                  : <><LikeOutlined style={{ fontSize: '12px' }} /> <span>有用</span></>}
                              </div>
                            </Tooltip>
                          )}
                        </div>
                      )}
                    </div>
                  </div>
                  </>
                );
              })
            }
          </div>
          
          {/* Input Area — Qianwen style */}
          <div style={styles.inputArea}>
            <div style={styles.inputWrapper}>
              <ChatInput
                value={inputValue.value}
                imageUrls={inputImageUrls.value}
                disabled={isLoading.value || isViewingPendingSession.value}
                placeholder="输入你的问题..."
                rows={1}
                onSend={sendMessage}
                onValueChange={(val: string) => { inputValue.value = val; }}
                onImageUrlsChange={(urls: string[]) => { inputImageUrls.value = urls; }}
              />
              <div
                style={{
                  ...styles.inputHint,
                  marginTop: 'var(--space-md)',
                }}
              >
                <span>按 Enter 发送，Shift + Enter 换行</span>
              </div>
             </div>
          </div>
            </>
          )}
        </div>
      </div>
    );
  },
});
