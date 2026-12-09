/**
 * ExperimentHarnessPanel
 *
 * Side-panel chat for the eval-center create / edit pages. Sends user
 * input to /chat/send with source=experiment_harness, polls
 * pending-trace, parses EXPERIMENT_PATCH blocks via parseExperimentPatch,
 * and emits patches through onPatchApply for the parent to merge into
 * the controlled ExperimentForm.
 *
 * Trimmed copy of AgentHarnessPanel: no field-refine cache, no
 * idle-state quick actions, no per-field dialog dictionary — just a
 * single conversation stream per page mount. Visual style mirrors
 * AgentHarnessPanel exactly so the eval-center "feels the same" as
 * agent config.
 *
 * Draft persistence is handled by the parent: this component exposes
 * ``getDialogSnapshot()`` / ``applyDialogSnapshot(snap)`` so the parent
 * can checkpoint to localStorage on a debounce. The component itself
 * is otherwise stateless across mounts — closing and re-opening the
 * panel resets the conversation, unless the parent restores from
 * localStorage via the snapshot API.
 */

import {
  ReloadOutlined,
  RobotOutlined,
} from '@ant-design/icons-vue';
import { Spin, Tag, Tooltip, message as antMessage } from 'ant-design-vue';
import { Marked } from 'marked';
import {
  defineComponent,
  nextTick,
  onBeforeUnmount,
  onMounted,
  type CSSProperties,
  type PropType,
  ref,
  watch,
} from 'vue';

import { ChatInput } from '@/components/ChatInput';
import ChatResource from '@/resources/chat';

import {
  parseAndStripExperimentPatches,
  type ExperimentPatch,
} from './parseExperimentPatch';
import { validateExperimentFormValue } from '../experimentFormHydrate';

const marked = new Marked({ breaks: true, gfm: true });
const renderMarkdown = (md: string): string => {
  const html = marked.parse(md);
  return typeof html === 'string' ? html : '';
};

export type ExperimentHarnessMode = 'generate' | 'edit';

export interface ChatMsg {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  isStreaming?: boolean;
}

export interface ExperimentDialogSnapshot {
  messages: ChatMsg[];
  sessionId: string;
  /** Pending trace can be resumed by polling /pendingTrace after reload. */
  pendingTraceId: string;
}

const POLL_INTERVAL = 1500;

const styles: Record<string, CSSProperties> = {
  panel: {
    display: 'flex',
    flexDirection: 'column',
    width: '100%',
    height: '100%',
    backgroundColor: '#fff',
    overflow: 'hidden',
    position: 'relative',
  },
  header: {
    padding: '12px 16px',
    borderBottom: '1px solid #f0f0f0',
    display: 'flex',
    alignItems: 'center',
    gap: '8px',
    fontWeight: 600,
    fontSize: '13px',
    color: '#1a1a2e',
    flexShrink: 0,
  },
  headerIcon: {
    width: '24px',
    height: '24px',
    borderRadius: '6px',
    background: 'linear-gradient(135deg, #6c5ce7, #a29bfe)',
    color: '#fff',
    display: 'inline-flex',
    alignItems: 'center',
    justifyContent: 'center',
    fontSize: '12px',
    flexShrink: 0,
  },
  headerActions: {
    marginLeft: 'auto',
    display: 'flex',
    alignItems: 'center',
    gap: '2px',
  },
  headerIconBtn: {
    display: 'inline-flex',
    alignItems: 'center',
    justifyContent: 'center',
    width: '26px',
    height: '26px',
    borderRadius: '5px',
    border: 'none',
    background: 'none',
    cursor: 'pointer',
    color: '#8c8c8c',
    fontSize: '13px',
    transition: 'all 0.15s',
  },
  modeBadge: {
    fontWeight: 500,
    fontSize: '11px',
    margin: 0,
  },
  messages: {
    flex: 1,
    overflowY: 'auto',
    padding: '14px 16px',
    display: 'flex',
    flexDirection: 'column',
    gap: '12px',
    minHeight: '0',
  },
  msgUser: {
    alignSelf: 'flex-end',
    maxWidth: '85%',
    backgroundColor: '#f3f0ff',
    border: '1px solid #ece9fa',
    borderRadius: '10px 10px 2px 10px',
    padding: '8px 12px',
    whiteSpace: 'pre-wrap',
    fontSize: '13px',
    lineHeight: '1.6',
    color: '#1a1a2e',
    wordBreak: 'break-word',
  },
  msgAssistant: {
    alignSelf: 'flex-start',
    maxWidth: '92%',
    fontSize: '13px',
    lineHeight: '1.65',
    color: '#1a1a2e',
    wordBreak: 'break-word',
  },
  inputArea: {
    padding: '10px 14px 12px',
    borderTop: '1px solid #f0f0f0',
    flexShrink: 0,
    backgroundColor: '#fcfcfd',
  },
};

