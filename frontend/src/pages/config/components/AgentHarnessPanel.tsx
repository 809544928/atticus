/**
 * AgentHarnessPanel
 *
 * 常驻**侧面板**（非浮层）。和左侧表单并排排列，让用户能"边看 AI 填表
 * 边对话"，这是 plan 里"实时受控更新+闪烁高亮"体验的前提。
 *
 * 三种 mode：
 * - generate     ：从零生成（创建主路径，默认展开）
 * - regenerate   ：基于现有 cfg 重新生成（编辑页 "重新生成" 按钮）
 * - field_refine ：单字段微调（字段旁 "AI 帮我改" 按钮）
 *
 * 通过 ChatResource 把消息发到 source=agent_harness 路由，轮询
 * pendingTrace 拉取最新 assistant 内容；当出现 AGENT_PATCH 块时，解析为
 * patch 并触发 props.onPatchApply 写回左侧表单。
 *
 * 面板只负责对话与产 patch；保存按钮仍在 edit.tsx 中。
 */

import {
  ArrowLeftOutlined,
  ReloadOutlined,
  RobotOutlined,
  ShareAltOutlined,
} from '@ant-design/icons-vue';
import { Image, Spin, Tag, Tooltip, message } from 'ant-design-vue';
import { Marked } from 'marked';
import type { CSSProperties, PropType } from 'vue';
import {
  computed,
  defineComponent,
  nextTick,
  onBeforeUnmount,
  ref,
  watch,
} from 'vue';

import { ChatInput } from '@/components/ChatInput';
import ChatResource from '@/resources/chat';

const marked = new Marked({ breaks: true, gfm: true });
const renderMarkdown = (md: string): string => {
  const html = marked.parse(md);
  return typeof html === 'string' ? html : '';
};

export type AgentHarnessMode =
  | 'generate'
  | 'regenerate'
  | 'field_refine'
  | 'idle';

/** 手动模式下 idle 态的快捷入口：点击 → 切到对应字段的 field_refine */
export interface QuickFieldAction {
  field: string;
  label: string;
}

const PATCH_BEGIN = '<!-- AGENT_PATCH -->';
const PATCH_END = '<!-- AGENT_PATCH_END -->';

export interface AgentPatch {
  agent_name?: string;
  description?: string;
  feishu_root_link?: string;
  analysis_guidelines?: string;
  domain_knowledge?: string;
  metrics_sources?: any[];
  mcp_servers?: any[];
}

/** Best-effort 清理 LLM 输出的常见噪音，让 JSON.parse 更稳：
 *  - 去掉 ```json``` / ``` 围栏
 *  - 去掉行注释 `// ...` 与块注释
 *  - 去掉数组/对象尾部逗号
 *  失败时返回原文，让上层捕获异常并提示。
 */
function sanitizeJsonish(raw: string): string {
  let s = raw.trim();
  // strip leading fence
  s = s.replace(/^```(?:json|jsonc)?\s*\n?/i, '');
  // strip trailing fence
  s = s.replace(/\n?```\s*$/i, '');
  // remove block comments
  s = s.replace(/\/\*[\s\S]*?\*\//g, '');
  // remove line comments
  s = s.replace(/(^|[^:])\/\/[^\n\r]*/g, '$1');
  // remove trailing commas before } or ]
  s = s.replace(/,(\s*[}\]])/g, '$1');
  return s.trim();
}

/** AGENT_PATCH 块的中文字段名，用于"已写入: xxx"提示。 */
const FIELD_LABELS: Record<string, string> = {
  agent_name: '名称',
  description: '描述',
  feishu_root_link: '飞书根节点',
  analysis_guidelines: '分析指引',
  domain_knowledge: '领域知识',
  metrics_sources: '数据源',
  mcp_servers: 'MCP',
};

/** 单条 AGENT_PATCH 块的解析结果。 */
interface PatchBlockResult {
  /** JSON 解析后的 patch；malformed 时为 null。 */
  patch: AgentPatch | null;
  /** 真正能被前端识别（应用到 form）的字段（中文标签）。 */
  appliedLabels: string[];
  /** 原因：解析或映射失败时给用户的提示。 */
  failReason: string;
}

function classifyPatchBlock(rawJson: string): PatchBlockResult {
  if (!rawJson.trim()) {
    return { patch: null, appliedLabels: [], failReason: '空 patch 块' };
  }
  let parsed: any;
  try {
    parsed = JSON.parse(sanitizeJsonish(rawJson));
  } catch (e: any) {
    return {
      patch: null,
      appliedLabels: [],
      failReason: `JSON 解析错误：${e?.message || '未知'}`,
    };
  }
  if (!parsed || typeof parsed !== 'object') {
    return {
      patch: null,
      appliedLabels: [],
      failReason: 'patch 不是 JSON 对象',
    };
  }
  const labels: string[] = [];
  const stringFields: (keyof AgentPatch)[] = [
    'agent_name',
    'description',
    'feishu_root_link',
    'analysis_guidelines',
    'domain_knowledge',
  ];
  for (const k of stringFields) {
    if (k in parsed && typeof parsed[k] === 'string') {
      labels.push(FIELD_LABELS[k as string] || (k as string));
    }
  }
  if (Array.isArray(parsed.metrics_sources))
    labels.push(FIELD_LABELS.metrics_sources);
  if (Array.isArray(parsed.mcp_servers)) labels.push(FIELD_LABELS.mcp_servers);
  if (labels.length === 0) {
    return {
      patch: null,
      appliedLabels: [],
      failReason:
        'patch 内没有可识别的字段（字段名拼写错误？或值不是字符串/数组）',
    };
  }
  return { patch: parsed as AgentPatch, appliedLabels: labels, failReason: '' };
}

/**
 * 一次扫描同时产出 patches + 用于展示的对话文本：
 * - 解析成功的 patch 块 → "_[已写入：分析指引、领域知识]_"
 * - 解析失败的 patch 块 → "_[⚠️ 配置写入失败：xxx]_"，避免对话里说"已写入"但表单实际没动。
 * - 未闭合的 patch 块（仍在流式输出）→ "_[AI 正在写入配置]_"
 */
export function parseAndStripAgentPatches(content: string): {
  patches: AgentPatch[];
  display: string;
} {
  if (!content) return { patches: [], display: '' };
  const patches: AgentPatch[] = [];
  let display = '';
  let cursor = 0;
  while (cursor < content.length) {
    const begin = content.indexOf(PATCH_BEGIN, cursor);
    if (begin === -1) {
      display += content.slice(cursor);
      break;
    }
    display += content.slice(cursor, begin);
    const end = content.indexOf(PATCH_END, begin + PATCH_BEGIN.length);
    if (end === -1) {
      display += '\n_[AI 正在写入配置]_\n';
      cursor = content.length;
      break;
    }
    const raw = content.slice(begin + PATCH_BEGIN.length, end).trim();
    cursor = end + PATCH_END.length;
    const result = classifyPatchBlock(raw);
    if (result.patch) {
      patches.push(result.patch);
      display += `_[已写入：${result.appliedLabels.join('、')}]_`;
    } else {
      display += `_[⚠️ 配置写入失败：${result.failReason}]_`;
    }
  }
  return { patches, display };
}

/** 仅取 patches；外部只通过 onPatchApply 回调消费，本函数仅在面板内使用。 */
function extractAgentPatches(content: string): AgentPatch[] {
  return parseAndStripAgentPatches(content).patches;
}

interface ChatMsg {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  isStreaming?: boolean;
  /** 用户消息上的图片附件 URL 列表（与 SOP Harness 一致；后端 ChatResource 会回传同名字段）。 */
  imageUrls?: string[];
}

const POLL_INTERVAL = 1500;

/* 样式与 sop-harness 右侧对话面板对齐（父容器控宽/控高）。 */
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
  headerActions: {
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
  modeBar: {
    display: 'flex',
    alignItems: 'center',
    gap: '8px',
    padding: '8px 16px',
    borderBottom: '1px solid #f5f5f5',
    backgroundColor: '#fafafa',
    flexShrink: 0,
    fontSize: '12px',
    color: '#595959',
  },
  modeBadge: {
    fontWeight: 600,
    fontSize: '11px',
  },
  messages: {
    flex: 1,
    overflowY: 'auto',
    padding: '16px 20px',
    display: 'flex',
    flexDirection: 'column',
    gap: '16px',
    minHeight: '0',
  },
  msgUser: {
    alignSelf: 'flex-end',
    maxWidth: '85%',
    backgroundColor: '#e8f4fd',
    borderRadius: '12px 12px 2px 12px',
    padding: '10px 14px',
    whiteSpace: 'pre-wrap',
    fontSize: '13px',
    lineHeight: '1.6',
    color: '#1a1a2e',
    wordBreak: 'break-word',
  },
  msgAssistant: {
    alignSelf: 'flex-start',
    maxWidth: '90%',
    fontSize: '13px',
    lineHeight: '1.6',
    color: '#1a1a2e',
    wordBreak: 'break-word',
  },
  empty: {
    color: '#bfbfbf',
    textAlign: 'center',
    padding: '40px 0',
    fontSize: '13px',
    lineHeight: '1.7',
  },
  inputArea: {
    padding: '12px 16px',
    borderTop: '1px solid #f0f0f0',
    flexShrink: 0,
  },
  /* idle 态：居中引导 + 快捷按钮 */
  idleWrap: {
    flex: 1,
    display: 'flex',
    flexDirection: 'column',
    alignItems: 'stretch',
    justifyContent: 'center',
    padding: '24px 20px',
    gap: '20px',
    overflowY: 'auto',
  },
  idleIntro: {
    textAlign: 'center',
    fontSize: '13px',
    color: '#595959',
    lineHeight: '1.7',
  },
  idleActionsLabel: {
    fontSize: '12px',
    color: '#8c8c8c',
    marginBottom: '4px',
    textAlign: 'center',
  },
  idleActions: {
    display: 'flex',
    flexDirection: 'column',
    gap: '8px',
  },
  idleActionBtn: {
    display: 'flex',
    alignItems: 'center',
    gap: '10px',
    padding: '10px 14px',
    border: '1px solid #e8e8e8',
    borderRadius: '8px',
    backgroundColor: '#fff',
    cursor: 'pointer',
    fontSize: '13px',
    color: '#1a1a2e',
    textAlign: 'left',
    transition: 'all 0.15s',
  },
  idleActionIcon: {
    width: '24px',
    height: '24px',
    borderRadius: '6px',
    backgroundColor: '#e6f4ff',
    color: '#1677ff',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    fontSize: '12px',
    flexShrink: 0,
  },
};