function modeLabel(mode: ExperimentHarnessMode, copyFromName?: string): string {
  if (mode === 'edit') return '编辑现有实验';
  if (copyFromName) return `复制：${copyFromName}`;
  return '从零生成';
}

function buildOpening(
  mode: ExperimentHarnessMode,
  copyFromName?: string,
): string {
  if (mode === 'edit') {
    return '想调整这个实验的哪一块？(采样 / evaluator / agreement / 报告)';
  }
  if (copyFromName) {
    return [
      `我看到你复制了 **${copyFromName}**，希望调整哪些地方？`,
      '',
      '常见方向：换数据源 / 调采样率 / 改 evaluator / 调 agreement 阈值。',
      '',
      '如果不知从何下手，告诉我 "先看看现状"，我帮你回放。',
    ].join('\n');
  }
  return [
    '我会帮你把自然语言需求转成实验配置，并实时填到左侧表单。',
    '',
    '先告诉我：**你想评测什么？想判断它哪方面好不好？**',
    '',
    '不用一次说全，比如“评测告警分析 Agent 的结论是否准确”就可以。后面的数据源、采样、evaluator 我会一步步帮你确认。',
  ].join('\n');
}

export default defineComponent({
  name: 'ExperimentHarnessPanel',
  props: {
    mode: {
      type: String as PropType<ExperimentHarnessMode>,
      required: true,
    },
    /** Snapshot of the form value sent on every chat send so the AI sees
     *  what's currently in the form. */
    snapshot: {
      type: Object as PropType<Record<string, any>>,
      default: () => ({}),
    },
    /** When the create page is invoked with ?copyFrom=, the parent passes
     *  ``{experiment_id, name, original_description}`` here so the AI can
     *  detect the copy-create scenario (mirrors the skill's §1.5). */
    copySource: {
      type: Object as PropType<
        { experiment_id: string; name: string; original_description?: string } | null
      >,
      default: null,
    },
    /** AI emits patches; parent merges into formData. */
    onPatchApply: {
      type: Function as PropType<(patch: ExperimentPatch) => void>,
      required: true,
    },
    /** Close-button click handler (parent toggles panelOpen). */
    onClose: {
      type: Function as PropType<() => void>,
      required: true,
    },
    /** Optional: restore conversation from localStorage on mount. The
     *  parent reads from localStorage, hands us the snapshot, and we
     *  rehydrate. Setup-time read (synchronous), so prop must be ready
     *  before mount. */
    initialDialogSnapshot: {
      type: Object as PropType<ExperimentDialogSnapshot | null>,
      default: null,
    },
    /** Each conversation-state change calls this so the parent can
     *  debounce-write to localStorage. */
    onDialogSnapshotChange: {
      type: Function as PropType<(snap: ExperimentDialogSnapshot) => void>,
      default: () => {},
    },
  },
  setup(props, ctx) {
    // ── Conversation state ──────────────────────────────────────
    const messages = ref<ChatMsg[]>([]);
    const inputValue = ref('');
    const sending = ref(false);
    const sessionId = ref('');
    const pendingTraceId = ref('');
    const messagesEl = ref<HTMLDivElement>();
    let pollTimer: ReturnType<typeof setInterval> | null = null;
    /** Consecutive polls where trace is null — used to detect stale traces. */
    let nullTraceCount = 0;
    const MAX_NULL_TRACE = 5;
    /** Total poll ticks since last send — hard ceiling to prevent infinite loops. */
    let totalPollTicks = 0;
    const MAX_POLL_TICKS = 120; // ~4 min at 2s interval
    /** Per-message bag of already-applied patch signatures (JSON-stringified).
     *  Lets streaming polls re-extract patches as the message grows without
     *  double-applying. */
    const appliedPatchSignatures = new Map<string, Set<string>>();

    // Restore from initial snapshot if present.
    const __initial = props.initialDialogSnapshot;
    if (__initial && Array.isArray(__initial.messages)) {
      messages.value = __initial.messages.slice();
      sessionId.value = __initial.sessionId || '';
      pendingTraceId.value = __initial.pendingTraceId || '';
      if (pendingTraceId.value) {
        sending.value = true;
        const last = messages.value[messages.value.length - 1];
        if (last?.role === 'assistant' && !last.content) {
          last.isStreaming = true;
        }
      }
    }

    // Push opening message on first mount if conversation is empty
    // (after potential restore).
    if (!messages.value.length) {
      messages.value.push({
        id: 'opening',
        role: 'assistant',
        content: buildOpening(props.mode, props.copySource?.name),
      });
    }

    const emitSnapshot = () => {
      props.onDialogSnapshotChange({
        messages: messages.value.slice(),
        sessionId: sessionId.value,
        pendingTraceId: pendingTraceId.value,
      });
    };

    // Persist-snapshot watcher — every meaningful state change.
    watch(
      [messages, sessionId, pendingTraceId] as const,
      () => emitSnapshot(),
      { deep: true },
    );

    const scrollToBottom = () => {
      nextTick(() => {
        const el = messagesEl.value;
        if (el) el.scrollTop = el.scrollHeight;
      });
    };

    // ── Patch extraction ────────────────────────────────────────
    const applyNewPatchesFromMessage = (msg: ChatMsg) => {
      if (msg.role !== 'assistant') return;
      const { patches } = parseAndStripExperimentPatches(msg.content);
      if (!patches.length) return;
      let bag = appliedPatchSignatures.get(msg.id);
      if (!bag) {
        bag = new Set<string>();
        appliedPatchSignatures.set(msg.id, bag);
      }
      for (const p of patches) {
        const sig = JSON.stringify(p);
        if (bag.has(sig)) continue;
        bag.add(sig);
        try {
          props.onPatchApply(p);
        } catch (e) {
          console.warn('onPatchApply threw:', e);
        }
      }
    };

    // ── Polling ─────────────────────────────────────────────────
    const stopPolling = () => {
      if (pollTimer) {
        clearInterval(pollTimer);
        pollTimer = null;
      }
    };
    const startPolling = () => {
      if (pollTimer) return;
      pollTimer = setInterval(pollPending, POLL_INTERVAL);
    };

    const restoreSessionMessages = async () => {
      if (!sessionId.value) return false;
      try {
        const detailRes = await ChatResource.getSessionDetail({
          params: {
            sessionId: sessionId.value,
            source: 'experiment_harness',
          },
          hideLoading: true,
        });
        const msgs = detailRes?.data?.body?.messages || [];
        if (!msgs.length) return false;
        const next: ChatMsg[] = msgs.map((m: any, idx: number) => ({
          id: m.traceId ? `${m.traceId}-${m.role}` : `msg-${idx}`,
          role: m.role,
          content: m.content || '',
        }));
        // Prepend the opening message so the conversation looks complete.
        const opening: ChatMsg = {
          id: 'opening',
          role: 'assistant',
          content: buildOpening(props.mode, props.copySource?.name),
        };
        messages.value = [opening, ...next];
        for (const m of next) applyNewPatchesFromMessage(m);
        return true;
      } catch {
        return false;
      }
    };

    /** Give up on the pending trace and try to recover what we can. */
    const abandonPendingTrace = async () => {
      stopPolling();
      pendingTraceId.value = '';
      sending.value = false;
      nullTraceCount = 0;

      // Best-effort: pull whatever the server persisted for this session.
      const restored = await restoreSessionMessages();
      if (!restored) {
        // Strip the stale streaming placeholder so the user sees
        // the last real messages instead of a permanent "thinking…".
        const last = messages.value[messages.value.length - 1];
        if (last?.role === 'assistant' && !last.content) {
          messages.value.pop();
        } else if (last?.role === 'assistant' && last.isStreaming) {
          last.isStreaming = false;
        }
      }
      scrollToBottom();
    };

    const pollPending = async () => {
      const traceId = pendingTraceId.value;
      if (!traceId) {
        stopPolling();
        return;
      }
      totalPollTicks++;
      if (totalPollTicks >= MAX_POLL_TICKS) {
        console.warn('[ExperimentHarness] poll ceiling reached, abandoning');
        await abandonPendingTrace();
        return;
      }
      try {
        const res = await ChatResource.getPendingTrace({
          params: { traceId },
          hideLoading: true,
        });
        const trace = res?.data?.body?.trace;

        if (!trace) {
          nullTraceCount++;
          if (nullTraceCount >= MAX_NULL_TRACE) {
            await abandonPendingTrace();
          }
          return;
        }

        nullTraceCount = 0;

        if (trace.answered) {
          pendingTraceId.value = '';
          sending.value = false;
          stopPolling();

          const restored = await restoreSessionMessages();
          if (!restored) {
            // Server says answered but session has no messages (agent crashed).
            const last = messages.value[messages.value.length - 1];
            if (last?.role === 'assistant') {
              last.content = last.content || '抱歉，处理过程出现异常，请重试。';
              last.isStreaming = false;
            }
          }
          scrollToBottom();
          return;
        }

        // Streaming partial — overwrite last assistant message.
        const partial = trace?.partial_answer || trace?.answer || '';
        if (partial) {
          const last = messages.value[messages.value.length - 1];
          if (last?.role === 'assistant') {
            last.content = partial;
            last.isStreaming = true;
            applyNewPatchesFromMessage(last);
          }
        }
      } catch {
        /* swallow polling errors; next tick will retry */
      }
    };

    onMounted(async () => {
      if (pendingTraceId.value) {
        await pollPending();
        if (pendingTraceId.value) startPolling();
        scrollToBottom();
        return;
      }
      // If we restored messages from the snapshot (localStorage draft),
      // keep them as-is — no need to re-fetch from the server, which
      // may have lost the session (server restart, TTL expiry, etc.).
      // Only re-fetch when the snapshot was empty (no user messages)
      // but a sessionId exists (e.g. snapshot only stored the sessionId).
      const hasRestoredMessages = messages.value.some((m) => m.role === 'user');
      if (sessionId.value && !hasRestoredMessages) {
        await restoreSessionMessages();
        scrollToBottom();
      }
    });

    // ── Send ────────────────────────────────────────────────────
    const send = async () => {
      const query = inputValue.value.trim();
      if (!query || sending.value) return;
      sending.value = true;
      inputValue.value = '';
      totalPollTicks = 0;
      nullTraceCount = 0;

      const tempUserId = `tmp-user-${Date.now()}`;
      messages.value.push({ id: tempUserId, role: 'user', content: query });
      scrollToBottom();

      try {
        // Snapshot we ship to the AI: current form value + (if create-page
        // copy-from) the copy_source marker so the skill's §1.5 can detect
        // the scenario.
        const snapshotPayload: Record<string, any> = { ...props.snapshot };
        if (props.copySource) {
          snapshotPayload.copy_source = props.copySource;
        }
        // Attach client-side validation so the AI sees which required
        // fields are still missing and can proactively fill them.
        try {
          const vr = validateExperimentFormValue(props.snapshot as any);
          if (!vr.ok) {
            snapshotPayload._validation_error = vr.message;
          }
        } catch { /* validation should never block sending */ }

        const res = await ChatResource.sendMessage({
          question: query,
          sessionId: sessionId.value || '',
          source: 'experiment_harness',
          experimentHarnessMode: props.mode,
          experimentSnapshot: snapshotPayload,
        });
        const body = res?.data?.body;
        if (!body?.traceId || !body?.sessionId) {
          throw new Error('Invalid response');
        }
        sessionId.value = body.sessionId;
        pendingTraceId.value = body.traceId;
        const userMsg = messages.value.find((m) => m.id === tempUserId);
        if (userMsg) userMsg.id = `${body.traceId}-user`;
        messages.value.push({
          id: `${body.traceId}-assistant`,
          role: 'assistant',
          content: '',
          isStreaming: true,
        });
        scrollToBottom();
        startPolling();
      } catch (e: any) {
        const status = e?.response?.data?.status;
        antMessage.error(status?.detail || '发送失败，请重试');
        const idx = messages.value.findIndex((m) => m.id === tempUserId);
        if (idx !== -1) messages.value.splice(idx, 1);
        sending.value = false;
        inputValue.value = query;
      }
    };

    // ── Reset (header reload icon) ─────────────────────────────
    const handleReset = () => {
      stopPolling();
      messages.value = [
        {
          id: 'opening',
          role: 'assistant',
          content: buildOpening(props.mode, props.copySource?.name),
        },
      ];
      sessionId.value = '';
      pendingTraceId.value = '';
      sending.value = false;
      appliedPatchSignatures.clear();
      scrollToBottom();
    };

    // ── Imperative API for parent (page wrappers) ──────────────
    ctx.expose({
      getDialogSnapshot: (): ExperimentDialogSnapshot => ({
        messages: messages.value.slice(),
        sessionId: sessionId.value,
        pendingTraceId: pendingTraceId.value,
      }),
      hasUserMessages: (): boolean =>
        messages.value.some((m) => m.role === 'user'),
      reset: handleReset,
    });

    onBeforeUnmount(() => {
      stopPolling();
    });

    const placeholder = () =>
      props.mode === 'edit'
        ? '描述要调整的字段（例：把采样率改成 0.05）'
        : '描述你想要的实验…';

    return () => (
      <div style={styles.panel} class="experiment-harness-panel">
        {/* Scoped styles for in-message patch markers + ChatInput focus.
            ``_[已写入：xxx]_`` renders as ``<em>`` via marked → we re-skin
            <em> inside this panel as a small purple pill so the visual
            language matches the page-wide accent (rather than generic
            italic gray). 「_思考中…_」 also gets the pill, which is fine
            visually. */}
        <style>{`
          .experiment-harness-panel .ai-msg em {
            display: inline-block;
            font-style: normal;
            background: rgba(108, 92, 231, 0.10);
            color: #6c5ce7;
            padding: 1px 8px;
            border-radius: 10px;
            font-size: 11px;
            font-weight: 500;
            line-height: 18px;
            margin: 1px 0;
          }
          .experiment-harness-panel .ai-msg p:first-child { margin-top: 0; }
          .experiment-harness-panel .ai-msg p:last-child { margin-bottom: 0; }
          .experiment-harness-panel .ai-msg p { margin: 6px 0; }
          .experiment-harness-panel .ai-msg ul,
          .experiment-harness-panel .ai-msg ol { margin: 6px 0; padding-left: 20px; }
          .experiment-harness-panel .ai-msg code {
            background: #f5f5f7;
            padding: 1px 5px;
            border-radius: 3px;
            font-size: 12px;
            font-family: ui-monospace, SFMono-Regular, monospace;
          }
          .experiment-harness-panel .ai-msg strong { color: #1a1a2e; }
        `}</style>
        <div style={styles.header}>
          <span style={styles.headerIcon}>
            <RobotOutlined />
          </span>
          <span>AI 助填</span>
          {/* Mode label inline next to title — was its own row, but it
              only carried two characters of meaning ("从零生成" /
              "编辑现有实验") and the dedicated row felt empty.
              Co-locating with the title saves vertical space and keeps
              the panel header at one tight row. */}
          <Tag color="purple" style={styles.modeBadge}>
            {modeLabel(props.mode, props.copySource?.name)}
          </Tag>
          {sending.value ? <Spin size="small" style={{ marginLeft: '4px' }} /> : null}
          <div style={styles.headerActions}>
            <Tooltip title="清空对话重来">
              <button
                style={styles.headerIconBtn}
                onClick={handleReset}
                aria-label="重置"
              >
                <ReloadOutlined />
              </button>
            </Tooltip>
            {/* No close button — the panel is toggled by the side icon
                in the page wrapper (mirrors the preview-drawer toggle). */}
          </div>
        </div>

        <div style={styles.messages} ref={messagesEl}>
          {messages.value.map((m) => {
            if (m.role === 'user') {
              return (
                <div key={m.id} style={styles.msgUser}>
                  {m.content}
                </div>
              );
            }
            const { display } = parseAndStripExperimentPatches(m.content);
            const text = display || (m.isStreaming ? '_思考中…_' : '');
            return (
              <div
                key={m.id}
                class="ai-msg"
                style={styles.msgAssistant}
                innerHTML={renderMarkdown(text)}
              />
            );
          })}
        </div>

        <div style={styles.inputArea}>
          <ChatInput
            value={inputValue.value}
            imageUrls={[]}
            disabled={sending.value}
            placeholder={placeholder()}
            rows={1}
            onSend={() => send()}
            onValueChange={(val: string) => {
              inputValue.value = val;
            }}
            onImageUrlsChange={() => {
              /* Experiment harness doesn't support image attachments. */
            }}
          />
        </div>
      </div>
    );
  },
});