function modeLabel(
  mode: AgentHarnessMode,
  targetField?: string,
  targetFieldLabel?: string,
): string {
  if (mode === 'regenerate') return '重新生成';
  if (mode === 'field_refine')
    return `微调字段 · ${targetFieldLabel || targetField || '未指定'}`;
  if (mode === 'idle') return '待命';
  return '从零生成';
}

/**
 * 字段级 AI 辅助开场白：每个字段两套（"空 → 从 0 生成" / "已有内容 → 在现有基础上优化"）。
 * 设计原则：给出 2-4 个可以直接照抄的例子，让用户对着模仿，而不是自己抽象。
 */
const FIELD_REFINE_PROMPTS: Record<string, { empty: string; refine: string }> =
  {
    description: {
      empty: [
        '想给这个 agent 写一句什么样的**描述**？告诉我它的核心用途就行，例：',
        '- "排查支付服务超时告警"',
        '- "监控订单成功率，每天巡检"',
        '- "分析用户留存，季度复盘时用"',
        '',
        '一句话讲清楚 **做什么 + 关注什么** 即可，剩下的我会帮你润色。',
      ].join('\n'),
      refine: [
        '现在的描述已经有内容了，告诉我想往哪个方向调整即可，例：',
        '- "突出巡检场景而不是排障"',
        '- "加上覆盖的服务范围（比如交易域 4 个核心服务）"',
        '- "表达更精炼，去掉技术细节"',
        '',
        '我会在现有描述基础上改写，不会推翻重来。',
      ].join('\n'),
    },
    analysis_guidelines: {
      empty: [
        '想给 agent 立什么样的**人格 / 能力边界 / 启发式**？随便说一两句方向就行，例：',
        '- 能力边界："只负责 trade 域，不处理 marketing 相关问题"',
        '- 诊断启发式："涉及金钱的告警先过对账维度"',
        '- 对话偏好："证据不足就明说不知道，不要硬答"',
        '',
        '**有这个 agent 对应服务的 GitLab 仓库地址吗？** 贴过来我会粗读一下 README / docs / 关键代码，再回来跟你确认能力边界 / 启发式，写出来更准。',
        '没仓库也行，告诉我 agent 大概干什么，我顺着展开成完整一段。',
      ].join('\n'),
      refine: [
        '现有指引已经有内容了，告诉我想怎么调整即可，例：',
        '- "加一条：涉及风控的告警优先看反作弊数据"',
        '- "口吻更克制一点，少用断言"',
        '- "把跟 marketing 域相关的两条删掉"',
        '- "整体压缩到 800 字以内"',
        '',
        '**如果想让我基于实际服务来改，可以顺手贴一下对应服务的 GitLab 仓库 URL**——我会粗读 README / docs / 关键代码后回放给你确认，再动手；没有也行，按你的描述直接改。',
        '我只在现有基础上改，不动用户没要求的内容。',
      ].join('\n'),
    },
    domain_knowledge: {
      empty: [
        '想给 agent 喂什么**业务背景**？随便说一两点就行，例：',
        '- 业务术语："OMS = 订单管理系统"、"campaign = 营销活动"',
        '- 服务链路："gateway → business-svc → worker"、"order-create → order-pay → order-ship"',
        '- 全局约定："金额字段单位都是分"、"*_at 都是 Asia/Shanghai"',
        '- 业务域定位："本 agent 只负责订单域，不管商品 / 库存"',
        '',
        '**有这个 agent 对应服务的 GitLab 仓库地址吗？** 贴过来我会粗读一下 README / docs / 关键代码，提炼业务概念回放给你确认，再写进领域知识。',
        '业务方维护了术语表 wiki？**直接贴一份飞书 URL** 给我也行。',
      ].join('\n'),
      refine: [
        '现有领域知识已经有内容了，告诉我想怎么调整即可，例：',
        '- "补充上下游服务的拓扑关系"',
        '- "删掉过于具体的字段说明，那些靠数据源 comment 即可"',
        '- "整体改成一份飞书 wiki URL，业务方独立维护"',
        '',
        '**如果想让我基于实际服务来改，可以顺手贴一下对应服务的 GitLab 仓库 URL**——我会粗读 README / docs / 关键代码后回放给你确认，再动手；没有也行，按你的描述直接改。',
        '我只在现有基础上改，不动用户没要求的内容。',
      ].join('\n'),
    },
  };

function buildOpeningPrompt(
  mode: AgentHarnessMode,
  targetField?: string,
  targetFieldLabel?: string,
  currentValue?: string,
): string {
  if (mode === 'regenerate') {
    return '想从哪些方面调整这个 Agent？我会基于左侧现有配置覆盖式重写。';
  }
  if (mode === 'field_refine') {
    const f = targetFieldLabel || targetField || '该字段';
    const hasContent = !!(currentValue || '').trim();
    const tpl = targetField ? FIELD_REFINE_PROMPTS[targetField] : undefined;
    if (tpl) {
      return hasContent ? tpl.refine : tpl.empty;
    }
    // 兜底：未在 FIELD_REFINE_PROMPTS 配置的字段保持原通用文案。
    return `想怎么改 **${f}**？告诉我改动方向，我只动这一个字段。`;
  }
  if (mode === 'idle') return '';
  return [
    '想要一个什么样的 agent？可以照下面三项写（**先写一项也行**，剩下的我会追问你）：',
    '',
    '- **要做什么**：排查 / 监控 / 巡检 / 分析…（动作 + 目标）',
    '- **关注对象**：哪个服务、接口、业务、表或数据源',
    '- **使用时机**：什么场景下会用它（例：收到告警时、每天定点巡检、人工排查时）',
    '',
    '几个可以照抄改的例子：',
    '',
    '- 排查支付服务超时告警，看 mysql 慢查询和 phabricator 工单，告警触发时用',
    '- 监控订单成功率，关注 trade 库 t_order 表，每天定点巡检',
    '- 分析用户留存，基于 hive 数仓 user_event 表，季度复盘时用',
    '',
    '> 完全没头绪也没事，把脑子里的一句话扔过来就行，我一步步问你。',
    '> 如果你说不清细节但**知道服务的代码仓地址**（GitLab URL），贴过来即可——我会主动读 README / docs / 关键代码，自己把空缺补上再来跟你确认。',
  ].join('\n');
}

/** 从 snapshot 取字段当前值；prompt 内嵌 JSON 字段（analysis_guidelines / domain_knowledge）也能正确取出。 */
function readSnapshotFieldValue(
  snapshot: Record<string, any> | null | undefined,
  field: string,
): string {
  if (!snapshot || !field) return '';
  if (field === 'analysis_guidelines' || field === 'domain_knowledge') {
    const raw = snapshot.prompt;
    if (typeof raw !== 'string' || !raw) return '';
    try {
      const obj = JSON.parse(raw);
      const v = obj?.[field];
      return typeof v === 'string' ? v : '';
    } catch {
      return '';
    }
  }
  const v = snapshot[field];
  return typeof v === 'string' ? v : '';
}

export default defineComponent({
  name: 'AgentHarnessPanel',
  props: {
    mode: {
      type: String as PropType<AgentHarnessMode>,
      required: true,
    },
    targetField: { type: String, default: '' },
    /** Human-friendly name of the target field (for display only) */
    targetFieldLabel: { type: String, default: '' },
    /** Current form snapshot — sent to backend so AI knows what's already in the form. */
    snapshot: {
      type: Object as PropType<Record<string, any>>,
      default: () => ({}),
    },
    /** Where assistant should display "agent_name" — defaults to default if blank. */
    agentName: { type: String, default: '' },
    /** idle 态的快捷按钮列表（手动模式下用） */
    quickActions: {
      type: Array as PropType<QuickFieldAction[]>,
      default: () => [],
    },
    /** 是否在 field_refine 态显示返回按钮（回到 idle） */
    backable: { type: Boolean, default: false },
    /** Triggered each time AI emits an AGENT_PATCH; merge into formData on caller side. */
    onPatchApply: {
      type: Function as PropType<(patch: AgentPatch) => void>,
      required: true,
    },
    /** idle 快捷按钮点击，父层据此切 mode/targetField */
    onRequestField: {
      type: Function as PropType<(field: string) => void>,
      default: () => {},
    },
    /** field_refine 下的返回按钮 */
    onBackToIdle: {
      type: Function as PropType<() => void>,
      default: () => {},
    },
    /** 创建页草稿恢复：仅在 setup() 时读取一次；后续变化不会重新应用。
     *  形如 { fieldDialogs: Record<key, FieldDialog> }，恢复时所有
     *  pendingTraceId/sending 会被强制清零，防止跨页面刷新卡在轮询。 */
    initialDraftSnapshot: {
      type: Object as PropType<{ fieldDialogs?: Record<string, any> } | null>,
      default: null,
    },
  },
  setup(props, ctx) {
    /* ------------------------------------------------------------------
     * 按字段缓存的对话状态（fieldDialogs）。
     *
     * 每条用户路径（generate / regenerate / field_refine:<fieldName>）独立
     * 维护一段对话上下文（messages / sessionId / pendingTraceId /
     * inputValue / imageUrls / sending），切走再切回来不丢上下文。
     *
     * 清空时机由父组件主动调用 `clearAllCachedDialogs()`（创建/取消/返回/
     * 切到 AI 生成 tab），其余切换一律「保留」。
     *
     * polling 改为按 traceId 反查目标 dialog（active or cache），实现
     * "切走的字段 trace 也能继续 poll，结果落到对应缓存"。
     * ------------------------------------------------------------------ */
    interface FieldDialog {
      messages: ChatMsg[];
      sessionId: string;
      pendingTraceId: string;
      inputValue: string;
      imageUrls: string[];
      sending: boolean;
    }

    const fieldDialogs = ref<Record<string, FieldDialog>>({});

    /** 首屏从草稿恢复 fieldDialogs（仅 setup 阶段执行一次，必须在 immediate watch 触发前）。
     *  恢复时强制清零 pendingTraceId/sending，避免跨页面刷新卡死。 */
    const __initialDraft = props.initialDraftSnapshot;
    if (
      __initialDraft &&
      __initialDraft.fieldDialogs &&
      typeof __initialDraft.fieldDialogs === 'object'
    ) {
      const restored: Record<string, FieldDialog> = {};
      for (const [k, raw] of Object.entries(__initialDraft.fieldDialogs)) {
        if (!raw || typeof raw !== 'object') continue;
        const d = raw as Partial<FieldDialog>;
        restored[k] = {
          messages: Array.isArray(d.messages) ? d.messages.slice() : [],
          sessionId: typeof d.sessionId === 'string' ? d.sessionId : '',
          pendingTraceId: '', // 强制清零（不跨页面续 poll）
          inputValue: typeof d.inputValue === 'string' ? d.inputValue : '',
          imageUrls: Array.isArray(d.imageUrls) ? d.imageUrls.slice() : [],
          sending: false, // 强制清零
        };
      }
      fieldDialogs.value = restored;
    }

    /** 当前 active 对话的 key；空串表示没有任何活动对话（idle 态）。 */
    let activeDialogKey = '';

    const messages = ref<ChatMsg[]>([]);
    const inputValue = ref('');
    const imageUrls = ref<string[]>([]);
    const sending = ref(false);
    const sessionId = ref('');
    const pendingTraceId = ref('');
    let pollTimer: ReturnType<typeof setInterval> | null = null;
    /** Patches keyed by message id; we re-extract on each poll so streaming partial JSON
     * doesn't yield duplicates. 全局共享（key 含 traceId，不会跨字段冲突）。 */
    const appliedPatchSignatures = new Map<string, Set<string>>();
    const messagesEl = ref<HTMLDivElement>();

    /** props.mode + props.targetField → 缓存 key。 */
    const computeDialogKey = (
      mode: AgentHarnessMode,
      target: string,
    ): string => {
      if (mode === 'idle') return '';
      if (mode === 'field_refine') return `field:${target || ''}`;
      return mode;
    };

    const scrollToBottom = () => {
      nextTick(() => {
        const el = messagesEl.value;
        if (el) el.scrollTop = el.scrollHeight;
      });
    };

    const stopPolling = () => {
      if (pollTimer) {
        clearInterval(pollTimer);
        pollTimer = null;
      }
    };

    const startPolling = () => {
      if (pollTimer) return;
      pollTimer = setInterval(pollAllPending, POLL_INTERVAL);
    };

    /** Apply any new patches contained in an assistant message; dedup on JSON-stringified
     * patch so re-renders don't double-apply. */
    const applyNewPatchesFromMessage = (msg: ChatMsg) => {
      if (msg.role !== 'assistant') return;
      const patches = extractAgentPatches(msg.content);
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

    /** 通过 traceId 反查目标 dialog（active 或某个 cache key）。
     *  返回值在 poll 异步过程中可能"过时"（用户切走了），所以每次写之前都
     *  重新查一遍。 */
    type DialogTarget = { kind: 'active' } | { kind: 'cache'; key: string };

    const findTargetForTrace = (traceId: string): DialogTarget | null => {
      if (pendingTraceId.value === traceId) return { kind: 'active' };
      for (const [k, d] of Object.entries(fieldDialogs.value)) {
        if (d.pendingTraceId === traceId) return { kind: 'cache', key: k };
      }
      return null;
    };

    const getMessages = (t: DialogTarget): ChatMsg[] => {
      if (t.kind === 'active') return messages.value;
      return fieldDialogs.value[t.key]?.messages || [];
    };

    const setMessages = (t: DialogTarget, msgs: ChatMsg[]) => {
      if (t.kind === 'active') {
        messages.value = msgs;
      } else {
        const d = fieldDialogs.value[t.key];
        if (d) d.messages = msgs;
      }
    };

    const getSessionId = (t: DialogTarget): string => {
      if (t.kind === 'active') return sessionId.value;
      return fieldDialogs.value[t.key]?.sessionId || '';
    };

    const completeTrace = (t: DialogTarget) => {
      if (t.kind === 'active') {
        pendingTraceId.value = '';
        sending.value = false;
      } else {
        const d = fieldDialogs.value[t.key];
        if (d) {
          d.pendingTraceId = '';
          d.sending = false;
        }
      }
    };

    /** 收集所有需要 poll 的 traceId（active + cache）。 */
    const collectPendingTraceIds = (): string[] => {
      const ids = new Set<string>();
      if (pendingTraceId.value) ids.add(pendingTraceId.value);
      for (const d of Object.values(fieldDialogs.value)) {
        if (d.pendingTraceId) ids.add(d.pendingTraceId);
      }
      return Array.from(ids);
    };

    const pollAllPending = async () => {
      const ids = collectPendingTraceIds();
      if (ids.length === 0) {
        stopPolling();
        return;
      }
      await Promise.all(ids.map(pollOne));
    };

    const pollOne = async (traceId: string) => {
      try {
        const res = await ChatResource.getPendingTrace({
          params: { traceId },
          hideLoading: true,
        });
        const trace = res?.data?.body?.trace;
        if (!trace) return;

        // 异步回来时重新定位目标（用户可能在等响应时切了字段）。
        const target = findTargetForTrace(traceId);
        if (!target) return;

        if (trace.answered) {
          completeTrace(target);

          // 拉取完整对话以拿到最终 answer（流式时可能不完整）。
          try {
            const detailRes = await ChatResource.getSessionDetail({
              params: {
                sessionId: getSessionId(target),
                source: 'agent_harness',
              },
              hideLoading: true,
            });
            const msgs = detailRes?.data?.body?.messages || [];
            if (msgs.length) {
              const next: ChatMsg[] = msgs.map((m: any, idx: number) => ({
                id: m.traceId ? `${m.traceId}-${m.role}` : `msg-${idx}`,
                role: m.role,
                content: m.content || '',
                imageUrls: m.imageUrls || undefined,
              }));
              setMessages(target, next);
              for (const m of next) applyNewPatchesFromMessage(m);
            }
          } catch {
            /* keep streamed messages on detail-fetch failure */
          }
          if (target.kind === 'active') scrollToBottom();
          return;
        }

        // 流式中：覆写目标 dialog 最后一条 assistant 消息的内容。
        const partial = trace?.partial_answer || trace?.answer || '';
        if (partial) {
          const list = getMessages(target);
          const last = list[list.length - 1];
          if (last?.role === 'assistant') {
            last.content = partial;
            applyNewPatchesFromMessage(last);
          }
        }
      } catch {
        /* swallow polling errors */
      }
    };

    const sendChat = async (autoMessage?: string) => {
      const query = (autoMessage ?? inputValue.value).trim();
      // autoMessage（系统拼接的自动追问）从来不带图片；正常用户输入则把当前图片附件一并发出。
      const currentImages = autoMessage ? [] : [...imageUrls.value];
      // 后端允许"文字或图片至少一项"——只图片无文字也应当能发出去。
      if ((!query && currentImages.length === 0) || sending.value) return;

      // 闭包捕获本次发送所属 dialog key；若 await 期间用户切走字段，回写时
      // 要落到原 dialog（缓存）而非新 active state。
      const dispatchKey = activeDialogKey;

      sending.value = true;
      if (!autoMessage) {
        inputValue.value = '';
        imageUrls.value = [];
      }

      const tempUserId = `tmp-user-${Date.now()}`;
      const tempUserMsg: ChatMsg = {
        id: tempUserId,
        role: 'user',
        content: query,
        imageUrls: currentImages.length > 0 ? currentImages : undefined,
      };
      messages.value.push(tempUserMsg);
      scrollToBottom();

      try {
        const payload: Record<string, any> = {
          question: query,
          sessionId: sessionId.value || '',
          agentName: (props.agentName || 'default').trim() || 'default',
          source: 'agent_harness',
          agentHarnessMode: props.mode,
          agentSnapshot: props.snapshot || {},
        };
        if (props.mode === 'field_refine' && props.targetField) {
          payload.agentTargetField = props.targetField;
        }
        if (currentImages.length > 0) payload.imageUrls = currentImages;

        const res = await ChatResource.sendMessage(payload);
        const body = res?.data?.body;
        if (!body?.traceId || !body?.sessionId) {
          throw new Error('Invalid response');
        }

        const assistantMsg: ChatMsg = {
          id: `${body.traceId}-assistant`,
          role: 'assistant',
          content: '',
          isStreaming: true,
        };

        if (activeDialogKey === dispatchKey) {
          sessionId.value = body.sessionId;
          pendingTraceId.value = body.traceId;
          const userMsg = messages.value.find((m) => m.id === tempUserId);
          if (userMsg) userMsg.id = `${body.traceId}-user`;
          messages.value.push(assistantMsg);
          scrollToBottom();
        } else {
          // 用户在 await 期间切走，把结果落到原 dialog 缓存里。
          const d = fieldDialogs.value[dispatchKey];
          if (d) {
            d.sessionId = body.sessionId;
            d.pendingTraceId = body.traceId;
            const idx = d.messages.findIndex((m) => m.id === tempUserId);
            if (idx !== -1) {
              d.messages[idx] = {
                ...d.messages[idx],
                id: `${body.traceId}-user`,
              };
            }
            d.messages.push(assistantMsg);
            d.sending = true;
          }
        }
        startPolling();
      } catch (e: any) {
        console.error('agent harness send failed:', e);
        const status = e?.response?.data?.status;
        message.error(status?.detail || '发送失败，请重试');

        if (activeDialogKey === dispatchKey) {
          const idx = messages.value.findIndex((m) => m.id === tempUserId);
          if (idx !== -1) messages.value.splice(idx, 1);
          sending.value = false;
          if (!autoMessage) inputValue.value = query;
        } else {
          const d = fieldDialogs.value[dispatchKey];
          if (d) {
            const idx = d.messages.findIndex((m) => m.id === tempUserId);
            if (idx !== -1) d.messages.splice(idx, 1);
            d.sending = false;
            if (!autoMessage) d.inputValue = query;
          }
        }
      }
    };

    /** 仅清「显示中的对话」状态；不动 fieldDialogs 缓存，不停 polling
     *  （poll 还要照顾仍在 sending 的其他缓存字段）。 */
    const clearActive = () => {
      messages.value = [];
      inputValue.value = '';
      imageUrls.value = [];
      sessionId.value = '';
      pendingTraceId.value = '';
      sending.value = false;
    };

    /** 把当前 active 对话状态写回缓存（在切走前调用）。 */
    const snapshotActiveToCache = (key: string) => {
      if (!key) return;
      fieldDialogs.value[key] = {
        messages: messages.value.slice(),
        sessionId: sessionId.value,
        pendingTraceId: pendingTraceId.value,
        inputValue: inputValue.value,
        imageUrls: imageUrls.value.slice(),
        sending: sending.value,
      };
    };

    /** 从缓存恢复对话；返回是否命中缓存。 */
    const loadFromCache = (key: string): boolean => {
      const cached = fieldDialogs.value[key];
      if (!cached) return false;
      messages.value = cached.messages.slice();
      sessionId.value = cached.sessionId;
      pendingTraceId.value = cached.pendingTraceId;
      inputValue.value = cached.inputValue;
      imageUrls.value = cached.imageUrls.slice();
      sending.value = cached.sending;
      return true;
    };

    /** 清掉所有缓存 + active state + polling + patch 去重表。
     *  仅在父组件确认"切 tab / 路由离开"时调用。 */
    const clearAllCachedDialogs = () => {
      stopPolling();
      fieldDialogs.value = {};
      clearActive();
      activeDialogKey = '';
      appliedPatchSignatures.clear();
    };

    /** 是否允许分享当前 active dialog（要有 sessionId + 有 user 消息）。 */
    const canShareActive = computed(
      () => !!sessionId.value && messages.value.some((m) => m.role === 'user'),
    );

    const handleShareChat = async () => {
      if (!canShareActive.value) {
        message.warning('暂无可分享的对话内容');
        return;
      }
      try {
        const res = await ChatResource.createShare({
          shareType: 'agent_harness',
          sessionId: sessionId.value,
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

    /** active + 任意缓存 dialog 中是否存在 user 消息。 */
    const hasUserMessages = (): boolean => {
      if (messages.value.some((m) => m.role === 'user')) return true;
      for (const d of Object.values(fieldDialogs.value)) {
        if (d.messages.some((m) => m.role === 'user')) return true;
      }
      return false;
    };

    /** mode/targetField 变化 → swap：把当前 active 写回缓存，再加载新 key 的缓存
     *  （或新建并塞开场白）。idle 态只清 active 显示，不动缓存。 */
    watch(
      () => [props.mode, props.targetField] as const,
      ([mode, target]) => {
        const newKey = computeDialogKey(
          mode as AgentHarnessMode,
          target as string,
        );
        if (newKey === activeDialogKey) return;

        if (activeDialogKey) snapshotActiveToCache(activeDialogKey);
        activeDialogKey = newKey;

        if (!newKey) {
          clearActive();
          return;
        }

        if (loadFromCache(newKey)) {
          if (pendingTraceId.value) startPolling();
        } else {
          clearActive();
          const currentValue = readSnapshotFieldValue(
            props.snapshot,
            target as string,
          );
          const opening = buildOpeningPrompt(
            mode as AgentHarnessMode,
            target as string,
            props.targetFieldLabel,
            currentValue,
          );
          messages.value.push({
            id: 'opening',
            role: 'assistant',
            content: opening,
          });
        }
        scrollToBottom();
      },
      { immediate: true },
    );

    /** 后挂载草稿恢复：编辑页 fetchConfig 完成后由父组件调用。
     *  会停掉轮询、重置去重表、重写 fieldDialogs，并对当前 mode/target 重做一次 swap。 */
    const applyDialogsSnapshot = (
      snap: { fieldDialogs?: Record<string, any> } | null,
    ) => {
      stopPolling();
      appliedPatchSignatures.clear();

      const restored: Record<string, FieldDialog> = {};
      if (snap && snap.fieldDialogs && typeof snap.fieldDialogs === 'object') {
        for (const [k, raw] of Object.entries(snap.fieldDialogs)) {
          if (!raw || typeof raw !== 'object') continue;
          const d = raw as Partial<FieldDialog>;
          restored[k] = {
            messages: Array.isArray(d.messages) ? d.messages.slice() : [],
            sessionId: typeof d.sessionId === 'string' ? d.sessionId : '',
            pendingTraceId: '',
            inputValue: typeof d.inputValue === 'string' ? d.inputValue : '',
            imageUrls: Array.isArray(d.imageUrls) ? d.imageUrls.slice() : [],
            sending: false,
          };
        }
      }
      fieldDialogs.value = restored;
      clearActive();
      activeDialogKey = '';

      // 对当前 mode/target 重新 swap：命中缓存就还原，否则塞开场白。
      const currentKey = computeDialogKey(props.mode, props.targetField);
      if (!currentKey) return;
      activeDialogKey = currentKey;
      if (!loadFromCache(currentKey)) {
        const currentValue = readSnapshotFieldValue(
          props.snapshot,
          props.targetField,
        );
        const opening = buildOpeningPrompt(
          props.mode,
          props.targetField,
          props.targetFieldLabel,
          currentValue,
        );
        messages.value.push({
          id: 'opening',
          role: 'assistant',
          content: opening,
        });
      }
      scrollToBottom();
    };

    /** 采样当前对话快照（含 active dialog）；供父组件持久化为草稿。 */
    const getDraftSnapshot = (): {
      fieldDialogs: Record<string, FieldDialog>;
    } => {
      const snap: Record<string, FieldDialog> = {};
      for (const [k, v] of Object.entries(fieldDialogs.value)) {
        snap[k] = {
          messages: v.messages.slice(),
          sessionId: v.sessionId,
          pendingTraceId: v.pendingTraceId,
          inputValue: v.inputValue,
          imageUrls: v.imageUrls.slice(),
          sending: v.sending,
        };
      }
      if (activeDialogKey) {
        snap[activeDialogKey] = {
          messages: messages.value.slice(),
          sessionId: sessionId.value,
          pendingTraceId: pendingTraceId.value,
          inputValue: inputValue.value,
          imageUrls: imageUrls.value.slice(),
          sending: sending.value,
        };
      }
      return { fieldDialogs: snap };
    };

    ctx.expose({
      hasUserMessages,
      clearAllCachedDialogs,
      getDraftSnapshot,
      applyDialogsSnapshot,
    });

    onBeforeUnmount(() => {
      stopPolling();
    });

    const placeholder = computed(() => {
      if (props.mode === 'field_refine')
        return `描述你想怎么改 ${props.targetField || '该字段'}`;
      if (props.mode === 'regenerate')
        return '描述要调整的方向（例：增加表 t_event；补充上下游链路）';
      return '描述你想要的 agent...';
    });

    const renderIdle = () => (
      <div style={styles.idleWrap}>
        <div style={styles.idleIntro}>
          在手动模式下，AI 只协助你填写单个字段。
          <br />
          选一个要改的字段，或直接点字段旁的 🤖 按钮：
        </div>
        <div>
          <div style={styles.idleActionsLabel}>帮我填写</div>
          <div style={styles.idleActions}>
            {(props.quickActions || []).map((qa) => (
              <button
                key={qa.field}
                class='agent-harness-idle-btn'
                style={styles.idleActionBtn}
                onClick={() => props.onRequestField(qa.field)}
              >
                <span style={styles.idleActionIcon}>
                  <RobotOutlined />
                </span>
                <span>{qa.label}</span>
              </button>
            ))}
          </div>
        </div>
      </div>
    );

    const renderChat = () => (
      <>
        <div style={styles.messages} ref={messagesEl}>
          {messages.value.length === 0 ? (
            <div style={styles.empty}>
              告诉 AI 你想要的 agent，我会通过对话引导你逐步填好整张表。
            </div>
          ) : null}
          {messages.value.map((m) => {
            if (m.role === 'user') {
              return (
                <div key={m.id} style={styles.msgUser}>
                  {m.imageUrls && m.imageUrls.length > 0 ? (
                    <div
                      style={{
                        display: 'flex',
                        flexWrap: 'wrap' as const,
                        gap: '6px',
                        marginBottom: m.content ? '8px' : '0',
                      }}
                    >
                      <Image.PreviewGroup>
                        {m.imageUrls.map((url, i) => (
                          <Image
                            key={i}
                            src={url}
                            alt={`图片${i + 1}`}
                            width={200}
                            style={{
                              maxHeight: '200px',
                              borderRadius: '6px',
                              objectFit: 'cover' as const,
                              cursor: 'pointer',
                            }}
                          />
                        ))}
                      </Image.PreviewGroup>
                    </div>
                  ) : null}
                  {m.content}
                </div>
              );
            }
            const { display: stripped } = parseAndStripAgentPatches(m.content);
            const display = stripped || (m.isStreaming ? '_思考中…_' : '');
            return (
              <div
                key={m.id}
                style={styles.msgAssistant}
                innerHTML={renderMarkdown(display)}
              />
            );
          })}
        </div>

        <div style={styles.inputArea}>
          <ChatInput
            value={inputValue.value}
            imageUrls={imageUrls.value}
            disabled={sending.value}
            placeholder={placeholder.value}
            rows={1}
            onSend={() => sendChat()}
            onValueChange={(val: string) => {
              inputValue.value = val;
            }}
            onImageUrlsChange={(urls: string[]) => {
              imageUrls.value = urls;
            }}
          />
        </div>
      </>
    );

    return () => (
      <div style={styles.panel}>
        <div style={styles.header}>
          {props.backable && props.mode === 'field_refine' ? (
            <Tooltip title='切换字段'>
              <button
                style={styles.headerIconBtn}
                class='agent-harness-icon-btn'
                onClick={() => props.onBackToIdle()}
              >
                <ArrowLeftOutlined />
              </button>
            </Tooltip>
          ) : (
            <RobotOutlined />
          )}
          <span>AI 助填</span>
          <div style={styles.headerActions}>
            {props.mode !== 'idle' ? (
              <Tooltip title='分享对话'>
                <button
                  style={{
                    ...styles.headerIconBtn,
                    ...(canShareActive.value
                      ? {}
                      : { opacity: 0.4, cursor: 'not-allowed' }),
                  }}
                  class='agent-harness-icon-btn'
                  disabled={!canShareActive.value}
                  onClick={handleShareChat}
                >
                  <ShareAltOutlined />
                </button>
              </Tooltip>
            ) : null}
            {props.mode !== 'idle' ? (
              <Tooltip title='清空对话重来'>
                <button
                  style={styles.headerIconBtn}
                  class='agent-harness-icon-btn'
                  onClick={() => {
                    // 仅清当前 active 字段对话（其他字段缓存保留）；同步丢弃其
                    // pending trace，避免旧 trace 回填进新对话。
                    clearActive();
                    const currentValue = readSnapshotFieldValue(
                      props.snapshot,
                      props.targetField,
                    );
                    const opening = buildOpeningPrompt(
                      props.mode,
                      props.targetField,
                      props.targetFieldLabel,
                      currentValue,
                    );
                    if (opening) {
                      messages.value.push({
                        id: 'opening',
                        role: 'assistant',
                        content: opening,
                      });
                      scrollToBottom();
                    }
                  }}
                >
                  <ReloadOutlined />
                </button>
              </Tooltip>
            ) : null}
          </div>
        </div>

        {props.mode !== 'idle' ? (
          <div style={styles.modeBar}>
            <Tag color='blue' style={styles.modeBadge}>
              {modeLabel(props.mode, props.targetField, props.targetFieldLabel)}
            </Tag>
            {sending.value ? <Spin size='small' /> : null}
          </div>
        ) : null}

        {props.mode === 'idle' ? renderIdle() : renderChat()}
      </div>
    );
  },
});
