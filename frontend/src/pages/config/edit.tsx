import {
  ArrowLeftOutlined,
  BookOutlined,
  CloudServerOutlined,
  DatabaseOutlined,
  DeleteOutlined,
  EllipsisOutlined,
  FormOutlined,
  HistoryOutlined,
  LockOutlined,
  MessageOutlined,
  PlusOutlined,
  ReloadOutlined,
  RobotOutlined,
  SearchOutlined,
  SettingOutlined,
  ThunderboltOutlined,
  ToolOutlined,
  WarningOutlined,
} from '@ant-design/icons-vue';
import {
  Button,
  Input,
  Modal,
  Segmented,
  Select,
  Spin,
  Tag,
  Tooltip,
  message,
} from 'ant-design-vue';
import {
  computed,
  defineComponent,
  onBeforeUnmount,
  onMounted,
  reactive,
  ref,
  watch,
} from 'vue';
import { useRoute, useRouter } from 'vue-router';

import AgentConfigResource from '@/resources/agent-config';
import AgentHarnessResource from '@/resources/agent-harness';
import BizResource from '@/resources/biz';
import { BUSINESS_LINE_OPTIONS, TAG_MAX_COUNT } from '@/constants/business-lines';
import { fetchCurrentUser } from '@/utils/user-cache';

import AgentHarnessPanel, {
  type AgentHarnessMode,
  type AgentPatch,
} from './components/AgentHarnessPanel';
import ConfigPreview from './components/ConfigPreview';
import ColumnSelectModal from './components/ColumnSelectModal';
import McpAddModal from './components/McpAddModal';
import McpEditModal from './components/McpEditModal';
import type { ExternalSkillRef, McpServerListItem } from './components/mcp-types';
import RpModal from './components/RpModal';
import SkillAddModal from './components/SkillAddModal';
import SkillDetailModal from './components/SkillDetailModal';
import SkillRefreshFailureModal from './components/SkillRefreshFailureModal';
import { ensureFieldFlashStyleInjected, editStyles as s } from './edit-styles';
import { useExternalSkills } from './use-external-skills';
import { useWechatBotBinding } from './use-wechat-bot-binding';

/** 手动模式下允许请求 AI 协助填写的字段（飞书 SOP 链接由 SOP Harness 单独承担，不进 AI 辅助路径）。 */
const FIELD_REFINE_LABELS: Record<string, string> = {
  description: '描述',
  analysis_guidelines: '分析指引',
  domain_knowledge: '领域知识',
};
const QUICK_FIELD_ACTIONS = Object.entries(FIELD_REFINE_LABELS).map(
  ([field, label]) => ({
    field,
    label,
  }),
);

/* ──────────────────── Types ──────────────────── */

interface ColumnDef {
  name: string;
  type: string;
  description: string;
}

interface TableDef {
  name: string;
  description: string;
  columns: ColumnDef[];
  database?: string;
  retention_policy?: string;
}

interface DataSourceDef {
  name: string;
  type: string;
  description: string;
  tables?: TableDef[];
}

interface DisabledMcpInfo {
  mcp_name: string;
  disabled_reason?: string;
  verified_at?: string | null;
}


interface AgentConfigForm {
  id?: string;
  agent_name: string;
  agent_type: string;
  description: string;
  feishu_root_link?: string;
  metrics_sources: DataSourceDef[];
  mcp_servers: any[];
  external_skills: ExternalSkillRef[];
  disabled_mcps?: DisabledMcpInfo[];
  prompt?: string;
  analysis_guidelines?: string;
  domain_knowledge?: string;
  business_line?: string;
  tags?: string[];
  created_at?: string;
  updated_at?: string;
  created_by?: string;
  updated_by?: string;
}

/** 系统内置 MCP 项 */
interface BuiltinMCPItem {
  name: string;
  description: string;
  url_base_path: string;
  enabled: boolean;
}

/* ──────────────────── Constants ──────────────────── */

const DS_TYPES = [
  { value: 'mysql', label: 'MySQL' },
  { value: 'clickhouse', label: 'ClickHouse' },
  { value: 'prometheus', label: 'Prometheus' },
  { value: 'influxdb', label: 'InfluxDB' },
  { value: 'lindorm', label: 'Lindorm' },
  { value: 'hive', label: 'Hive' },
  { value: 'redis', label: 'Redis' },
  { value: 'mongodb', label: 'MongoDB' },
  { value: 'hbase', label: 'HBase' },
];

// Types that support table discovery via executeDatasourceQuery.
// Prometheus has no table discovery — metrics are entered manually.
// MongoDB uses alert's ``{"op":"listCollections"}`` op (collections-as-tables).
// HBase uses alert's ``{"op":"list", "namespace":"<ns>"}`` — namespace
// must be picked first via the database picker (see DATABASE_DISCOVERABLE_TYPES).
const TABLE_DISCOVERABLE_TYPES = new Set([
  'mysql',
  'clickhouse',
  'influxdb',
  'hive',
  'lindorm',
  'mongodb',
  'hbase',
]);
// ClickHouse calls it "database"; HBase calls it "namespace" — same
// concept on the wire, the UI swaps the label per ds.type below.
const DATABASE_DISCOVERABLE_TYPES = new Set(['clickhouse', 'hbase']);

// Per-engine wording for the "database" picker. ClickHouse keeps the
// original "数据库", HBase says "命名空间". Anything else falls back to
// the SQL term so existing behaviour is unchanged.
const isHBaseType = (type?: string) => type === 'hbase';
const databaseLabelForType = (type?: string) =>
  isHBaseType(type) ? '命名空间' : '数据库';
const databasePlaceholderForType = (type?: string) =>
  isHBaseType(type) ? '选择命名空间' : '选择数据库';

// Redis has no traditional schema. We reuse the ``tables[]`` shape
// (keyed by ``name`` + ``description``) without renaming any field:
// just like Prometheus where ``tables[].name`` actually carries a
// metric name, on Redis it carries a concrete key (``user:1001``,
// ``queue:tasks``). Encouraging concrete keys (rather than glob
// patterns) gives the agent something it can ``HGETALL`` /
// ``LRANGE`` directly without an extra SCAN round-trip. The
// per-engine helpers below only adjust placeholder text so the user
// gets a hint about what shape of identifier to enter; the visible
// label stays the universal "表名" for visual consistency with the
// other engines.
const isRedisType = (type?: string) => type === 'redis';
const tablePlaceholderForType = (type?: string) =>
  isRedisType(type)
    ? '输入 Redis Key，例如 user:1001 / queue:tasks'
    : '输入表名 / metric 名称';
const tableSelectPlaceholderForType = (type?: string) =>
  isRedisType(type)
    ? '输入 Redis Key，例如 user:1001 / queue:tasks'
    : '选择或输入表名 / metric';
const tableDescriptionPlaceholderForType = (type?: string) => {
  if (isRedisType(type)) return '描述该 Key 的业务用途';
  return '描述该表的用途（可选）';
};
// Types that support column/field/label discovery.
// MongoDB infers fields by $sample-ing the collection (alert side).
// HBase intentionally NOT in this set — rowKey is the only addressable
// index, and ``cf:qualifier`` pairs are optional hints the user can
// add manually for wide-row tables. Discover-columns API does not
// support hbase; the frontend's "auto discover" button is hidden.
const COLUMN_DISCOVERABLE_TYPES = new Set([
  'mysql',
  'clickhouse',
  'influxdb',
  'hive',
  'lindorm',
  'prometheus',
  'mongodb',
]);

// Engines whose configured columns lack a SQL-ish ``type`` field. The
// schema-validation step below requires only ``name`` for these,
// matching the loose nature of their on-disk representation.
// HBase columns are user-entered ``cf:qualifier`` strings; schemaless
// like MongoDB.
const TYPELESS_COLUMN_TYPES = new Set(['mongodb', 'hbase']);

// Engines whose UI hides the per-table column editor entirely.
// - Redis: a "table" entry IS a concrete key; no column metadata
//   exists.
// - HBase: rowKey is the only addressable index; cf:qualifier is an
//   optional hint that almost no SOP needs. We surface rowKey design
//   guidance through the table description placeholder instead, and
//   the agent reads it from the prompt's tables_summary block.
const HIDES_COLUMN_EDITOR_TYPES = new Set(['redis', 'hbase']);
const hidesColumnEditor = (type?: string) =>
  Boolean(type && HIDES_COLUMN_EDITOR_TYPES.has(type));

/**
 * 截断失效 MCP 的 reason 文案，兜底避免 LLM 偶尔输出过长内容。
 * 后端 prompt 已约束 ≤ 128 字，这里保持一致，超过即截断并加省略号。
 */
const DISABLED_REASON_MAX_LEN = 128;
function truncateReason(text?: string | null): string {
  if (!text) return '';
  const trimmed = String(text).trim();
  if (trimmed.length <= DISABLED_REASON_MAX_LEN) return trimmed;
  return trimmed.slice(0, DISABLED_REASON_MAX_LEN) + '…';
}

/* ──────────────────── Component ──────────────────── */

export default defineComponent({
  name: 'ConfigEditPage',
  setup() {
    const route = useRoute();
    const router = useRouter();

    /* ── Mode ── */
    const isEdit = computed(() => !!route.params.id);
    const configId = computed(() => (route.params.id as string) || '');

    /* ── State ── */
    // 编辑模式下初始即为 loading，避免首帧渲染空表单再切到 Spin 造成闪动
    const loading = ref(!!route.params.id);
    const saving = ref(false);

    const formData = ref({
      agent_name: '',
      agent_type: 'custom',
      description: '',
      feishu_root_link: '',
      analysis_guidelines: '',
      domain_knowledge: '',
      business_line: undefined as string | undefined,
      tags: [] as string[],
    });
    const renderWechatBotBindingHint = () => (
      <div>
        <div>
          请先保存 agent，再去绑定企业微信机器人（绑定企微bot需要 agent 名称已就绪）
        </div>
        <div>
          企微机器人绑定地址为：https://infra-rag-api.fintopia.tech/api/wechat-bot/qa/atticus_
          {formData.value.agent_name || '{agentName}'}
        </div>
      </div>
    );

    /* ── Agent Harness 侧面板 ── */
    /** 右侧 AI 辅助面板始终常驻：
     *  - 新建-AI 模式  → harnessMode=generate
     *  - 新建-手动模式 → harnessMode=idle/field_refine 切换
     *  - 编辑模式      → 同新建-手动模式（默认 idle，按字段触发 field_refine；
     *                    顶部"重新生成"切到 regenerate） */
    const harnessMode = ref<AgentHarnessMode>(
      route.params.id ? 'idle' : 'generate',
    );
    const harnessTargetField = ref('');
    /** AgentHarnessPanel 暴露的方法引用（用于查询/清空对话缓存、草稿落盘/恢复）。 */
    const harnessPanelRef = ref<{
      hasUserMessages: () => boolean;
      clearAllCachedDialogs: () => void;
      getDraftSnapshot: () => { fieldDialogs: Record<string, any> };
      applyDialogsSnapshot: (
        snap: { fieldDialogs?: Record<string, any> } | null,
      ) => void;
    } | null>(null);

    /** 创建页的两种子模式：
     *  - 'ai'     ：AI 托管，左侧只读预览，右侧 mode=generate
     *  - 'manual' ：用户手填，左侧可编辑表单，右侧 mode=idle/field_refine 切换
     *  默认进 AI 模式（根本目的：强化 AI 生成、弱化手动填写）。 */
    const formMode = ref<'ai' | 'manual'>('ai');

    /** 实际切换执行体（不含确认弹窗）。已生成/已填内容平滑保留在 formData 中。 */
    const applyFormModeChange = (next: 'ai' | 'manual') => {
      formMode.value = next;
      if (next === 'ai') {
        harnessMode.value = 'generate';
        harnessTargetField.value = '';
      } else {
        harnessMode.value = 'idle';
        harnessTargetField.value = '';
      }
    };

    /** 切换创建模式：仅切换模式，保留 AI 对话上下文与已填写字段。 */
    const onFormModeChange = (val: string | number) => {
      const next = val as 'ai' | 'manual';
      if (next === formMode.value) return;
      applyFormModeChange(next);
    };

    /* ── Harness panel resize (与 sop-harness 保持一致) ── */
    const PANEL_DEFAULT = 420;
    const PANEL_MIN = 300;
    const PANEL_MAX = 800;
    const harnessPanelWidth = ref(PANEL_DEFAULT);
    const isDraggingPanel = ref(false);

    const onHarnessDragStart = (e: MouseEvent) => {
      e.preventDefault();
      isDraggingPanel.value = true;
      const startX = e.clientX;
      const startW = harnessPanelWidth.value;
      const onMove = (ev: MouseEvent) => {
        const delta = startX - ev.clientX;
        harnessPanelWidth.value = Math.min(
          PANEL_MAX,
          Math.max(PANEL_MIN, startW + delta),
        );
      };
      const onUp = () => {
        isDraggingPanel.value = false;
        document.removeEventListener('mousemove', onMove);
        document.removeEventListener('mouseup', onUp);
      };
      document.addEventListener('mousemove', onMove);
      document.addEventListener('mouseup', onUp);
    };

    /** AI 已写入过的字段集合，用于在保存前展示「AI 已填充」badge。 */
    const aiTouchedFields = ref<Set<string>>(new Set());
    /** 当前正在闪烁高亮的字段（CSS 动画 1.2s 后移除）。 */
    const flashingFields = ref<Set<string>>(new Set());

    const flashField = (key: string) => {
      flashingFields.value.add(key);
      // refresh ref
      flashingFields.value = new Set(flashingFields.value);
      setTimeout(() => {
        flashingFields.value.delete(key);
        flashingFields.value = new Set(flashingFields.value);
      }, 1200);
    };

    const fieldFlashClass = (key: string): string =>
      flashingFields.value.has(key) ? 'field-flash-update' : '';

    const markAiTouched = (key: string) => {
      aiTouchedFields.value.add(key);
      aiTouchedFields.value = new Set(aiTouchedFields.value);
    };
    const agentTypes = ref<string[]>(['system', 'custom']);
    /** 当前用户是否在「可创建/编辑 system 类型」名单内 */
    const canEditSystemAgent = ref(false);
    /** 当前用户邮箱（用于 operators 权限校验） */
    const currentUserMail = ref('');
    /** 该 config 的可操作成员列表（仅用于进入编辑页时的权限校验） */
    const configOperators = ref<string[]>([]);

    const metricsSources = ref<DataSourceDef[]>([]);
    const mcpServers = ref<any[]>([]);
    const builtinMcps = ref<BuiltinMCPItem[]>([]);
    const disabledMcps = ref<DisabledMcpInfo[]>([]);
    const externalSkills = ref<ExternalSkillRef[]>([]);

    /** 当前 mcp_servers name 集合（用于计算每条 external_skill 的关联度徽章）。 */
    const currentMcpNameSet = computed(() => {
      const s = new Set<string>();
      for (const it of mcpServers.value) {
        if (
          it &&
          typeof it === 'object' &&
          typeof it.name === 'string' &&
          it.name.trim()
        ) {
          s.add(it.name.trim());
        }
      }
      return s;
    });

    /** mcp_tools 条目 → mcp name 前缀（含 `.` 时取 `.` 前；同后端 §9.5）。 */
    const mcpToolToMcpName = (tool: string): string => {
      if (!tool) return '';
      const t = tool.trim();
      if (!t) return '';
      return t.includes('.') ? t.split('.')[0] : t;
    };

    /** 计算单条 external skill 在当前 mcp_servers 下的依赖满足度 `{matched, total, missing}`。
     *  matched/total 按 mcp name 维度统计去重；缺失项给出 mcp name 列表用于 tooltip。 */
    const skillMatchInfo = (
      mcpTools: string[] | undefined,
    ): { matched: number; total: number; missing: string[] } => {
      const tools = Array.isArray(mcpTools) ? mcpTools : [];
      const required = new Set<string>();
      for (const t of tools) {
        const n = mcpToolToMcpName(t);
        if (n) required.add(n);
      }
      if (required.size === 0) return { matched: 0, total: 0, missing: [] };
      const have = currentMcpNameSet.value;
      const missing: string[] = [];
      let matched = 0;
      for (const n of required) {
        if (have.has(n)) matched += 1;
        else missing.push(n);
      }
      return { matched, total: required.size, missing };
    };

    const disabledMcpMap = computed(() => {
      const m = new Map<string, DisabledMcpInfo>();
      for (const info of disabledMcps.value) {
        if (info && info.mcp_name) m.set(info.mcp_name, info);
      }
      return m;
    });

    /* ── Selection & tree state ── */
    const activeDsIdx = ref(0);
    const activeTableIdx = ref(0);
    const expandedDs = ref<Set<number>>(new Set([0]));

    const activeDs = computed(
      () => metricsSources.value[activeDsIdx.value] || null,
    );
    const activeTable = computed(
      () => activeDs.value?.tables?.[activeTableIdx.value] || null,
    );

    /* ══════════ 草稿 ══════════
     *  范围：新建（key=:new）与每个 agent 编辑（key=:edit:<configId>），互相隔离。
     *  自动保存：表单状态变化 debounce 500ms + harness 对话每 2s 周期采样 + beforeunload。
     *  恢复时机：
     *    - 新建：setup() 同步执行，早于 AgentHarnessPanel 首次 render
     *    - 编辑：onMounted 中 fetchConfig 之后，通过 harnessPanelRef.applyDialogsSnapshot 注入
     *  清空时机：仅在 persistPayload 成功后调用 clearDraft()。 */
    const DRAFT_KEY_BASE = 'atticus:agent-config-draft';
    const DRAFT_VERSION = 1;
    const DRAFT_SAVE_DEBOUNCE_MS = 500;
    const DRAFT_HARNESS_TICK_MS = 2000;

    interface AgentConfigDraft {
      version: number;
      savedAt: number;
      formData: {
        agent_name: string;
        agent_type: string;
        description: string;
        feishu_root_link: string;
        analysis_guidelines: string;
        domain_knowledge: string;
      };
      formMode: 'ai' | 'manual';
      harnessMode: AgentHarnessMode;
      harnessTargetField: string;
      metricsSources: DataSourceDef[];
      mcpServers: any[];
      externalSkills: ExternalSkillRef[];
      disabledMcps: DisabledMcpInfo[];
      aiTouchedFields: string[];
      expandedDs: number[];
      harnessDialogs: { fieldDialogs: Record<string, any> } | null;
    }

    /** 本组件实例进入页面时的"模式"与"draft key"，在 setup 同步阶段定格。
     *  ⚠️ 关键：vue-router 在旧组件 unmount **之前**就会更新 `useRoute()`，
     *  若用 computed(基于 route) 会导致 onBeforeUnmount 时 draftKey/isEdit 指向新路由，
     *  从而把编辑数据写到新建（或别的 agent）的 key 上。 */
    const initialIsEdit = isEdit.value;
    let currentDraftKey = initialIsEdit
      ? `${DRAFT_KEY_BASE}:edit:${configId.value}`
      : `${DRAFT_KEY_BASE}:new`;

    /** 透传给 AgentHarnessPanel 的初始对话快照（仅新建模式同步用到；
     *  编辑模式通过 applyDialogsSnapshot 在 onMounted 注入，不走此 prop）。 */
    const initialDraftSnapshotForPanel = ref<{
      fieldDialogs: Record<string, any>;
    } | null>(null);
    /** 编辑模式下暂存的草稿对象。编辑模式不再自动 apply，由用户点「恢复草稿」按钮触发。 */
    let pendingDraftForEdit: AgentConfigDraft | null = null;
    /** 编辑模式下，恢复草稿按钮是否可点击（true=有可恢复草稿）。 */
    const draftAvailableForEdit = ref(false);
    /** 新建模式下，「清空草稿」按钮是否可点击（true=进入时存在过草稿或当前已 dirty）。 */
    const draftAvailableForNew = ref(false);
    /** 是否本次会话已从 localStorage 恢复过草稿（新建模式同步恢复时置位，用于给用户提示）。 */
    let draftRestoredOnEnter = false;
    /** 自动保存是否已被「授权开启」：
     *  - 新建：onMounted 进入即放开
     *  - 编辑：onMounted 通过权限校验后才放开，避免被踢出时把 server 数据当草稿落盘 */
    let draftSaveArmed = false;
    /** 自 draftSaveArmed=true 之后是否真的发生过状态变化。
     *  防止「只看了一眼」就被把 server 数据当草稿写入。 */
    let draftDirty = false;

    const readDraft = (key: string): AgentConfigDraft | null => {
      try {
        const raw = localStorage.getItem(key);
        if (!raw) return null;
        const parsed = JSON.parse(raw);
        if (!parsed || parsed.version !== DRAFT_VERSION) return null;
        return parsed as AgentConfigDraft;
      } catch {
        return null;
      }
    };

    const clearDraft = () => {
      try {
        localStorage.removeItem(currentDraftKey);
      } catch {
        /* ignore */
      }
    };

    /** 判断草稿是否「值得保存」——避免空表单也写进去导致下次进入弹"恢复"提示。 */
    const draftHasMeaningfulContent = (
      fd: typeof formData.value,
      harnessSnap: { fieldDialogs: Record<string, any> } | null,
    ): boolean => {
      if (fd.agent_name.trim()) return true;
      if (fd.description.trim()) return true;
      if (fd.feishu_root_link?.trim()) return true;
      if (fd.analysis_guidelines?.trim()) return true;
      if (fd.domain_knowledge?.trim()) return true;
      if (metricsSources.value.length > 0) return true;
      if (mcpServers.value.length > 0) return true;
      if (externalSkills.value.length > 0) return true;
      if (harnessSnap?.fieldDialogs) {
        for (const d of Object.values(harnessSnap.fieldDialogs)) {
          const msgs = (d as any)?.messages;
          if (Array.isArray(msgs) && msgs.some((m: any) => m?.role === 'user'))
            return true;
        }
      }
      return false;
    };

    /** 把草稿对象应用到本页所有表单 ref 上（不含 panel 对话；panel 对话另行处理）。 */
    const applyDraftToRefs = (draft: AgentConfigDraft) => {
      if (draft.formData && typeof draft.formData === 'object') {
        formData.value = {
          agent_name:
            draft.formData.agent_name ?? formData.value.agent_name ?? '',
          agent_type:
            draft.formData.agent_type ?? formData.value.agent_type ?? 'custom',
          description:
            draft.formData.description ?? formData.value.description ?? '',
          feishu_root_link:
            draft.formData.feishu_root_link ??
            formData.value.feishu_root_link ??
            '',
          analysis_guidelines:
            draft.formData.analysis_guidelines ??
            formData.value.analysis_guidelines ??
            '',
          domain_knowledge:
            draft.formData.domain_knowledge ??
            formData.value.domain_knowledge ??
            '',
          business_line:
            (draft.formData as any).business_line ??
            formData.value.business_line ??
            undefined,
          tags:
            (draft.formData as any).tags ??
            formData.value.tags ??
            [],
        };
      }
      formMode.value = draft.formMode === 'manual' ? 'manual' : 'ai';
      if (
        draft.harnessMode === 'idle' ||
        draft.harnessMode === 'generate' ||
        draft.harnessMode === 'regenerate' ||
        draft.harnessMode === 'field_refine'
      ) {
        harnessMode.value = draft.harnessMode;
        harnessTargetField.value = draft.harnessTargetField || '';
      } else if (!isEdit.value) {
        harnessMode.value = formMode.value === 'ai' ? 'generate' : 'idle';
      }
      if (Array.isArray(draft.metricsSources))
        metricsSources.value = draft.metricsSources;
      if (Array.isArray(draft.mcpServers)) mcpServers.value = draft.mcpServers;
      if (Array.isArray(draft.externalSkills))
        externalSkills.value = draft.externalSkills;
      if (Array.isArray(draft.disabledMcps))
        disabledMcps.value = draft.disabledMcps;
      if (Array.isArray(draft.aiTouchedFields)) {
        aiTouchedFields.value = new Set(draft.aiTouchedFields);
      }
      if (Array.isArray(draft.expandedDs)) {
        expandedDs.value = new Set(draft.expandedDs);
      }
    };

    const persistDraftNow = () => {
      if (!draftSaveArmed) return;
      if (!draftDirty) return;
      try {
        const harnessSnap = harnessPanelRef.value?.getDraftSnapshot?.() ?? null;
        if (!draftHasMeaningfulContent(formData.value, harnessSnap)) {
          clearDraft();
          if (!initialIsEdit) draftAvailableForNew.value = false;
          return;
        }
        const draft: AgentConfigDraft = {
          version: DRAFT_VERSION,
          savedAt: Date.now(),
          formData: { ...formData.value },
          formMode: formMode.value,
          harnessMode: harnessMode.value,
          harnessTargetField: harnessTargetField.value,
          metricsSources: metricsSources.value,
          mcpServers: mcpServers.value,
          externalSkills: externalSkills.value,
          disabledMcps: disabledMcps.value,
          aiTouchedFields: Array.from(aiTouchedFields.value),
          expandedDs: Array.from(expandedDs.value),
          harnessDialogs: harnessSnap,
        };
        localStorage.setItem(currentDraftKey, JSON.stringify(draft));
        if (!initialIsEdit) draftAvailableForNew.value = true;
      } catch (e) {
        console.warn('save agent draft failed:', e);
      }
    };

    let draftSaveTimer: ReturnType<typeof setTimeout> | null = null;
    const scheduleDraftSave = () => {
      if (draftSaveTimer) clearTimeout(draftSaveTimer);
      draftSaveTimer = setTimeout(() => {
        draftSaveTimer = null;
        persistDraftNow();
      }, DRAFT_SAVE_DEBOUNCE_MS);
    };

    // 新建模式同步恢复（必须在 AgentHarnessPanel 首次 render 之前）。
    // 编辑模式延后到 onMounted 中 fetchConfig 之后再 apply，避免被服务端数据覆盖。
    if (!isEdit.value) {
      const draft = readDraft(`${DRAFT_KEY_BASE}:new`);
      if (draft) {
        try {
          applyDraftToRefs(draft);
          initialDraftSnapshotForPanel.value = draft.harnessDialogs || null;
          draftRestoredOnEnter = true;
          draftAvailableForNew.value = true;
        } catch (e) {
          console.warn('restore agent draft failed:', e);
          clearDraft();
        }
      }
    } else {
      // 编辑模式：先把草稿读出来暂存；不自动 apply，由用户点击「恢复草稿」按钮触发
      pendingDraftForEdit = readDraft(
        `${DRAFT_KEY_BASE}:edit:${configId.value}`,
      );
      draftAvailableForEdit.value = !!pendingDraftForEdit;
    }

    /** 新建模式：手动清空草稿（按钮点击触发）。
     *  会清空 localStorage 草稿、重置当前表单与对话回到「新建初始态」。 */
    const clearDraftManually = () => {
      if (isEdit.value) return;
      Modal.confirm({
        title: '清空草稿',
        content:
          '将清空本地草稿、当前表单内容与 AI 对话，操作不可恢复。是否继续？',
        okText: '清空',
        okButtonProps: { danger: true },
        cancelText: '取消',
        onOk: () => {
          try {
            clearDraft();
            formData.value = {
              agent_name: '',
              agent_type: 'custom',
              description: '',
              feishu_root_link: '',
              analysis_guidelines: '',
              domain_knowledge: '',
              tags: [],
            };
            metricsSources.value = [];
            mcpServers.value = [];
            externalSkills.value = [];
            disabledMcps.value = [];
            aiTouchedFields.value = new Set();
            expandedDs.value = new Set([0]);
            formMode.value = 'ai';
            harnessMode.value = 'generate';
            harnessTargetField.value = '';
            harnessPanelRef.value?.applyDialogsSnapshot?.(null);
            draftDirty = false;
            draftAvailableForNew.value = false;
            message.success('草稿已清空');
          } catch (e) {
            console.warn('clear draft failed:', e);
            message.error('清空失败');
          }
        },
      });
    };

    /** 编辑模式：手动恢复草稿（按钮点击触发）。会用本地草稿覆盖当前表单与对话。 */
    const restoreDraftManually = () => {
      if (!isEdit.value || !pendingDraftForEdit) return;
      const draft = pendingDraftForEdit;
      Modal.confirm({
        title: '恢复草稿',
        content:
          '将用本地保存的草稿覆盖当前表单与对话内容，未保存的修改会丢失。是否继续？',
        okText: '恢复',
        cancelText: '取消',
        onOk: () => {
          try {
            applyDraftToRefs(draft);
            harnessPanelRef.value?.applyDialogsSnapshot?.(
              draft.harnessDialogs || null,
            );
            draftDirty = true;
            draftAvailableForEdit.value = false;
            message.success('已恢复草稿');
          } catch (e) {
            console.warn('manual restore draft failed:', e);
            message.error('恢复草稿失败');
          }
        },
      });
    };

    /* ── Inline add panels ── */
    const addDs = reactive({
      active: false,
      selectedType: '',
      loadingSources: false,
      availableSources: [] as { name: string; type: string }[],
      selectedSourceName: '',
      description: '',
    });
    const addTable = reactive({
      active: false,
      loadingTables: false,
      availableTables: [] as string[],
      tableName: '',
      description: '',
      columns: [] as { name: string; type: string; description: string }[],
      discoveringCols: false,
      database: '',
      loadingDbs: false,
      availableDbs: [] as string[],
      retentionPolicy: '',
      loadingRps: false,
      availableRps: [] as {
        name: string;
        duration: string;
        is_default: boolean;
      }[],
    });

    /* ── InfluxDB retention policy modal ── */
    const rpModal = reactive({
      visible: false,
      loading: false,
      policies: [] as { name: string; duration: string; is_default: boolean }[],
      selectedRp: '',
    });

    /* ── Column selection modal (for auto-discover) ── */
    const colSelectModal = reactive({
      visible: false,
      loading: false,
      columns: [] as { name: string; type: string; selected: boolean }[],
      target: '' as '' | 'table' | 'addTable',
    });

    /* ══════════ External Skills（composable） ══════════ */

    const {
      skillAddModal,
      skillDetailModal,
      skillRefreshFailureModal,
      refreshingSkillIds,
      onSkillKeywordInput,
      openSkillAddModal,
      isSkillAlreadyAdded,
      toggleSkillSelection,
      confirmAddSkillsFromRemote,
      openSkillDetailModal,
      refreshExternalSkill,
      removeExternalSkill,
      confirmRemoveFromFailureModal,
    } = useExternalSkills({
      externalSkills,
      mcpServers,
      isEdit,
      configId,
      flashField,
    });

    /* ══════════ 企业微信机器人绑定（composable） ══════════ */

    const {
      bindings: wechatBindings,
      loadingBindings: loadingWechatBindings,
      listUnavailable: wechatListUnavailable,
      submittingBinding: submittingWechatBinding,
      bindModal: wechatBindModal,
      fetchBindings: fetchWechatBindings,
      openBindModal: openWechatBindModal,
      closeBindModal: closeWechatBindModal,
      submitBind: submitWechatBind,
      removeBinding: removeWechatBinding,
    } = useWechatBotBinding();

    /* ── MCP 服务编辑弹窗（编辑已有项用 JSON） ── */
    const mcpModal = reactive({
      visible: false,
      jsonText: '',
      jsonError: '',
      editingIndex: -1, // -1 表示新增，>= 0 表示编辑指定索引的项
    });

    /* ── MCP 服务添加弹窗（后端已过滤有权限的全量列表，前端仅本地搜索，支持多选） ── */
    const mcpAddModal = reactive({
      visible: false,
      loading: false,
      list: [] as McpServerListItem[],
      keyword: '',
      /** 已选中的 mcpServerId 集合，用于多选 */
      selectedIds: [] as string[],
    });

    /** 单个 MCP 项 -> JSON 串 */
    const mcpItemToJson = (item: any): string => {
      if (!item) {
        return JSON.stringify({ mcpServers: {} }, null, 2);
      }
      const name = item?.name || '';
      const { name: _n, ...rest } = item;
      const obj: Record<string, any> = {};
      if (name) {
        obj[name] = rest;
      }
      return JSON.stringify({ mcpServers: obj }, null, 2);
    };

    /** JSON 串 -> MCP 项数组（支持单个或多个服务） */
    const mcpJsonToItems = (
      jsonText: string,
      isEditMode: boolean,
    ): { items: any[]; error?: string } => {
      if (!jsonText.trim()) {
        return { items: [], error: 'JSON 不能为空' };
      }
      try {
        const parsed = JSON.parse(jsonText);
        const mcpServers = parsed?.mcpServers ?? parsed?.mcp_servers;
        if (mcpServers == null || typeof mcpServers !== 'object') {
          return { items: [], error: 'JSON 需包含 mcpServers 对象' };
        }
        const entries = Object.entries(mcpServers);
        if (entries.length === 0) {
          return { items: [], error: 'mcpServers 对象不能为空' };
        }

        // 编辑模式下只允许单个服务
        if (isEditMode && entries.length > 1) {
          return { items: [], error: '编辑模式下一次只能编辑一个 MCP 服务' };
        }

        const items: any[] = [];
        const errors: string[] = [];

        for (const [name, cfg] of entries) {
          if (!name || typeof name !== 'string' || name.trim() === '') {
            errors.push(`服务名称不能为空`);
            continue;
          }

          if (!cfg || typeof cfg !== 'object' || Array.isArray(cfg)) {
            errors.push(`服务 "${name}" 的配置格式错误：必须是对象`);
            continue;
          }

          const cfgObj = cfg as Record<string, any>;

          // 校验必需字段
          if (!cfgObj.type || typeof cfgObj.type !== 'string') {
            errors.push(`服务 "${name}" 缺少必需字段 "type"`);
            continue;
          }

          if (!cfgObj.url || typeof cfgObj.url !== 'string') {
            errors.push(`服务 "${name}" 缺少必需字段 "url"`);
            continue;
          }

          // 校验URL格式（简单检查是否为有效URL）
          try {
            new URL(cfgObj.url);
          } catch {
            errors.push(`服务 "${name}" 的 "url" 格式无效`);
            continue;
          }

          items.push({ name: name.trim(), ...cfgObj });
        }

        if (errors.length > 0) {
          return { items: [], error: errors.join('；') };
        }

        return { items };
      } catch (e: any) {
        return { items: [], error: e?.message || 'JSON 格式错误' };
      }
    };

    /** 从 URL 提取 host+path 用于和内置 MCP 冲突匹配 */
    const extractUrlBase = (url: string): string => {
      if (!url) return '';
      try {
        const u = new URL(url);
        return `${u.hostname}${u.pathname}`.replace(/\/+$/, '');
      } catch {
        return '';
      }
    };

    /** 检查一个 URL 是否与某个内置 MCP 冲突，返回冲突的内置 MCP 名称或 null */
    const findBuiltinConflict = (url: string): string | null => {
      const base = extractUrlBase(url);
      if (!base) return null;
      const match = builtinMcps.value.find((b) => b.url_base_path === base);
      return match ? match.name : null;
    };

    /** 拉取远端 MCP 列表（后端一次返回当前用户有权限的全量列表，无分页） */
    const fetchMcpServerPage = async () => {
      mcpAddModal.loading = true;
      try {
        const res: any = await BizResource.getMcpServerPage();
        const body = res?.body ?? res?.data?.body;
        const list = Array.isArray(body?.list) ? body.list : [];
        mcpAddModal.list = list;
      } catch (e) {
        message.error('获取 MCP 列表失败');
        mcpAddModal.list = [];
      } finally {
        mcpAddModal.loading = false;
      }
    };

    /** 按关键词本地过滤（名称、描述） */
    const filterMcpListByKeyword = (list: McpServerListItem[], kw: string) => {
      const k = (kw || '').trim().toLowerCase();
      if (!k) return list;
      return list.filter((x: McpServerListItem) => {
        const info = x.serverInfo || {};
        const name = (info.title || info.name || '').toLowerCase();
        const desc = (info.description || '').toLowerCase();
        return name.includes(k) || desc.includes(k);
      });
    };

    const openMcpModal = (index?: number) => {
      if (index !== undefined && index >= 0) {
        // 编辑指定索引的项：打开 JSON 弹窗
        mcpModal.editingIndex = index;
        mcpModal.jsonText = mcpItemToJson(mcpServers.value[index]);
        mcpModal.jsonError = '';
        mcpModal.visible = true;
      } else {
        // 新增：打开远端列表选择弹窗（一次拉取全量，搜索仅前端过滤，多选）
        mcpAddModal.visible = true;
        mcpAddModal.selectedIds = [];
        mcpAddModal.keyword = '';
        fetchMcpServerPage();
      }
    };

    /** 打开「手动填写」JSON 弹窗（新增一条或多条，占位为示例结构，字段不固定） */
    const openMcpModalManual = () => {
      mcpModal.editingIndex = -1;
      mcpModal.jsonText = JSON.stringify(
        {
          mcpServers: {
            'risk-monitor-api': {
              type: 'streamableHttp',
              url: 'https://mcp.fintopia.tech/risk-monitor-api?token=xxx',
            },
            'risk-api': {
              url: 'https://mcp.fintopia.tech/loan-risk-api?token=xxx',
              type: 'streamableHttp',
            },
          },
        },
        null,
        2,
      );
      mcpModal.jsonError = '';
      mcpModal.visible = true;
    };

    const getMcpItemId = (x: McpServerListItem) =>
      (x.serverInfo?.mcpServerId || x.serverInfo?.name || '') as string;

    /** 从远端项的 serverConfig 解析出要添加的 MCP 名称（即 mcpServers 的 key） */
    const getMcpNameFromListItem = (x: McpServerListItem): string | null => {
      const raw = x?.authInfo?.serverConfig?.trim();
      if (!raw) return null;
      try {
        const parsed = JSON.parse(raw);
        const obj = parsed?.mcpServers ?? parsed?.mcp_servers;
        if (!obj || typeof obj !== 'object') return null;
        const keys = Object.keys(obj);
        return keys.length > 0 ? keys[0] : null;
      } catch {
        return null;
      }
    };

    /** 是否已在当前 Agent 中配置过该 MCP（按名称） */
    const isMcpAlreadyAdded = (x: McpServerListItem) => {
      const name = getMcpNameFromListItem(x);
      return name != null && mcpServers.value.some((s: any) => s.name === name);
    };

    /** 切换某一项的选中状态（多选）；已添加的项不可选 */
    const toggleMcpSelection = (x: McpServerListItem) => {
      if (isMcpAlreadyAdded(x)) return;
      const id = getMcpItemId(x);
      if (!id) return;
      const idx = mcpAddModal.selectedIds.indexOf(id);
      if (idx >= 0) {
        mcpAddModal.selectedIds = mcpAddModal.selectedIds.filter(
          (i) => i !== id,
        );
      } else {
        mcpAddModal.selectedIds = [...mcpAddModal.selectedIds, id];
      }
    };

    /** 从远端选中项批量添加：解析每个的 serverConfig 并入 mcp_servers，已存在的名称不重复添加 */
    const confirmAddMcpFromRemote = () => {
      if (mcpAddModal.selectedIds.length === 0) {
        message.warning('请至少选择一项 MCP 服务');
        return;
      }
      const existingNames = new Set(mcpServers.value.map((s: any) => s.name));
      const idSet = new Set(mcpAddModal.selectedIds);
      const itemsToAdd = mcpAddModal.list.filter((x) =>
        idSet.has(getMcpItemId(x)),
      );
      let added = 0;
      let skipped = 0;
      const blockedBuiltin: string[] = [];
      for (const item of itemsToAdd) {
        const raw = item?.authInfo?.serverConfig?.trim();
        if (!raw) continue;
        try {
          const parsed = JSON.parse(raw);
          const mcpServersObj = parsed?.mcpServers ?? parsed?.mcp_servers;
          if (!mcpServersObj || typeof mcpServersObj !== 'object') continue;
          const info = item.serverInfo || {};
          const entries = Object.entries(mcpServersObj);
          for (const [name, cfg] of entries) {
            if (cfg && typeof cfg === 'object') {
              const cfgObj = cfg as Record<string, any>;
              const conflict = findBuiltinConflict(cfgObj.url || '');
              if (conflict) {
                if (!blockedBuiltin.includes(conflict))
                  blockedBuiltin.push(conflict);
              } else if (existingNames.has(name)) {
                skipped++;
              } else {
                mcpServers.value.push({
                  name,
                  ...(cfg as object),
                  ...(info.description
                    ? { description: info.description }
                    : {}),
                });
                existingNames.add(name);
                added++;
              }
              break;
            }
          }
        } catch {
          // skip invalid item
        }
      }
      if (blockedBuiltin.length > 0) {
        message.warning(
          `以下 MCP 已由系统内置，已自动跳过: ${blockedBuiltin.join(', ')}`,
        );
      }
      if (added > 0) {
        message.success(
          skipped > 0
            ? `已添加 ${added} 个，${skipped} 个已存在已跳过`
            : `已添加 ${added} 个 MCP 服务`,
        );
        mcpAddModal.visible = false;
        mcpAddModal.selectedIds = [];
      } else if (skipped > 0 || blockedBuiltin.length > 0) {
        if (blockedBuiltin.length === 0)
          message.warning('所选 MCP 均已添加，请勿重复添加');
      } else {
        message.warning('所选项无有效配置，请重试');
      }
    };

    const saveMcpModal = () => {
      const isEditMode = mcpModal.editingIndex >= 0;
      const { items, error } = mcpJsonToItems(mcpModal.jsonText, isEditMode);
      if (error) {
        mcpModal.jsonError = error;
        message.warning(error);
        return;
      }
      if (items.length === 0) {
        mcpModal.jsonError = '未找到有效的 MCP 服务配置';
        message.warning('未找到有效的 MCP 服务配置');
        return;
      }

      const builtinConflicts = items
        .map((item: any) => findBuiltinConflict(item.url))
        .filter(Boolean) as string[];
      if (builtinConflicts.length > 0) {
        const names = [...new Set(builtinConflicts)].join(', ');
        mcpModal.jsonError = `以下 MCP 已由系统内置，无需手动配置: ${names}`;
        message.warning(mcpModal.jsonError);
        return;
      }

      if (isEditMode) {
        mcpServers.value[mcpModal.editingIndex] = items[0];
        message.success('MCP 服务已更新');
      } else {
        const existingNames = new Set(mcpServers.value.map((s: any) => s.name));
        const added: string[] = [];
        const skipped: string[] = [];

        for (const item of items) {
          if (existingNames.has(item.name)) {
            skipped.push(item.name);
          } else {
            mcpServers.value.push(item);
            existingNames.add(item.name);
            added.push(item.name);
          }
        }

        if (added.length > 0) {
          if (skipped.length > 0) {
            message.warning(
              `已添加 ${added.length} 个服务（${added.join(', ')}），${
                skipped.length
              } 个已存在已跳过（${skipped.join(', ')}）`,
            );
          } else {
            message.success(`已添加 ${added.length} 个 MCP 服务`);
          }
        } else {
          message.warning(`所有服务都已存在，未添加任何服务`);
        }
      }

      mcpModal.jsonError = '';
      mcpModal.visible = false;
    };

    const removeMcpServer = (index: number) => {
      mcpServers.value.splice(index, 1);
    };

    /* ══════════ Tree interactions ══════════ */

    const toggleDsExpand = (idx: number, e: MouseEvent) => {
      e.stopPropagation();
      if (expandedDs.value.has(idx)) expandedDs.value.delete(idx);
      else expandedDs.value.add(idx);
    };

    const selectDs = (idx: number) => {
      addDs.active = false;
      addTable.active = false;
      activeDsIdx.value = idx;
      activeTableIdx.value = -1;
      expandedDs.value.add(idx);
    };

    const selectTable = (dsIdx: number, tableIdx: number) => {
      addDs.active = false;
      addTable.active = false;
      activeDsIdx.value = dsIdx;
      activeTableIdx.value = tableIdx;
      expandedDs.value.add(dsIdx);
    };

    /* ══════════ Data source CRUD ══════════ */

    const startAddDs = () => {
      addTable.active = false;
      addDs.active = true;
      addDs.selectedType = '';
      addDs.availableSources = [];
      addDs.selectedSourceName = '';
      addDs.description = '';
      addDs.loadingSources = false;
    };

    const onDsTypeChange = async (type: string) => {
      addDs.selectedType = type;
      addDs.selectedSourceName = '';
      addDs.loadingSources = true;
      addDs.availableSources = [];
      try {
        const res = await BizResource.listAvailableDatasources({
          params: { type },
        });
        addDs.availableSources = res?.data?.body?.sources || [];
      } catch (e: any) {
        message.error('获取数据源列表失败');
      } finally {
        addDs.loadingSources = false;
      }
    };

    const confirmAddDs = () => {
      if (!addDs.selectedSourceName) return;
      if (
        metricsSources.value.some((d) => d.name === addDs.selectedSourceName)
      ) {
        message.warning('该数据源已添加');
        return;
      }
      metricsSources.value.push({
        name: addDs.selectedSourceName,
        type: addDs.selectedType,
        description: addDs.description.trim(),
        tables: [],
      });
      const newIdx = metricsSources.value.length - 1;
      activeDsIdx.value = newIdx;
      activeTableIdx.value = 0;
      expandedDs.value.add(newIdx);
      addDs.active = false;
    };

    const removeDs = (index: number) => {
      const ds = metricsSources.value[index];
      if (!ds) return;
      Modal.confirm({
        title: '确认移除数据源',
        content: `确定移除「${ds.name}」及其所有表和字段配置？`,
        okText: '移除',
        okType: 'danger',
        cancelText: '取消',
        onOk: () => {
          expandedDs.value.delete(index);
          metricsSources.value.splice(index, 1);
          if (index < activeDsIdx.value) activeDsIdx.value--;
          if (activeDsIdx.value >= metricsSources.value.length) {
            activeDsIdx.value = Math.max(0, metricsSources.value.length - 1);
          }
          activeTableIdx.value = 0;
        },
      });
    };

    /* ══════════ Table CRUD ══════════ */

    const loadTablesForAddTable = (ds: DataSourceDef, database?: string) => {
      if (!TABLE_DISCOVERABLE_TYPES.has(ds.type)) {
        addTable.loadingTables = false;
        return;
      }
      addTable.loadingTables = true;
      addTable.availableTables = [];
      addTable.tableName = '';
      addTable.columns = [];
      const payload: any = {
        datasource_name: ds.name,
        datasource_type: ds.type,
      };
      if (database) payload.database = database;
      BizResource.discoverTables(payload)
        .then((res: any) => {
          const tables: { name: string }[] = res?.data?.body?.tables || [];
          const existing = new Set((ds.tables || []).map((t) => t.name));
          addTable.availableTables = tables
            .map((t) => t.name)
            .filter((n) => !existing.has(n));
        })
        .catch(() => {
          message.error('获取表列表失败');
        })
        .finally(() => {
          addTable.loadingTables = false;
        });
    };

    const startAddTable = (dsIdx: number) => {
      addDs.active = false;
      activeDsIdx.value = dsIdx;
      expandedDs.value.add(dsIdx);
      addTable.active = true;
      addTable.tableName = '';
      addTable.description = '';
      addTable.columns = [];
      addTable.discoveringCols = false;
      addTable.availableTables = [];
      addTable.database = '';
      addTable.loadingDbs = false;
      addTable.availableDbs = [];
      addTable.retentionPolicy = '';
      addTable.availableRps = [];
      addTable.loadingRps = false;

      const ds = metricsSources.value[dsIdx];
      if (!ds) return;

      // Load RPs for InfluxDB
      if (ds.type === 'influxdb') {
        addTable.loadingRps = true;
        BizResource.discoverRetentionPolicies({ datasource_name: ds.name })
          .then((res: any) => {
            const rps = res?.data?.body?.retention_policies || [];
            addTable.availableRps = rps;
            if (rps.length === 1) addTable.retentionPolicy = rps[0].name;
          })
          .catch(() => {
            /* silent */
          })
          .finally(() => {
            addTable.loadingRps = false;
          });
      }

      // Load databases for ClickHouse — defer table loading until database is selected
      if (DATABASE_DISCOVERABLE_TYPES.has(ds.type)) {
        addTable.loadingDbs = true;
        BizResource.discoverDatabases({
          datasource_name: ds.name,
          datasource_type: ds.type,
        })
          .then((res: any) => {
            const dbs: { name: string }[] = res?.data?.body?.databases || [];
            const dbNames = dbs.map((d) => d.name);
            addTable.availableDbs = dbNames;
            if (dbNames.length > 0) {
              addTable.database = dbNames.includes('default')
                ? 'default'
                : dbNames[0];
              loadTablesForAddTable(ds, addTable.database);
            }
          })
          .catch(() => {
            message.error('获取数据库列表失败');
          })
          .finally(() => {
            addTable.loadingDbs = false;
          });
        return;
      }

      loadTablesForAddTable(ds);
    };

    /** 仅更新表名并清空已发现的字段，不请求接口（避免输入过程中频繁触发 columns 发现） */
    const onAddTableNameChange = (name: string) => {
      addTable.tableName = name;
      addTable.columns = [];
    };

    /** 表名输入框失焦或从下拉选中表名时，再请求 columns 自动发现 */
    const discoverColumnsForAddTable = async () => {
      const name = addTable.tableName.trim();
      if (!name) return;
      const ds = activeDs.value;
      if (!ds || !COLUMN_DISCOVERABLE_TYPES.has(ds.type)) return;
      const rp = ds.type === 'influxdb' ? addTable.retentionPolicy : undefined;
      if (ds.type === 'influxdb' && !rp) return;

      addTable.discoveringCols = true;
      try {
        const res = await BizResource.discoverColumns({
          datasource_name: ds.name,
          datasource_type: ds.type,
          table_name: name,
          retention_policy: rp || undefined,
        });
        const cols: { name: string; type: string }[] =
          res?.data?.body?.columns || [];
        addTable.columns = cols.map((c) => ({
          name: c.name,
          type: c.type || '',
          description: '',
        }));
        if (cols.length > 0) message.success(`发现 ${cols.length} 个字段`);
      } catch {
        // Silent - user can still add fields manually
      } finally {
        addTable.discoveringCols = false;
      }
    };

    const confirmAddTable = () => {
      const ds = activeDs.value;
      const name = addTable.tableName.trim();
      if (!ds || !name) return;
      if (!ds.tables) ds.tables = [];
      if (ds.tables.some((t) => t.name === name)) {
        message.warning('该表已存在');
        return;
      }
      // Validate: manually added fields must have a name. MongoDB and
      // HBase are typeless on the wire — their discover-columns paths
      // only report field/qualifier names (alert's executeDatasourceQuery
      // RowSet has no per-column type for those engines). Forcing a
      // non-empty ``type`` here would block every save, so we only
      // enforce the type column for engines that can actually populate
      // it. See ``TYPELESS_COLUMN_TYPES``.
      const requireType = !TYPELESS_COLUMN_TYPES.has(ds.type);
      const invalidCols = addTable.columns.filter(
        (c) => !c.name.trim() || (requireType && !c.type.trim()),
      );
      if (invalidCols.length > 0) {
        message.warning(
          requireType
            ? '请确保所有字段的名称和类型不为空'
            : '请确保所有字段的名称不为空',
        );
        return;
      }
      const tableDef: TableDef = {
        name,
        description: addTable.description.trim(),
        columns: addTable.columns.map((c) => ({ ...c })),
      };
      if (DATABASE_DISCOVERABLE_TYPES.has(ds.type) && addTable.database) {
        tableDef.database = addTable.database;
      }
      // Store RP for InfluxDB
      if (ds.type === 'influxdb' && addTable.retentionPolicy) {
        tableDef.retention_policy = addTable.retentionPolicy;
      }
      ds.tables.push(tableDef);
      activeTableIdx.value = ds.tables.length - 1;
      addTable.active = false;
    };

    const removeTable = (tableIndex: number) => {
      const ds = activeDs.value;
      const table = ds?.tables?.[tableIndex];
      if (!ds?.tables || !table) return;
      Modal.confirm({
        title: '确认移除表',
        content: `确定移除「${table.name}」及其所有字段配置？`,
        okText: '移除',
        okType: 'danger',
        cancelText: '取消',
        onOk: () => {
          ds.tables!.splice(tableIndex, 1);
          if (tableIndex < activeTableIdx.value) activeTableIdx.value--;
          if (activeTableIdx.value >= (ds.tables?.length || 0)) {
            activeTableIdx.value = Math.max(0, (ds.tables?.length || 0) - 1);
          }
        },
      });
    };

    /* ══════════ Column operations (inline on activeTable) ══════════ */

    const addColumn = () => {
      activeTable.value?.columns.push({ name: '', type: '', description: '' });
    };

    const removeColumn = (colIndex: number) => {
      activeTable.value?.columns.splice(colIndex, 1);
    };

    /**
     * Open the column selection modal for auto-discover.
     * target: 'table' = apply to activeTable, 'addTable' = apply to addTable.columns
     */
    const openDiscoverModal = async (
      target: 'table' | 'addTable',
      retentionPolicy?: string,
    ) => {
      const ds = activeDs.value;
      if (!ds) return;

      const tableName =
        target === 'table'
          ? activeTable.value?.name
          : addTable.tableName.trim();
      if (!tableName) return;

      if (!COLUMN_DISCOVERABLE_TYPES.has(ds.type)) {
        message.info('该数据源类型暂不支持自动发现');
        return;
      }

      // InfluxDB: resolve RP
      if (ds.type === 'influxdb' && !retentionPolicy) {
        // Try stored RP first
        if (target === 'addTable' && addTable.retentionPolicy) {
          retentionPolicy = addTable.retentionPolicy;
        } else if (target === 'table' && activeTable.value?.retention_policy) {
          retentionPolicy = activeTable.value.retention_policy;
        } else {
          // Need to show RP modal
          colSelectModal.target = target;
          rpModal.visible = true;
          rpModal.loading = true;
          rpModal.policies = [];
          rpModal.selectedRp = '';
          try {
            const res = await BizResource.discoverRetentionPolicies({
              datasource_name: ds.name,
            });
            const policies = res?.data?.body?.retention_policies || [];
            rpModal.policies = policies;
            if (policies.length === 1) rpModal.selectedRp = policies[0].name;
          } catch {
            message.error('获取 Retention Policy 列表失败');
            rpModal.visible = false;
          } finally {
            rpModal.loading = false;
          }
          return;
        }
      }

      // 先请求接口，有字段时才打开弹窗，避免「未发现任何字段」时弹窗闪一下又关闭
      colSelectModal.target = target;
      colSelectModal.loading = true;
      colSelectModal.columns = [];

      try {
        const res = await BizResource.discoverColumns({
          datasource_name: ds.name,
          datasource_type: ds.type,
          table_name: tableName,
          retention_policy: retentionPolicy || undefined,
        });
        const cols: { name: string; type: string }[] =
          res?.data?.body?.columns || [];
        if (cols.length === 0) {
          message.info('未发现任何字段');
          return;
        }
        colSelectModal.columns = cols.map((c) => ({
          name: c.name,
          type: c.type || '',
          selected: true,
        }));
        colSelectModal.visible = true;
      } catch {
        message.error('获取字段列表失败');
      } finally {
        colSelectModal.loading = false;
      }
    };

    const confirmColumnSelect = () => {
      const selected = colSelectModal.columns.filter((c) => c.selected);
      if (selected.length === 0) {
        message.warning('请至少选择一个字段');
        return;
      }

      if (colSelectModal.target === 'table' && activeTable.value) {
        const existing = new Map(
          activeTable.value.columns.map((c) => [c.name, c]),
        );
        activeTable.value.columns = selected.map((c) => ({
          name: c.name,
          type: c.type,
          description: existing.get(c.name)?.description || '',
        }));
      } else if (colSelectModal.target === 'addTable') {
        const existing = new Map(addTable.columns.map((c) => [c.name, c]));
        addTable.columns = selected.map((c) => ({
          name: c.name,
          type: c.type,
          description: existing.get(c.name)?.description || '',
        }));
      }

      message.success(`已导入 ${selected.length} 个字段`);
      colSelectModal.visible = false;
    };

    const toggleAllColumns = (checked: boolean) => {
      colSelectModal.columns.forEach((c) => {
        c.selected = checked;
      });
    };

    const confirmRpAndDiscover = () => {
      if (!rpModal.selectedRp) {
        message.warning('请选择一个 Retention Policy');
        return;
      }
      rpModal.visible = false;
      const target = (colSelectModal.target || 'table') as 'table' | 'addTable';
      openDiscoverModal(target, rpModal.selectedRp);
    };

    /* ══════════ Fetch / Save ══════════ */

    const fetchConfig = async () => {
      if (!configId.value) return;
      loading.value = true;
      try {
        const res = await AgentConfigResource.get({ configId: configId.value });
        const body = res?.data?.body;
        if (!body?.found || !body?.config) {
          message.error('未找到该 Agent 配置');
          router.replace('/config');
          return;
        }
        const cfg: AgentConfigForm = body.config as any;
        let analysis_guidelines = '';
        let domain_knowledge = '';
        if (cfg.prompt) {
          try {
            const p = JSON.parse(cfg.prompt);
            analysis_guidelines = p.analysis_guidelines ?? '';
            domain_knowledge = p.domain_knowledge ?? '';
          } catch (_) {}
        }
        formData.value = {
          agent_name: cfg.agent_name ?? '',
          agent_type: cfg.agent_type ?? (cfg as any).agentType ?? 'custom',
          description: cfg.description || '',
          feishu_root_link:
            cfg.feishu_root_link ?? (cfg as any).feishu_root_node ?? '',
          analysis_guidelines,
          domain_knowledge,
          business_line: (cfg as any).business_line ?? undefined,
          tags: Array.isArray((cfg as any).tags) ? [...(cfg as any).tags] : [],
        };
        configOperators.value = Array.isArray((cfg as any).operators)
          ? [...(cfg as any).operators]
          : [];
        metricsSources.value = (cfg.metrics_sources || []).map((ds: any) => ({
          ...ds,
          tables: (ds.tables || []).map((t: any) => ({
            ...t,
            columns: (t.columns || []).map((c: any) => ({
              name: c.name || '',
              type: c.type || '',
              description: c.description || '',
            })),
          })),
        }));
        mcpServers.value = cfg.mcp_servers || [];
        // 后端 ExternalSkillRef 形状已对齐前端 type；直接接收。
        externalSkills.value = Array.isArray((cfg as any).external_skills)
          ? ((cfg as any).external_skills as ExternalSkillRef[])
          : [];
        disabledMcps.value = Array.isArray((cfg as any).disabled_mcps)
          ? (cfg as any).disabled_mcps
          : [];
        expandedDs.value = new Set(
          metricsSources.value.map((_: any, i: number) => i),
        );
        // 拉当前 agent 已绑定的企业微信机器人；rag 侧未就绪时 composable 内部
        // 会优雅降级为空并置 listUnavailable=true，页面其它 section 不受影响。
        const loadedAgentName = String(cfg.agent_name || formData.value.agent_name || '');
        if (loadedAgentName) fetchWechatBindings(loadedAgentName);
      } catch (e) {
        console.error('Failed to fetch config:', e);
        message.error('加载配置失败');
      } finally {
        loading.value = false;
      }
    };

    const goToSopHarness = () => {
      Modal.confirm({
        title: '即将跳转到 SOP Harness',
        content: '请确保已保存当前改动，否则未保存的内容可能会丢失。',
        okText: '继续跳转',
        cancelText: '取消',
        onOk: () => {
          const agentName = formData.value.agent_name || '';
          const sopLink = formData.value.feishu_root_link || '';
          const query: Record<string, string> = { from: 'agent' };
          if (agentName) query.agentName = agentName;
          if (sopLink) query.sopLink = sopLink;
          router.push({ path: '/sop-harness', query });
        },
      });
    };

    /**
     * Build a payload that mirrors AgentConfigCreate so it can be sent to
     * /create, /update, /validate, or stuffed into the harness panel as
     * `agentSnapshot`. We always rebuild from the live refs so callers can't
     * drift from what the user actually sees.
     */
    const buildPayload = (): any => ({
      agent_name: formData.value.agent_name.trim(),
      agent_type: formData.value.agent_type,
      description: formData.value.description,
      feishu_root_link: formData.value.feishu_root_link || '',
      prompt: JSON.stringify({
        analysis_guidelines: formData.value.analysis_guidelines || '',
        domain_knowledge: formData.value.domain_knowledge || '',
      }),
      metrics_sources: metricsSources.value,
      mcp_servers: mcpServers.value,
      external_skills: externalSkills.value,
      business_line: formData.value.business_line || undefined,
      tags: formData.value.tags || [],
    });

    /**
     * Apply an AGENT_PATCH from the harness AI to the live form. Uses
     * shallow per-field assignment for the textual fields and full-array
     * replacement for metrics_sources/mcp_servers (per AGENT_PATCH protocol).
     * Each touched field flashes once + is added to the "AI 已填充" set.
     */
    const applyAgentPatch = (patch: AgentPatch) => {
      if (!patch || typeof patch !== 'object') return;
      let touched = false;

      const setText = (key: keyof typeof formData.value, val: any) => {
        if (typeof val !== 'string') return;
        (formData.value as any)[key] = val;
        flashField(key as string);
        markAiTouched(key as string);
        touched = true;
      };

      if ('agent_name' in patch && !isEdit.value) {
        // 编辑模式不允许 AI 改名（后端也禁），仅在创建模式生效
        setText('agent_name', patch.agent_name);
      }
      if ('description' in patch) setText('description', patch.description);
      if ('analysis_guidelines' in patch)
        setText('analysis_guidelines', patch.analysis_guidelines);
      if ('domain_knowledge' in patch)
        setText('domain_knowledge', patch.domain_knowledge);
      if ('feishu_root_link' in patch)
        setText('feishu_root_link', patch.feishu_root_link);
      if (Array.isArray(patch.metrics_sources)) {
        metricsSources.value = patch.metrics_sources.map((ds: any) => ({
          ...ds,
          description: ds?.description || '',
          tables: (ds?.tables || []).map((t: any) => ({
            ...t,
            description: t?.description || '',
            columns: (t?.columns || []).map((c: any) => ({
              name: c?.name || '',
              type: c?.type || '',
              description: c?.description || '',
            })),
          })),
        }));
        flashField('metrics_sources');
        markAiTouched('metrics_sources');
        touched = true;
      }
      if (Array.isArray(patch.mcp_servers)) {
        mcpServers.value = [...patch.mcp_servers];
        flashField('mcp_servers');
        markAiTouched('mcp_servers');
        touched = true;
      }
    };

    const openHarnessRegenerate = () => {
      Modal.confirm({
        title: '重新生成将覆盖当前 Agent 配置',
        content:
          'AI 会基于现有配置 + 你的新诉求重写所有字段（含数据源 / MCP / 分析指引 / 领域知识）。是否继续？',
        okText: '继续',
        cancelText: '取消',
        onOk: () => {
          harnessMode.value = 'regenerate';
          harnessTargetField.value = '';
        },
      });
    };

    const openHarnessFieldRefine = (fieldName: string) => {
      harnessMode.value = 'field_refine';
      harnessTargetField.value = fieldName;
    };

    /** 手动模式下"切换字段"返回按钮 → 回 idle */
    const backToHarnessIdle = () => {
      harnessMode.value = 'idle';
      harnessTargetField.value = '';
    };

    /** 某字段是否应该显示"AI 帮我改"按钮：
     *  - 编辑页：始终显示（需要用户主动打开面板）
     *  - 创建页手动模式：显示（面板常驻，点击即切 field_refine）
     *  - 创建页 AI 模式：不显示（左侧是预览，没有表单字段） */
    const showFieldAiButton = computed(
      () => isEdit.value || formMode.value === 'manual',
    );

    /**
     * Three-stage save flow:
     *   1. POST /validate
     *   2. auto_fixed → merge patches into form, ask user to re-confirm, abort save
     *   3. severe → block, show issues
     *   4. warning → confirm modal, then proceed
     *   5. ok → persist
     */
    /** 后端在 save 后会异步跑 LLM 校验，body.verify_scheduled 给出本次入队的任务数。
     *  >0 时提示用户稍后刷新页面查看校验结果（前端不主动轮询）。 */
    const announceVerifyScheduled = (scheduled: number): void => {
      if (scheduled > 0) {
        message.info(
          `外部 skill 正在后台校验（${scheduled} 项），请稍后刷新页面查看结果`,
        );
      }
    };

    const persistPayload = async (): Promise<void> => {
      const payload = buildPayload();
      if (isEdit.value) {
        const res = await AgentConfigResource.update({
          configId: configId.value,
          ...payload,
        });
        const scheduled = Number(res?.data?.body?.verify_scheduled || 0);
        message.success('保存成功');
        announceVerifyScheduled(scheduled);
        clearDraft();
        draftDirty = false;
      } else {
        const res = await AgentConfigResource.create(payload);
        const newId = res?.data?.body?.data?.id;
        const scheduled = Number(res?.data?.body?.verify_scheduled || 0);
        message.success('创建成功');
        announceVerifyScheduled(scheduled);
        clearDraft();
        draftDirty = false;
        if (newId) router.replace(`/config/edit/${newId}`);
      }
    };

    const handleSave = async () => {
      const name = formData.value.agent_name.trim();
      if (!name) {
        message.warning('请输入名称');
        return;
      }
      if (!formData.value.business_line) {
        message.warning('业务线必填，请选择业务线');
        return;
      }

      // MongoDB and HBase are typeless — alert's executeDatasourceQuery
      // RowSet returns only field/qualifier names without per-column
      // types, so the discover-columns path always produces empty
      // ``type``. Skip the type check for those engines; ``name`` is
      // still required (matches the per-table add validator above and
      // the shared ``TYPELESS_COLUMN_TYPES`` set).
      for (const ds of metricsSources.value) {
        const requireType = !TYPELESS_COLUMN_TYPES.has(ds.type);
        for (const table of ds.tables || []) {
          const emptyFields = table.columns.filter(
            (c) => !c.name.trim() || (requireType && !c.type.trim()),
          );
          if (emptyFields.length > 0) {
            message.warning(
              requireType
                ? `表「${table.name}」中存在字段名或类型为空的记录，请补全`
                : `表「${table.name}」中存在字段名为空的记录，请补全`,
            );
            return;
          }
        }
      }

      saving.value = true;
      try {
        const payload = buildPayload();
        let issues: any[] = [];
        try {
          const res = await AgentHarnessResource.validate(payload);
          issues = res?.data?.body?.issues || [];
        } catch (e) {
          // 校验接口失败不阻塞保存（降级到旧行为），但记录日志
          console.warn(
            'agent config validate failed, fallback to direct save:',
            e,
          );
        }

        const autoFixed = issues.filter((i) => i.severity === 'auto_fixed');
        if (autoFixed.length > 0) {
          // 合并最后一个 patch（每个 issue 都是带前序合并后的全量 patch；保险起见按顺序合并）
          for (const issue of autoFixed) {
            if (issue.patch && typeof issue.patch === 'object') {
              applyAgentPatch(issue.patch as AgentPatch);
            }
          }
          Modal.info({
            title: 'AI 已自动补齐配置',
            width: 520,
            content: () => (
              <div>
                <p style={{ marginBottom: '8px' }}>
                  系统检测到以下需要自动补齐的项，已写回左侧表单，请检查无误后再次点击保存：
                </p>
                <ul style={{ margin: 0, paddingLeft: '20px' }}>
                  {autoFixed.map((i: any, idx: number) => (
                    <li key={idx} style={{ marginBottom: '4px' }}>
                      <strong>[{i.field}]</strong> {i.message}
                    </li>
                  ))}
                </ul>
              </div>
            ),
          });
          saving.value = false;
          return;
        }

        const severe = issues.filter((i) => i.severity === 'severe');
        if (severe.length > 0) {
          Modal.error({
            title: '存在阻塞性问题，无法保存',
            width: 560,
            content: () => (
              <div>
                <ul style={{ margin: 0, paddingLeft: '20px' }}>
                  {severe.map((i: any, idx: number) => (
                    <li key={idx} style={{ marginBottom: '6px' }}>
                      <strong>[{i.field}]</strong> {i.message}
                      {i.hint ? (
                        <div style={{ color: '#8c8c8c', fontSize: '12px' }}>
                          提示：{i.hint}
                        </div>
                      ) : null}
                    </li>
                  ))}
                </ul>
              </div>
            ),
          });
          saving.value = false;
          return;
        }

        const warnings = issues.filter((i) => i.severity === 'warning');
        if (warnings.length > 0) {
          const proceed = await new Promise<boolean>((resolve) => {
            Modal.confirm({
              title: `存在 ${warnings.length} 项警告，是否仍要保存？`,
              width: 560,
              content: () => (
                <ul style={{ margin: 0, paddingLeft: '20px' }}>
                  {warnings.map((i: any, idx: number) => (
                    <li key={idx} style={{ marginBottom: '6px' }}>
                      <strong>[{i.field}]</strong> {i.message}
                    </li>
                  ))}
                </ul>
              ),
              okText: '确认保存',
              cancelText: '返回修改',
              onOk: () => resolve(true),
              onCancel: () => resolve(false),
            });
          });
          if (!proceed) {
            saving.value = false;
            return;
          }
        }

        await persistPayload();
      } catch (e: any) {
        message.error(e?.response?.data?.detail || e?.message || '操作失败');
      } finally {
        saving.value = false;
      }
    };

    const goBack = () => router.push('/config');

    /** 创建时可见的类型选项：非名单用户仅能选「自定义」 */
    const agentTypeOptions = computed(() =>
      canEditSystemAgent.value
        ? agentTypes.value
        : agentTypes.value.filter((t) => t === 'custom'),
    );
    /** 是否展示类型选择：创建时非名单用户隐去类型选项（仅 custom）；编辑时由权限与是否 system 决定 */
    const showTypeField = computed(
      () => isEdit.value || canEditSystemAgent.value,
    );

    onMounted(async () => {
      ensureFieldFlashStyleInjected();
      try {
        const [user, typesRes, editorsRes, builtinRes] = await Promise.all([
          fetchCurrentUser(),
          AgentConfigResource.types(),
          AgentConfigResource.systemEditors(),
          AgentConfigResource.builtinMcps().catch(() => null),
        ]);
        const builtinBody = builtinRes?.data?.body ?? builtinRes?.body;
        if (builtinBody?.items && Array.isArray(builtinBody.items)) {
          builtinMcps.value = builtinBody.items;
        }
        currentUserMail.value = user?.mail ?? '';
        const employeeNumber = user?.employeeNumber ?? '';
        const typesBody = typesRes?.data?.body ?? typesRes?.data;
        const list = typesBody?.data ?? typesBody?.agentTypes;
        if (Array.isArray(list) && list.length > 0) agentTypes.value = list;
        const editorsBody = editorsRes?.data?.body ?? editorsRes?.data;
        const editorIds: string[] =
          editorsBody?.userIds ?? editorsBody?.user_ids ?? [];
        canEditSystemAgent.value =
          !!employeeNumber &&
          editorIds.some((id: string) => (id || '').trim() === employeeNumber);
      } catch {
        // ignore
      }
      if (isEdit.value) {
        await fetchConfig();
        if (
          formData.value.agent_type === 'system' &&
          !canEditSystemAgent.value
        ) {
          message.error('您无权限编辑系统 Agent');
          router.replace('/config');
          return;
        }
        if (
          formData.value.agent_type !== 'system' &&
          !canEditSystemAgent.value &&
          !configOperators.value.includes(currentUserMail.value)
        ) {
          message.error('您不在该 Agent 的可操作成员中，无法编辑');
          router.replace('/config');
          return;
        }
        // 编辑模式默认展示服务端数据；本地草稿不自动 apply，由用户点击「恢复草稿」按钮决定
      } else if (draftRestoredOnEnter) {
        // 新建模式：同步恢复已完成；给一条提示
        message.info('已恢复上次未保存的草稿');
      }

      draftSaveArmed = true;
      // 进入即从已恢复的草稿启动 → 视作 dirty，确保切走时仍会刷新草稿
      if (draftRestoredOnEnter) draftDirty = true;

      // 表单状态变化 → debounce 保存（新建 / 编辑 共用同一份机制，写入各自的 draftKey）
      watch(
        [
          formData,
          metricsSources,
          mcpServers,
          disabledMcps,
          formMode,
          harnessMode,
          harnessTargetField,
          aiTouchedFields,
          expandedDs,
        ],
        () => {
          draftDirty = true;
          scheduleDraftSave();
        },
        { deep: true },
      );

      // harness 对话变化无法被父层 watch 直接捕获，使用周期采样作为兜底；
      // 若 harness 出现新用户消息则视作 dirty
      draftHarnessTickTimer = setInterval(() => {
        if (!draftDirty) {
          const snap = harnessPanelRef.value?.getDraftSnapshot?.();
          if (snap?.fieldDialogs) {
            for (const d of Object.values(snap.fieldDialogs)) {
              const msgs = (d as any)?.messages;
              if (
                Array.isArray(msgs) &&
                msgs.some((m: any) => m?.role === 'user')
              ) {
                draftDirty = true;
                break;
              }
            }
          }
        }
        scheduleDraftSave();
      }, DRAFT_HARNESS_TICK_MS);
      // 切走/刷新前同步刷一次
      beforeUnloadHandler = () => {
        persistDraftNow();
      };
      window.addEventListener('beforeunload', beforeUnloadHandler);
    });

    let draftHarnessTickTimer: ReturnType<typeof setInterval> | null = null;
    let beforeUnloadHandler: (() => void) | null = null;

    onBeforeUnmount(() => {
      if (draftSaveTimer) {
        clearTimeout(draftSaveTimer);
        draftSaveTimer = null;
      }
      if (draftHarnessTickTimer) {
        clearInterval(draftHarnessTickTimer);
        draftHarnessTickTimer = null;
      }
      if (beforeUnloadHandler) {
        window.removeEventListener('beforeunload', beforeUnloadHandler);
        beforeUnloadHandler = null;
      }
      // 组件卸载（取消/返回/路由跳走）时同步刷一次，避免最后一次 debounce 未落盘
      persistDraftNow();
    });

    /* ══════════════ Render helpers ══════════════ */

    const renderColumnGrid = () => {
      const table = activeTable.value;
      if (!table || table.columns.length === 0) return null;
      return (
        <div style={s.colGrid}>
          <div style={s.colGridHeader}>
            <span style={s.colCellName}>字段名</span>
            <span style={s.colCellType}>类型</span>
            <span style={s.colCellDesc}>说明</span>
            <span style={s.colCellAction} />
          </div>
          {table.columns.map((col, cIdx) => (
            <div key={cIdx} style={s.colRow}>
              <Tooltip title={col.name || undefined}>
                <div
                  class='config-ds-col-name-wrap'
                  style={{ ...s.colCellName, padding: 0 }}
                >
                  <Input
                    value={col.name}
                    placeholder='字段名'
                    size='small'
                    bordered={false}
                    style={{
                      width: '100%',
                      border: 'none',
                      padding: '4px 12px',
                      fontFamily: s.colCellNameVal.fontFamily,
                      fontSize: '12px',
                      fontWeight: '500',
                    }}
                    onChange={(e: any) => {
                      col.name = e.target.value;
                    }}
                  />
                </div>
              </Tooltip>
              <Tooltip title={col.type || undefined}>
                <div
                  class='config-ds-col-type-wrap'
                  style={{ ...s.colCellType, padding: 0 }}
                >
                  <Input
                    value={col.type}
                    placeholder='类型'
                    size='small'
                    bordered={false}
                    style={{
                      width: '100%',
                      border: 'none',
                      padding: '4px 8px',
                      fontSize: '12px',
                    }}
                    onChange={(e: any) => {
                      col.type = e.target.value;
                    }}
                  />
                </div>
              </Tooltip>
              <Input
                value={col.description}
                placeholder='说明（可选）'
                size='small'
                style={{
                  ...s.colCellDesc,
                  border: 'none',
                  background: 'transparent',
                  padding: '4px 8px',
                }}
                onChange={(e: any) => {
                  col.description = e.target.value;
                }}
              />
              <Button
                type='text'
                size='small'
                danger
                onClick={() => removeColumn(cIdx)}
                style={{ ...s.colCellAction, padding: '0' }}
              >
                <DeleteOutlined style={{ fontSize: '12px' }} />
              </Button>
            </div>
          ))}
        </div>
      );
    };

    /* ══════════════ Render ══════════════ */

    return () => (
      <div
        style={{
          ...s.page,
          ...(isDraggingPanel.value
            ? { userSelect: 'none', cursor: 'col-resize' }
            : {}),
        }}
      >
        {/* ── Top bar ── */}
        <div style={s.topBar}>
          <button
            style={s.backBtn}
            class='agent-edit-back-btn'
            onClick={goBack}
          >
            <ArrowLeftOutlined />
            <span>返回</span>
          </button>
          <div style={s.pageTitle}>
            {isEdit.value ? '编辑 Agent' : '新建 Agent'}
          </div>
          <div style={s.topBarActions}>
            {!isEdit.value ? (
              <Segmented
                value={formMode.value}
                options={[
                  { label: 'AI 生成', value: 'ai' },
                  { label: '手动填写', value: 'manual' },
                ]}
                onChange={onFormModeChange}
              />
            ) : null}
            {!isEdit.value ? (
              <Tooltip
                title={
                  draftAvailableForNew.value
                    ? '清空本地草稿与当前表单/对话内容'
                    : '暂无可清空的草稿'
                }
              >
                <Button
                  onClick={clearDraftManually}
                  icon={<DeleteOutlined />}
                  disabled={!draftAvailableForNew.value}
                  danger
                >
                  清空草稿
                </Button>
              </Tooltip>
            ) : null}
            {isEdit.value ? (
              <Tooltip
                title={
                  draftAvailableForEdit.value
                    ? '用本地保存的草稿覆盖当前内容'
                    : '暂无可恢复的草稿'
                }
              >
                <Button
                  onClick={restoreDraftManually}
                  icon={<HistoryOutlined />}
                  disabled={!draftAvailableForEdit.value}
                >
                  恢复草稿
                </Button>
              </Tooltip>
            ) : null}
            {isEdit.value ? (
              <Button
                onClick={openHarnessRegenerate}
                icon={<ThunderboltOutlined />}
              >
                重新生成
              </Button>
            ) : null}
            <Button onClick={goBack}>取消</Button>
            <Button
              type='primary'
              loading={saving.value}
              onClick={handleSave}
              style={{ minWidth: '100px' }}
            >
              {isEdit.value ? '保存' : '创建'}
            </Button>
          </div>
        </div>

        {/* ── Body ── */}
        {loading.value ? (
          <div style={s.loadingWrap}>
            <Spin size='large' />
          </div>
        ) : (
          <div style={s.body}>
            <div style={s.leftPanel}>
              {!isEdit.value && formMode.value === 'ai' ? (
                <ConfigPreview
                  data={{
                    agent_name: formData.value.agent_name,
                    description: formData.value.description,
                    feishu_root_link: formData.value.feishu_root_link,
                    analysis_guidelines: formData.value.analysis_guidelines,
                    domain_knowledge: formData.value.domain_knowledge,
                    metrics_sources: metricsSources.value,
                    mcp_servers: mcpServers.value,
                    external_skills: externalSkills.value,
                  }}
                />
              ) : (
                <div style={s.main}>
                  {/* ──── Section: 基本信息 ──── */}
                  <div style={s.sectionCard}>
                    <div style={s.sectionHeader}>
                      <span
                        style={{
                          ...s.sectionIcon,
                          backgroundColor: '#f5f5f5',
                          color: '#8c8c8c',
                        }}
                      >
                        <FormOutlined />
                      </span>
                      <div>
                        <div style={s.sectionTitle}>基本信息</div>
                        <div style={s.sectionDesc}>Agent 的名称和描述</div>
                      </div>
                    </div>
                    <div style={s.fieldRow}>
                      <div style={s.fieldGroup}>
                        <div style={s.fieldLabel}>
                          名称
                          <span style={s.required}>*</span>
                        </div>
                        <Input
                          v-model:value={formData.value.agent_name}
                          placeholder='唯一标识，创建后不可修改'
                          disabled={isEdit.value}
                          size='large'
                        />
                      </div>
                      {showTypeField.value && (
                        <div style={s.fieldGroup}>
                          <div style={s.fieldLabel}>类型</div>
                          <Select
                            v-model:value={formData.value.agent_type}
                            options={agentTypeOptions.value.map((t) => ({
                              value: t,
                              label: t === 'system' ? '系统' : '自定义',
                            }))}
                            style={{ width: '100%' }}
                            size='large'
                            disabled={
                              isEdit.value &&
                              formData.value.agent_type === 'system'
                            }
                          />
                        </div>
                      )}
                      <div
                        style={s.fieldGroup}
                        class={fieldFlashClass('description')}
                      >
                        <div style={s.fieldLabel}>
                          描述
                          {aiTouchedFields.value.has('description') ? (
                            <Tag
                              color='blue'
                              style={{ marginLeft: '6px', fontSize: '11px' }}
                            >
                              AI 已填充
                            </Tag>
                          ) : null}
                          {showFieldAiButton.value ? (
                            <Tooltip title='让 AI 帮我改这一项'>
                              <Button
                                type='link'
                                size='small'
                                icon={<RobotOutlined />}
                                onClick={() =>
                                  openHarnessFieldRefine('description')
                                }
                                style={{
                                  padding: '0 4px',
                                  marginLeft: '8px',
                                  height: 'auto',
                                  fontSize: '12px',
                                }}
                              >
                                AI 辅助
                              </Button>
                            </Tooltip>
                          ) : null}
                        </div>
                        <Input
                          v-model:value={formData.value.description}
                          placeholder='简要描述该 Agent 的用途和职责'
                          size='large'
                        />
                      </div>
                      <div style={s.fieldGroup}>
                        <div style={s.fieldLabel}>
                          业务线 <span style={{ color: '#ff4d4f' }}>*</span>
                        </div>
                        <Select
                          v-model:value={formData.value.business_line}
                          placeholder='选择业务线（必填）'
                          allowClear
                          showSearch
                          optionFilterProp='label'
                          options={BUSINESS_LINE_OPTIONS}
                          style={{ width: '100%' }}
                          size='large'
                        />
                      </div>
                      <div style={s.fieldGroup}>
                        <div style={s.fieldLabel}>标签</div>
                        <Select
                          value={formData.value.tags}
                          mode='tags'
                          placeholder={`输入标签后回车，最多 ${TAG_MAX_COUNT} 个`}
                          allowClear
                          tokenSeparators={[',', '，', ' ']}
                          maxTagCount={6}
                          style={{ width: '100%' }}
                          size='large'
                          onChange={(val: any) => {
                            const next = (val as string[]) ?? [];
                            if (next.length > TAG_MAX_COUNT) {
                              message.warning(`标签最多 ${TAG_MAX_COUNT} 个`);
                              formData.value.tags = next.slice(0, TAG_MAX_COUNT);
                            } else {
                              formData.value.tags = next;
                            }
                          }}
                        />
                      </div>
                    </div>
                  </div>

                  {/* ──── Section: 行为定制 ──── */}
                  <div style={s.sectionCard}>
                    <div style={s.sectionHeader}>
                      <span
                        style={{
                          ...s.sectionIcon,
                          backgroundColor: '#f5f5f5',
                          color: '#8c8c8c',
                        }}
                      >
                        <SettingOutlined />
                      </span>
                      <div>
                        <div style={s.sectionTitle}>行为定制</div>
                        <div style={s.sectionDesc}>
                          分析指引与领域知识会注入到 Agent 的
                          prompt，帮助更准确查询和分析数据
                        </div>
                      </div>
                    </div>
                    <div
                      style={s.fieldGroup}
                      class={fieldFlashClass('analysis_guidelines')}
                    >
                      <div style={s.fieldLabel}>
                        分析指引
                        {aiTouchedFields.value.has('analysis_guidelines') ? (
                          <Tag
                            color='blue'
                            style={{ marginLeft: '6px', fontSize: '11px' }}
                          >
                            AI 已填充
                          </Tag>
                        ) : null}
                        {showFieldAiButton.value ? (
                          <Tooltip title='让 AI 帮我改分析指引'>
                            <Button
                              type='link'
                              size='small'
                              icon={<RobotOutlined />}
                              onClick={() =>
                                openHarnessFieldRefine('analysis_guidelines')
                              }
                              style={{
                                padding: '0 4px',
                                marginLeft: '8px',
                                height: 'auto',
                                fontSize: '12px',
                              }}
                            >
                              AI 辅助
                            </Button>
                          </Tooltip>
                        ) : null}
                      </div>
                      <Input.TextArea
                        v-model:value={formData.value.analysis_guidelines}
                        placeholder={
                          'Agent 级人格 / 能力边界 / 跨场景启发式（不确定怎么写就让 AI 助手帮你生成）。'
                        }
                        rows={8}
                        showCount
                        maxlength={2000}
                      />
                      <div style={s.fieldHint}>
                        <strong>Agent 人格 / 能力边界 / 跨场景启发式</strong>
                        。具体场景流程、阈值、报告结构属于运行时场景配置，不写这里。
                      </div>
                    </div>
                    <div
                      style={s.fieldGroup}
                      class={fieldFlashClass('domain_knowledge')}
                    >
                      <div style={s.fieldLabel}>
                        领域知识
                        {aiTouchedFields.value.has('domain_knowledge') ? (
                          <Tag
                            color='blue'
                            style={{ marginLeft: '6px', fontSize: '11px' }}
                          >
                            AI 已填充
                          </Tag>
                        ) : null}
                        {showFieldAiButton.value ? (
                          <Tooltip title='让 AI 帮我改领域知识'>
                            <Button
                              type='link'
                              size='small'
                              icon={<RobotOutlined />}
                              onClick={() =>
                                openHarnessFieldRefine('domain_knowledge')
                              }
                              style={{
                                padding: '0 4px',
                                marginLeft: '8px',
                                height: 'auto',
                                fontSize: '12px',
                              }}
                            >
                              AI 辅助
                            </Button>
                          </Tooltip>
                        ) : null}
                      </div>
                      <Input.TextArea
                        v-model:value={formData.value.domain_knowledge}
                        placeholder={
                          '跨场景复用的业务背景常识（不确定怎么写就让 AI 助手帮你生成，或直接贴一份飞书 wiki URL）。'
                        }
                        rows={8}
                        showCount
                        maxlength={2000}
                      />
                      <div style={s.fieldHint}>
                        <strong>跨场景复用的业务背景</strong>（业务术语 /
                        服务链路 / 全局约定 / 业务域定位）。
                      </div>
                    </div>
                  </div>

                  {/* ──── Section: 数据源 ──── */}
                  <div style={s.sectionCard}>
                    <div style={s.sectionHeader}>
                      <span
                        style={{
                          ...s.sectionIcon,
                          backgroundColor: 'rgba(59,130,246,0.1)',
                          color: '#3b82f6',
                        }}
                      >
                        <DatabaseOutlined />
                      </span>
                      <div>
                        <div style={s.sectionTitle}>Metrics</div>
                        <div style={s.sectionDesc}>
                          配置 Agent 可查询的数据库和监控指标
                        </div>
                      </div>
                    </div>

                    <div style={s.dsLayout}>
                      {/* ══ Left: Tree panel ══ */}
                      <div style={s.treePanel}>
                        <div style={s.treeHeader}>
                          <span>数据源</span>
                          <span
                            style={s.treeHeaderAdd}
                            onClick={startAddDs}
                            title='添加数据源'
                          >
                            <PlusOutlined style={{ fontSize: '12px' }} />
                          </span>
                        </div>
                        <div style={s.treeBody}>
                          {metricsSources.value.map((ds, idx) => {
                            const typeLabel =
                              DS_TYPES.find((t) => t.value === ds.type)
                                ?.label || ds.type;
                            const isExpanded = expandedDs.value.has(idx);
                            const isDsSelected =
                              activeDsIdx.value === idx &&
                              !activeTable.value &&
                              !addDs.active &&
                              !addTable.active;
                            return (
                              <div key={ds.name}>
                                {/* DS row */}
                                <div
                                  class='tree-ds-row'
                                  style={{
                                    ...s.treeDsRow,
                                    ...(isDsSelected ? s.treeRowSelected : {}),
                                  }}
                                  onClick={() => selectDs(idx)}
                                >
                                  <span
                                    style={{
                                      ...s.treeArrow,
                                      ...(isExpanded
                                        ? s.treeArrowExpanded
                                        : {}),
                                    }}
                                    onClick={(e: MouseEvent) =>
                                      toggleDsExpand(idx, e)
                                    }
                                  >
                                    ▶
                                  </span>
                                  <span style={s.treeDsIcon}>
                                    <DatabaseOutlined
                                      style={{
                                        fontSize: '10px',
                                        color: '#fff',
                                      }}
                                    />
                                  </span>
                                  <span style={s.treeDsName}>{ds.name}</span>
                                  <span style={s.treeDsType}>{typeLabel}</span>
                                  <span
                                    class='tree-action'
                                    style={s.treeAction}
                                    onClick={(e: MouseEvent) => {
                                      e.stopPropagation();
                                      startAddTable(idx);
                                    }}
                                    title='添加表'
                                  >
                                    <PlusOutlined
                                      style={{ fontSize: '10px' }}
                                    />
                                  </span>
                                  <span
                                    class='tree-action-del'
                                    style={s.treeActionDel}
                                    onClick={(e: MouseEvent) => {
                                      e.stopPropagation();
                                      removeDs(idx);
                                    }}
                                    title='移除数据源'
                                  >
                                    <DeleteOutlined
                                      style={{ fontSize: '10px' }}
                                    />
                                  </span>
                                </div>
                                {/* Table rows */}
                                {isExpanded &&
                                  (ds.tables || []).map((table, tIdx) => {
                                    const isTableSelected =
                                      activeDsIdx.value === idx &&
                                      activeTableIdx.value === tIdx &&
                                      !addDs.active &&
                                      !addTable.active;
                                    return (
                                      <div
                                        key={table.name}
                                        class='tree-table-row'
                                        style={{
                                          ...s.treeTableRow,
                                          ...(isTableSelected
                                            ? s.treeRowSelected
                                            : {}),
                                        }}
                                        onClick={() => selectTable(idx, tIdx)}
                                      >
                                        <span style={s.treeTableIcon} />
                                        <span style={s.treeTableName}>
                                          {table.name}
                                        </span>
                                        {table.columns.length > 0 && (
                                          <span style={s.treeTableCount}>
                                            {table.columns.length}
                                          </span>
                                        )}
                                        <span
                                          class='tree-action-del'
                                          style={s.treeActionDel}
                                          onClick={(e: MouseEvent) => {
                                            e.stopPropagation();
                                            activeDsIdx.value = idx;
                                            removeTable(tIdx);
                                          }}
                                          title='移除表'
                                        >
                                          <DeleteOutlined
                                            style={{ fontSize: '10px' }}
                                          />
                                        </span>
                                      </div>
                                    );
                                  })}
                              </div>
                            );
                          })}
                          {metricsSources.value.length === 0 &&
                            !addDs.active && (
                              <div style={s.treeEmpty} onClick={startAddDs}>
                                <PlusOutlined
                                  style={{ fontSize: '11px', color: '#52c41a' }}
                                />
                                <span>添加数据源</span>
                              </div>
                            )}
                        </div>
                      </div>

                      {/* ══ Right: Detail panel ══ */}
                      <div style={s.detailPanel}>
                        {/* Adding data source */}
                        {addDs.active ? (
                          <div>
                            <div style={s.detailTitle}>
                              <span
                                style={{
                                  ...s.treeDsIcon,
                                  width: '20px',
                                  height: '20px',
                                  fontSize: '12px',
                                }}
                              >
                                <PlusOutlined
                                  style={{ color: '#fff', fontSize: '11px' }}
                                />
                              </span>
                              <span>新增数据源</span>
                            </div>
                            <div style={s.detailForm}>
                              <div style={s.detailFormRow}>
                                <span style={s.detailFormLabel}>类型</span>
                                <Select
                                  placeholder='选择数据源类型'
                                  style={{ flex: '1' }}
                                  value={addDs.selectedType || undefined}
                                  onChange={(v: any) =>
                                    onDsTypeChange(String(v))
                                  }
                                  options={DS_TYPES.map((t) => ({
                                    value: t.value,
                                    label: t.label,
                                  }))}
                                />
                              </div>
                              {addDs.selectedType && (
                                <div style={s.detailFormRow}>
                                  <span style={s.detailFormLabel}>名称</span>
                                  {addDs.loadingSources ? (
                                    <div
                                      style={{
                                        display: 'flex',
                                        alignItems: 'center',
                                        gap: '6px',
                                        color: '#8c8c8c',
                                        fontSize: '13px',
                                      }}
                                    >
                                      <Spin size='small' /> 加载中…
                                    </div>
                                  ) : addDs.availableSources.length > 0 ? (
                                    <Select
                                      showSearch
                                      placeholder='搜索或选择数据源'
                                      style={{ flex: '1' }}
                                      value={
                                        addDs.selectedSourceName || undefined
                                      }
                                      onChange={(v: any) => {
                                        addDs.selectedSourceName = String(v);
                                      }}
                                      filterOption={(
                                        input: string,
                                        option: any,
                                      ) =>
                                        (option?.label || '')
                                          .toLowerCase()
                                          .includes(input.toLowerCase())
                                      }
                                      options={addDs.availableSources.map(
                                        (src) => ({
                                          value: src.name,
                                          label: src.name,
                                        }),
                                      )}
                                    />
                                  ) : (
                                    <span
                                      style={{
                                        color: '#8c8c8c',
                                        fontSize: '13px',
                                      }}
                                    >
                                      该类型暂无可用数据源
                                    </span>
                                  )}
                                </div>
                              )}
                              {addDs.selectedType && (
                                <div style={s.detailFormRow}>
                                  <span style={s.detailFormLabel}>描述</span>
                                  <Input
                                    placeholder='描述该数据源业务含义与用途'
                                    style={{ flex: '1' }}
                                    value={addDs.description}
                                    onChange={(e: any) => {
                                      addDs.description = e.target.value;
                                    }}
                                  />
                                </div>
                              )}
                              <div
                                style={{
                                  display: 'flex',
                                  gap: '8px',
                                  marginTop: '16px',
                                }}
                              >
                                <Button
                                  onClick={() => {
                                    addDs.active = false;
                                  }}
                                >
                                  取消
                                </Button>
                                <Button
                                  type='primary'
                                  disabled={!addDs.selectedSourceName}
                                  onClick={confirmAddDs}
                                >
                                  确认添加
                                </Button>
                              </div>
                            </div>
                          </div>
                        ) : addTable.active ? (
                          /* Adding table */
                          <div>
                            <div style={s.detailTitle}>
                              <span style={s.detailTableIcon} />
                              <span>添加表到 {activeDs.value?.name}</span>
                            </div>
                            <div style={s.detailForm}>
                              {/* InfluxDB: Retention Policy selector */}
                              {activeDs.value?.type === 'influxdb' && (
                                <div style={s.detailFormRow}>
                                  <span style={s.detailFormLabel}>RP</span>
                                  {addTable.loadingRps ? (
                                    <div
                                      style={{
                                        display: 'flex',
                                        alignItems: 'center',
                                        gap: '6px',
                                        color: '#8c8c8c',
                                        fontSize: '13px',
                                        flex: '1',
                                      }}
                                    >
                                      <Spin size='small' /> 加载 Retention
                                      Policy…
                                    </div>
                                  ) : addTable.availableRps.length > 0 ? (
                                    <Select
                                      placeholder='选择 Retention Policy'
                                      style={{ flex: '1' }}
                                      value={
                                        addTable.retentionPolicy || undefined
                                      }
                                      onChange={(v: any) => {
                                        addTable.retentionPolicy = String(v);
                                        if (addTable.tableName.trim())
                                          discoverColumnsForAddTable();
                                      }}
                                      options={addTable.availableRps.map(
                                        (rp) => ({
                                          value: rp.name,
                                          label: `${rp.name}${
                                            rp.is_default ? ' [默认]' : ''
                                          }`,
                                        }),
                                      )}
                                    />
                                  ) : (
                                    <span
                                      style={{
                                        color: '#8c8c8c',
                                        fontSize: '13px',
                                      }}
                                    >
                                      未发现 Retention Policy
                                    </span>
                                  )}
                                </div>
                              )}
                              {/* Database/namespace selector — ClickHouse uses
                                  "数据库", HBase uses "命名空间" (alert ``ns:table``
                                  is the same concept on the wire). Wording is
                                  driven by ``databaseLabelForType`` so we keep
                                  one code path. */}
                              {DATABASE_DISCOVERABLE_TYPES.has(
                                activeDs.value?.type || '',
                              ) && (
                                <div style={s.detailFormRow}>
                                  <span style={s.detailFormLabel}>
                                    {databaseLabelForType(
                                      activeDs.value?.type,
                                    )}
                                  </span>
                                  {addTable.loadingDbs ? (
                                    <div
                                      style={{
                                        display: 'flex',
                                        alignItems: 'center',
                                        gap: '6px',
                                        color: '#8c8c8c',
                                        fontSize: '13px',
                                        flex: '1',
                                      }}
                                    >
                                      <Spin size='small' /> {`正在查询${databaseLabelForType(
                                        activeDs.value?.type,
                                      )}列表…`}
                                    </div>
                                  ) : addTable.availableDbs.length > 0 ? (
                                    <Select
                                      showSearch
                                      placeholder={databasePlaceholderForType(
                                        activeDs.value?.type,
                                      )}
                                      style={{ flex: '1' }}
                                      value={addTable.database || undefined}
                                      onChange={(v: any) => {
                                        addTable.database = String(v);
                                        loadTablesForAddTable(
                                          activeDs.value!,
                                          addTable.database,
                                        );
                                      }}
                                      filterOption={(
                                        input: string,
                                        option: any,
                                      ) =>
                                        (option?.label || '')
                                          .toLowerCase()
                                          .includes(input.toLowerCase())
                                      }
                                      options={addTable.availableDbs.map(
                                        (name) => ({
                                          value: name,
                                          label: name,
                                        }),
                                      )}
                                    />
                                  ) : (
                                    <Input
                                      placeholder={`输入${databaseLabelForType(
                                        activeDs.value?.type,
                                      )}名称`}
                                      style={{ flex: '1' }}
                                      value={addTable.database}
                                      onChange={(e: any) => {
                                        addTable.database = e.target.value;
                                      }}
                                      onBlur={() => {
                                        if (addTable.database.trim()) {
                                          loadTablesForAddTable(
                                            activeDs.value!,
                                            addTable.database.trim(),
                                          );
                                        }
                                      }}
                                    />
                                  )}
                                </div>
                              )}
                              <div style={s.detailFormRow}>
                                <span style={s.detailFormLabel}>表名</span>
                                {addTable.loadingTables ? (
                                  <div
                                    style={{
                                      display: 'flex',
                                      alignItems: 'center',
                                      gap: '6px',
                                      color: '#8c8c8c',
                                      fontSize: '13px',
                                      flex: '1',
                                    }}
                                  >
                                    <Spin size='small' /> 正在查询可用表…
                                  </div>
                                ) : addTable.availableTables.length > 0 ? (
                                  <Select
                                    showSearch
                                    placeholder={tableSelectPlaceholderForType(
                                      activeDs.value?.type,
                                    )}
                                    style={{ flex: '1' }}
                                    value={addTable.tableName || undefined}
                                    onChange={(v: any) => {
                                      onAddTableNameChange(String(v));
                                      discoverColumnsForAddTable();
                                    }}
                                    filterOption={(
                                      input: string,
                                      option: any,
                                    ) =>
                                      (option?.label || '')
                                        .toLowerCase()
                                        .includes(input.toLowerCase())
                                    }
                                    options={addTable.availableTables.map(
                                      (name) => ({ value: name, label: name }),
                                    )}
                                  />
                                ) : (
                                  <Input
                                    placeholder={tablePlaceholderForType(
                                      activeDs.value?.type,
                                    )}
                                    style={{ flex: '1' }}
                                    value={addTable.tableName}
                                    onChange={(e: any) =>
                                      onAddTableNameChange(e.target.value)
                                    }
                                    onBlur={() => discoverColumnsForAddTable()}
                                  />
                                )}
                              </div>
                              <div style={s.detailFormRow}>
                                <span style={s.detailFormLabel}>描述</span>
                                <Input
                                  placeholder={tableDescriptionPlaceholderForType(
                                    activeDs.value?.type,
                                  )}
                                  style={{ flex: '1' }}
                                  value={addTable.description}
                                  onChange={(e: any) => {
                                    addTable.description = e.target.value;
                                  }}
                                />
                              </div>
                            </div>
                            {/* Fields section — hidden for engines without
                                column-level metadata (Redis, HBase). See
                                ``HIDES_COLUMN_EDITOR_TYPES``. */}
                            {!hidesColumnEditor(activeDs.value?.type) && addTable.tableName.trim() && (
                              <div>
                                <div style={s.fieldActions}>
                                  <span style={s.fieldCount}>
                                    {addTable.discoveringCols
                                      ? '正在发现字段…'
                                      : addTable.columns.length > 0
                                      ? `共 ${addTable.columns.length} 个字段`
                                      : '暂无字段'}
                                  </span>
                                  <span style={{ flex: '1' }} />
                                  {COLUMN_DISCOVERABLE_TYPES.has(
                                    activeDs.value!.type,
                                  ) && (
                                    <Button
                                      size='small'
                                      loading={
                                        colSelectModal.loading &&
                                        colSelectModal.target === 'addTable'
                                      }
                                      onClick={() =>
                                        openDiscoverModal('addTable')
                                      }
                                    >
                                      <SearchOutlined />
                                      自动发现
                                    </Button>
                                  )}
                                  <Button
                                    size='small'
                                    onClick={() =>
                                      addTable.columns.push({
                                        name: '',
                                        type: '',
                                        description: '',
                                      })
                                    }
                                  >
                                    <PlusOutlined /> 手动添加
                                  </Button>
                                </div>
                                {addTable.discoveringCols ? (
                                  <div
                                    style={{
                                      padding: '20px 0',
                                      textAlign: 'center',
                                      color: '#8c8c8c',
                                    }}
                                  >
                                    <Spin size='small' />{' '}
                                    <span style={{ marginLeft: '8px' }}>
                                      加载字段中…
                                    </span>
                                  </div>
                                ) : addTable.columns.length > 0 ? (
                                  <div style={s.colGrid}>
                                    <div style={s.colGridHeader}>
                                      <span style={s.colCellName}>字段名</span>
                                      <span style={s.colCellType}>类型</span>
                                      <span style={s.colCellDesc}>说明</span>
                                      <span style={s.colCellAction} />
                                    </div>
                                    {addTable.columns.map((col, cIdx) => (
                                      <div key={cIdx} style={s.colRow}>
                                        <Tooltip title={col.name || undefined}>
                                          <div
                                            class='config-ds-col-name-wrap'
                                            style={{
                                              ...s.colCellName,
                                              padding: 0,
                                            }}
                                          >
                                            <Input
                                              value={col.name}
                                              placeholder='字段名'
                                              size='small'
                                              bordered={false}
                                              style={{
                                                width: '100%',
                                                border: 'none',
                                                padding: '4px 12px',
                                                fontFamily:
                                                  s.colCellNameVal.fontFamily,
                                                fontSize: '12px',
                                                fontWeight: '500',
                                              }}
                                              onChange={(e: any) => {
                                                col.name = e.target.value;
                                              }}
                                            />
                                          </div>
                                        </Tooltip>
                                        <Tooltip title={col.type || undefined}>
                                          <div
                                            class='config-ds-col-type-wrap'
                                            style={{
                                              ...s.colCellType,
                                              padding: 0,
                                            }}
                                          >
                                            <Input
                                              value={col.type}
                                              placeholder='类型'
                                              size='small'
                                              bordered={false}
                                              style={{
                                                width: '100%',
                                                border: 'none',
                                                padding: '4px 8px',
                                                fontSize: '12px',
                                              }}
                                              onChange={(e: any) => {
                                                col.type = e.target.value;
                                              }}
                                            />
                                          </div>
                                        </Tooltip>
                                        <Input
                                          value={col.description}
                                          placeholder='说明（可选）'
                                          size='small'
                                          style={{
                                            ...s.colCellDesc,
                                            border: 'none',
                                            background: 'transparent',
                                            padding: '4px 8px',
                                          }}
                                          onChange={(e: any) => {
                                            col.description = e.target.value;
                                          }}
                                        />
                                        <Button
                                          type='text'
                                          size='small'
                                          danger
                                          onClick={() =>
                                            addTable.columns.splice(cIdx, 1)
                                          }
                                          style={{
                                            ...s.colCellAction,
                                            padding: '0',
                                          }}
                                        >
                                          <DeleteOutlined
                                            style={{ fontSize: '12px' }}
                                          />
                                        </Button>
                                      </div>
                                    ))}
                                  </div>
                                ) : null}
                              </div>
                            )}
                            <div
                              style={{
                                display: 'flex',
                                gap: '8px',
                                marginTop: '16px',
                              }}
                            >
                              <Button
                                onClick={() => {
                                  addTable.active = false;
                                }}
                              >
                                取消
                              </Button>
                              <Button
                                type='primary'
                                disabled={
                                  !addTable.tableName.trim() ||
                                  (activeDs.value?.type === 'influxdb' &&
                                    !addTable.retentionPolicy) ||
                                  (DATABASE_DISCOVERABLE_TYPES.has(
                                    activeDs.value?.type || '',
                                  ) &&
                                    !addTable.database)
                                }
                                onClick={confirmAddTable}
                              >
                                确认添加
                              </Button>
                            </div>
                          </div>
                        ) : activeTable.value ? (
                          /* Table detail */
                          <div>
                            <div style={s.detailTitle}>
                              <span style={s.detailTableIcon} />
                              <span style={{ fontWeight: '600' }}>
                                {activeTable.value.name}
                              </span>
                              <span style={s.detailBreadcrumb}>
                                ← {activeDs.value?.name}
                              </span>
                            </div>
                            <div style={s.detailForm}>
                              <div style={s.detailFormRow}>
                                <span style={s.detailFormLabel}>描述</span>
                                <Input
                                  value={activeTable.value.description}
                                  placeholder={tableDescriptionPlaceholderForType(
                                    activeDs.value?.type,
                                  )}
                                  style={{ flex: '1' }}
                                  onChange={(e: any) => {
                                    activeTable.value!.description =
                                      e.target.value;
                                  }}
                                />
                              </div>
                              {activeDs.value?.type === 'influxdb' && (
                                <div style={s.detailFormRow}>
                                  <span style={s.detailFormLabel}>RP</span>
                                  <span
                                    style={{
                                      fontSize: '13px',
                                      color: activeTable.value.retention_policy
                                        ? '#262626'
                                        : '#bfbfbf',
                                    }}
                                  >
                                    {activeTable.value.retention_policy ||
                                      '未设置'}
                                  </span>
                                </div>
                              )}
                              {DATABASE_DISCOVERABLE_TYPES.has(
                                activeDs.value?.type || '',
                              ) && (
                                <div style={s.detailFormRow}>
                                  <span style={s.detailFormLabel}>
                                    {databaseLabelForType(
                                      activeDs.value?.type,
                                    )}
                                  </span>
                                  <span
                                    style={{
                                      fontSize: '13px',
                                      color: activeTable.value.database
                                        ? '#262626'
                                        : '#bfbfbf',
                                    }}
                                  >
                                    {activeTable.value.database || '未设置'}
                                  </span>
                                </div>
                              )}
                            </div>
                            {/* Field action bar — hidden for engines without
                                column-level metadata (Redis, HBase). */}
                            {!hidesColumnEditor(activeDs.value?.type) && (
                              <>
                                <div style={s.fieldActions}>
                                  <span style={s.fieldCount}>
                                    {activeTable.value.columns.length > 0
                                      ? `共 ${activeTable.value.columns.length} 个字段`
                                      : '暂无字段'}
                                  </span>
                                  <span style={{ flex: '1' }} />
                                  {COLUMN_DISCOVERABLE_TYPES.has(
                                    activeDs.value!.type,
                                  ) && (
                                    <Button
                                      size='small'
                                      loading={
                                        colSelectModal.loading &&
                                        colSelectModal.target === 'table'
                                      }
                                      onClick={() => openDiscoverModal('table')}
                                    >
                                      <SearchOutlined />
                                      自动发现
                                    </Button>
                                  )}
                                  <Button size='small' onClick={addColumn}>
                                    <PlusOutlined /> 手动添加
                                  </Button>
                                </div>
                                {renderColumnGrid()}
                              </>
                            )}
                          </div>
                        ) : activeDs.value ? (
                          /* DS detail (no table selected) */
                          <div>
                            <div style={s.detailTitle}>
                              <span
                                style={{
                                  ...s.treeDsIcon,
                                  width: '20px',
                                  height: '20px',
                                  fontSize: '12px',
                                }}
                              >
                                <DatabaseOutlined
                                  style={{ color: '#fff', fontSize: '11px' }}
                                />
                              </span>
                              <span style={{ fontWeight: '600' }}>
                                {activeDs.value.name}
                              </span>
                              <span style={s.detailBreadcrumb}>
                                {DS_TYPES.find(
                                  (t) => t.value === activeDs.value!.type,
                                )?.label || activeDs.value.type}
                              </span>
                            </div>
                            <div style={s.detailForm}>
                              <div style={s.detailFormRow}>
                                <span style={s.detailFormLabel}>描述</span>
                                <Input
                                  value={activeDs.value.description}
                                  placeholder='描述该数据源包含的数据（可选）'
                                  style={{ flex: '1' }}
                                  onChange={(e: any) => {
                                    activeDs.value!.description =
                                      e.target.value;
                                  }}
                                />
                              </div>
                            </div>
                            <div style={s.detailHint}>
                              选择左侧的表查看字段，或点击{' '}
                              <PlusOutlined style={{ fontSize: '10px' }} />{' '}
                              添加表
                            </div>
                          </div>
                        ) : (
                          /* Empty */
                          <div style={s.detailEmpty}>
                            <DatabaseOutlined
                              style={{ fontSize: '32px', color: '#e0e0e0' }}
                            />
                            <div>
                              点击左侧{' '}
                              <span
                                style={{ color: '#52c41a', fontWeight: '500' }}
                              >
                                +
                              </span>{' '}
                              添加第一个数据源
                            </div>
                          </div>
                        )}
                      </div>
                    </div>
                  </div>

                  {/* ──── Section: MCP 服务 ──── */}
                  <div style={s.sectionCard}>
                    <div style={s.sectionHeader}>
                      <span
                        style={{
                          ...s.sectionIcon,
                          backgroundColor: 'rgba(0,206,201,0.1)',
                          color: '#00cec9',
                        }}
                      >
                        <CloudServerOutlined />
                      </span>
                      <div>
                        <div style={s.sectionTitle}>MCP 服务</div>
                        <div style={s.sectionDesc}>
                          扩展 Agent 的工具调用能力
                        </div>
                      </div>
                      <div
                        style={{
                          marginLeft: 'auto',
                          display: 'flex',
                          gap: '8px',
                        }}
                      >
                        <Button size='small' onClick={() => openMcpModal()}>
                          <PlusOutlined />
                          从列表选择
                        </Button>
                        <Button size='small' onClick={openMcpModalManual}>
                          手动填写
                        </Button>
                      </div>
                    </div>
                    <div style={s.capabilityGrid}>
                      {/* 内置 MCP（只读） */}
                      {builtinMcps.value.map((b) => (
                        <Tooltip
                          key={`builtin-${b.name}`}
                          title='系统内置，无需配置'
                        >
                          <div
                            style={{
                              ...s.capabilityCard,
                              flexWrap: 'wrap',
                              gap: '10px',
                              padding: '14px 16px',
                              border: '1px dashed #d9d9d9',
                              borderRadius: '8px',
                              backgroundColor: '#fafafa',
                              cursor: 'default',
                              opacity: b.enabled ? 1 : 0.55,
                            }}
                          >
                            <div
                              style={{
                                ...s.capabilityIcon,
                                backgroundColor: 'rgba(0,206,201,0.08)',
                                color: '#00cec9',
                                width: '36px',
                                height: '36px',
                                fontSize: '16px',
                              }}
                            >
                              <LockOutlined />
                            </div>
                            <div
                              style={{
                                ...s.capabilityInfo,
                                flex: '1',
                                minWidth: 0,
                              }}
                            >
                              <div style={s.capabilityLabel}>{b.name}</div>
                              <div
                                style={{
                                  ...s.capabilityValue,
                                  marginTop: '2px',
                                  display: '-webkit-box',
                                  WebkitLineClamp: 2,
                                  WebkitBoxOrient: 'vertical',
                                  overflow: 'hidden',
                                }}
                              >
                                {b.description}
                              </div>
                            </div>
                            <span
                              style={{
                                ...s.capabilityBadge,
                                backgroundColor: b.enabled
                                  ? 'rgba(82,196,26,0.1)'
                                  : 'rgba(0,0,0,0.04)',
                                color: b.enabled ? '#52c41a' : '#8c8c8c',
                                fontSize: '11px',
                              }}
                            >
                              {b.enabled ? '内置' : '未启用'}
                            </span>
                          </div>
                        </Tooltip>
                      ))}
                      {/* 用户自定义 MCP */}
                      {mcpServers.value.map((srv: any, i: number) => {
                        const disabledInfo = srv?.name
                          ? disabledMcpMap.value.get(srv.name)
                          : undefined;
                        const isDisabled = !!disabledInfo;
                        // 使用 name 作 key，未命名的兜底到 mcp-${i}。
                        // 避免 removeMcpServer 删中间项后，后续 MCP 因 index 变动触发不必要的 DOM 重建。
                        const itemKey: string = srv?.name || `mcp-${i}`;
                        const card = (
                          <div
                            key={itemKey}
                            style={{
                              ...s.capabilityCard,
                              cursor: 'pointer',
                              flexWrap: 'wrap',
                              gap: '10px',
                              padding: '14px 16px',
                              border: isDisabled
                                ? '1px solid var(--color-red, #ff4d4f)'
                                : '1px solid var(--color-border)',
                              borderRadius: '8px',
                              backgroundColor: isDisabled
                                ? 'rgba(255, 77, 79, 0.04)'
                                : 'var(--color-white)',
                            }}
                            onClick={() => openMcpModal(i)}
                          >
                            <div
                              style={{
                                ...s.capabilityIcon,
                                backgroundColor: isDisabled
                                  ? 'rgba(255, 77, 79, 0.12)'
                                  : 'rgba(0,206,201,0.12)',
                                color: isDisabled
                                  ? 'var(--color-red, #ff4d4f)'
                                  : 'var(--color-teal)',
                                width: '36px',
                                height: '36px',
                                fontSize: '16px',
                              }}
                            >
                              <CloudServerOutlined />
                            </div>
                            <div
                              style={{
                                ...s.capabilityInfo,
                                flex: '1',
                                minWidth: 0,
                              }}
                              onClick={(e: MouseEvent) => {
                                e.stopPropagation();
                                openMcpModal(i);
                              }}
                            >
                              <div
                                style={{
                                  ...s.capabilityLabel,
                                  display: 'flex',
                                  alignItems: 'center',
                                  gap: '8px',
                                  flexWrap: 'wrap',
                                }}
                              >
                                <span>{srv.name || `MCP ${i + 1}`}</span>
                                {isDisabled && (
                                  <span
                                    style={{
                                      display: 'inline-flex',
                                      alignItems: 'center',
                                      gap: '4px',
                                      padding: '2px 8px',
                                      borderRadius: '4px',
                                      backgroundColor: 'rgba(255, 77, 79, 0.1)',
                                      color: 'var(--color-red, #ff4d4f)',
                                      fontSize: '11px',
                                      fontWeight: '500',
                                      lineHeight: 1.4,
                                    }}
                                  >
                                    已屏蔽 · 与内置工具重复
                                  </span>
                                )}
                              </div>
                              {srv.description ? (
                                <div
                                  style={{
                                    ...s.capabilityValue,
                                    marginTop: '2px',
                                    display: '-webkit-box',
                                    WebkitLineClamp: 2,
                                    WebkitBoxOrient: 'vertical',
                                    overflow: 'hidden',
                                  }}
                                >
                                  {srv.description}
                                </div>
                              ) : (
                                <div style={s.capabilityValue}>
                                  {srv.type || 'sse'}
                                </div>
                              )}
                            </div>
                            <span
                              style={{
                                ...s.capabilityBadge,
                                backgroundColor: 'rgba(0,206,201,0.1)',
                                color: 'var(--color-teal)',
                                fontSize: '11px',
                              }}
                              onClick={(e: MouseEvent) => {
                                e.stopPropagation();
                                openMcpModal(i);
                              }}
                            >
                              {srv.type || 'sse'}
                            </span>
                            <Button
                              type='text'
                              size='small'
                              danger
                              onClick={(e: MouseEvent) => {
                                e.stopPropagation();
                                removeMcpServer(i);
                              }}
                              style={{ flexShrink: 0, padding: '4px' }}
                            >
                              <DeleteOutlined style={{ fontSize: '12px' }} />
                            </Button>
                          </div>
                        );
                        if (!isDisabled) return card;
                        return (
                          <Tooltip
                            key={itemKey}
                            placement='top'
                            mouseEnterDelay={0.1}
                            overlayStyle={{ maxWidth: '360px' }}
                            title={
                              <div
                                style={{
                                  whiteSpace: 'pre-wrap',
                                  lineHeight: 1.5,
                                }}
                              >
                                <div
                                  style={{
                                    fontWeight: '600',
                                    marginBottom: '4px',
                                  }}
                                >
                                  该 MCP 已屏蔽
                                </div>
                                <div>
                                  {truncateReason(
                                    disabledInfo?.disabled_reason,
                                  ) || '该 MCP 的功能已由平台内置工具覆盖。'}
                                </div>
                                <div
                                  style={{
                                    marginTop: '8px',
                                    paddingTop: '8px',
                                    borderTop:
                                      '1px solid rgba(255,255,255,0.2)',
                                    fontWeight: '500',
                                  }}
                                >
                                  建议删除该 MCP，使用平台内置工具替代。
                                </div>
                              </div>
                            }
                          >
                            {card}
                          </Tooltip>
                        );
                      })}
                      {mcpServers.value.length === 0 &&
                        builtinMcps.value.length === 0 && (
                          <div
                            style={{
                              ...s.capabilityCard,
                              justifyContent: 'center',
                              color: '#8c8c8c',
                              padding: '32px 24px',
                              cursor: 'pointer',
                            }}
                            onClick={() => openMcpModal()}
                          >
                            <CloudServerOutlined
                              style={{ fontSize: '20px', opacity: '0.3' }}
                            />
                            <span>暂未配置 MCP 服务，点击添加</span>
                          </div>
                        )}
                    </div>
                  </div>

                  {/* ──── Section: 外部 Skills（紧跟 MCP，对称布局） ──── */}
                  <div style={s.sectionCard} data-field='external_skills'>
                    <div style={s.sectionHeader}>
                      <span
                        style={{
                          ...s.sectionIcon,
                          backgroundColor: 'rgba(0,206,201,0.1)',
                          color: '#00cec9',
                        }}
                      >
                        <BookOutlined />
                      </span>
                      <div>
                        <div style={s.sectionTitle}>External Skills</div>
                        <div style={s.sectionDesc}>
                          上游变更不自动同步，仅在你点「刷新」时才走一次校验并升版。
                        </div>
                      </div>
                      <div
                        style={{
                          marginLeft: 'auto',
                          display: 'flex',
                          gap: '8px',
                        }}
                      >
                        <Tag color='default' style={{ marginRight: '4px' }}>
                          {externalSkills.value.length} / 10
                        </Tag>
                        <Button size='small' onClick={openSkillAddModal}>
                          <PlusOutlined />
                          从列表选择
                        </Button>
                      </div>
                    </div>
                    <div style={s.capabilityGrid}>
                      {externalSkills.value.map((skill, i) => {
                        const status = skill.verification_status || 'verified';
                        const isVerifying = status === 'verifying';
                        const isRejected = status === 'rejected';
                        // 依赖 MCP 徽章数据：优先用后端 LLM 写入的 mcp_resolved/mcp_missing；
                        // 回退到前端按 name 前缀匹配的 skillMatchInfo（用于历史数据 / 未校验状态）。
                        const resolved = Array.isArray(skill.mcp_resolved)
                          ? skill.mcp_resolved
                          : [];
                        const missingFromLlm = Array.isArray(skill.mcp_missing)
                          ? skill.mcp_missing
                          : [];
                        const hasLlmResolution =
                          resolved.length + missingFromLlm.length > 0;
                        const fallback = skillMatchInfo(skill.mcp_tools);
                        const matchedCount = hasLlmResolution
                          ? resolved.length
                          : fallback.matched;
                        const matchedTotal = hasLlmResolution
                          ? resolved.length + missingFromLlm.length
                          : fallback.total;
                        const matchedMissing = hasLlmResolution
                          ? missingFromLlm
                          : fallback.missing;
                        const isWarning =
                          matchedTotal > 0 && matchedCount < matchedTotal;
                        // 卡片整体强警示：rejected > mcp missing > verifying（视觉差异化）
                        const cardBorder = isRejected
                          ? '1px solid rgba(245, 34, 45, 0.45)'
                          : isWarning
                          ? '1px solid rgba(250, 173, 20, 0.45)'
                          : isVerifying
                          ? '1px dashed rgba(140, 140, 140, 0.55)'
                          : '1px solid var(--color-border)';
                        const cardBg = isRejected
                          ? 'rgba(245, 34, 45, 0.04)'
                          : isWarning
                          ? 'rgba(250, 173, 20, 0.04)'
                          : 'var(--color-white)';
                        const isRefreshing = refreshingSkillIds.value.has(
                          skill.item_id,
                        );
                        const resolvedTooltipTitle = resolved.length
                          ? resolved
                              .map((r: any) => `${r.tool} ← ${r.server}`)
                              .join('\n')
                          : '';
                        const dependencyTooltip = (() => {
                          if (matchedTotal === 0) return '';
                          if (isWarning) {
                            const head = `依赖 MCP 缺失：${matchedMissing.join(
                              '、',
                            )}`;
                            return resolvedTooltipTitle
                              ? `${head}\n\n已匹配：\n${resolvedTooltipTitle}`
                              : head;
                          }
                          return resolvedTooltipTitle
                            ? `依赖的 ${matchedTotal} 个 MCP 已全部就绪\n${resolvedTooltipTitle}`
                            : `依赖的 ${matchedTotal} 个 MCP 已全部就绪`;
                        })();
                        return (
                          <div
                            key={skill.item_id}
                            class='external-skill-card'
                            role='button'
                            tabindex={0}
                            title='点击查看 SKILL.md 详情'
                            onClick={() => openSkillDetailModal(skill)}
                            onKeydown={(e: KeyboardEvent) => {
                              if (e.key === 'Enter' || e.key === ' ') {
                                e.preventDefault();
                                openSkillDetailModal(skill);
                              }
                            }}
                            style={{
                              ...s.capabilityCard,
                              flexWrap: 'wrap',
                              gap: '10px',
                              padding: '14px 16px',
                              border: cardBorder,
                              borderRadius: '8px',
                              backgroundColor: cardBg,
                              cursor: 'pointer',
                              transition: 'box-shadow .15s, border-color .15s',
                              opacity: isVerifying ? 0.85 : 1,
                            }}
                          >
                            <div
                              style={{
                                ...s.capabilityIcon,
                                backgroundColor: 'rgba(0,206,201,0.12)',
                                color: '#00cec9',
                                width: '36px',
                                height: '36px',
                                fontSize: '16px',
                              }}
                            >
                              <BookOutlined />
                            </div>
                            <div
                              style={{
                                ...s.capabilityInfo,
                                flex: '1',
                                minWidth: 0,
                              }}
                            >
                              <div
                                style={{
                                  ...s.capabilityLabel,
                                  display: 'flex',
                                  alignItems: 'center',
                                  gap: '8px',
                                  flexWrap: 'wrap',
                                }}
                              >
                                <span>{skill.name || skill.item_id}</span>
                                {isVerifying ? (
                                  <Tooltip title='LLM 正在后台校验该 skill 的内容安全 & MCP 依赖；保存后可稍后刷新页面查看'>
                                    <span
                                      style={{
                                        display: 'inline-flex',
                                        alignItems: 'center',
                                        gap: '4px',
                                        padding: '2px 8px',
                                        borderRadius: '4px',
                                        backgroundColor:
                                          'rgba(140, 140, 140, 0.12)',
                                        color: '#595959',
                                        fontSize: '11px',
                                        fontWeight: '500',
                                      }}
                                    >
                                      校验中
                                    </span>
                                  </Tooltip>
                                ) : null}
                                {isRejected ? (
                                  <Tooltip title='该 skill 未通过自动校验，已暂停对当前 agent 生效，点击卡片查看详情。'>
                                    <span
                                      style={{
                                        display: 'inline-flex',
                                        alignItems: 'center',
                                        gap: '4px',
                                        padding: '2px 8px',
                                        borderRadius: '4px',
                                        backgroundColor:
                                          'rgba(245, 34, 45, 0.12)',
                                        color: '#cf1322',
                                        fontSize: '11px',
                                        fontWeight: '500',
                                      }}
                                    >
                                      <WarningOutlined />
                                      已屏蔽
                                    </span>
                                  </Tooltip>
                                ) : null}
                                {!isVerifying && !isRejected ? (
                                  <Tooltip title='LLM 校验已通过，已对当前 agent 生效'>
                                    <span
                                      style={{
                                        display: 'inline-flex',
                                        alignItems: 'center',
                                        gap: '4px',
                                        padding: '2px 8px',
                                        borderRadius: '4px',
                                        backgroundColor:
                                          'rgba(82, 196, 26, 0.12)',
                                        color: '#389e0d',
                                        fontSize: '11px',
                                        fontWeight: '500',
                                      }}
                                    >
                                      生效中
                                    </span>
                                  </Tooltip>
                                ) : null}
                                {matchedTotal > 0 ? (
                                  <Tooltip
                                    title={
                                      <div
                                        style={{ whiteSpace: 'pre-wrap' }}
                                      >
                                        {dependencyTooltip}
                                      </div>
                                    }
                                  >
                                    <span
                                      style={{
                                        display: 'inline-flex',
                                        alignItems: 'center',
                                        gap: '4px',
                                        padding: '2px 8px',
                                        borderRadius: '4px',
                                        backgroundColor: isWarning
                                          ? 'rgba(250, 173, 20, 0.12)'
                                          : 'rgba(82,196,26,0.1)',
                                        color: isWarning
                                          ? '#d48806'
                                          : '#52c41a',
                                        fontSize: '11px',
                                        fontWeight: '500',
                                      }}
                                    >
                                      {isWarning && <WarningOutlined />}
                                      {matchedCount}/{matchedTotal} 依赖 MCP
                                    </span>
                                  </Tooltip>
                                ) : null}
                                <Tooltip
                                  title={`commit_sha: ${skill.commit_sha}`}
                                >
                                  <span
                                    style={{
                                      fontFamily:
                                        "'SF Mono', 'Fira Code', 'Consolas', monospace",
                                      fontSize: '11px',
                                      color: '#8c8c8c',
                                    }}
                                  >
                                    sha {(skill.commit_sha || '').slice(0, 7) || '—'}
                                  </span>
                                </Tooltip>
                              </div>
                              {skill.description ? (
                                <div
                                  style={{
                                    ...s.capabilityValue,
                                    marginTop: '2px',
                                    display: '-webkit-box',
                                    WebkitLineClamp: 2,
                                    WebkitBoxOrient: 'vertical',
                                    overflow: 'hidden',
                                  }}
                                >
                                  {skill.description}
                                </div>
                              ) : null}
                            </div>
                            <Tooltip title='重新拉取 ai-hub 上的最新版本并升版'>
                              <Button
                                type='text'
                                size='small'
                                loading={isRefreshing}
                                onClick={(e: MouseEvent) => {
                                  e.stopPropagation();
                                  refreshExternalSkill(i);
                                }}
                                style={{ flexShrink: 0, padding: '4px' }}
                              >
                                <ReloadOutlined style={{ fontSize: '12px' }} />
                              </Button>
                            </Tooltip>
                            <Button
                              type='text'
                              size='small'
                              danger
                              onClick={(e: MouseEvent) => {
                                e.stopPropagation();
                                removeExternalSkill(i);
                              }}
                              style={{ flexShrink: 0, padding: '4px' }}
                            >
                              <DeleteOutlined style={{ fontSize: '12px' }} />
                            </Button>
                          </div>
                        );
                      })}
                      {externalSkills.value.length === 0 && (
                        <div
                          style={{
                            ...s.capabilityCard,
                            justifyContent: 'center',
                            color: '#8c8c8c',
                            padding: '32px 24px',
                            cursor: 'pointer',
                          }}
                          onClick={openSkillAddModal}
                        >
                          <BookOutlined
                            style={{ fontSize: '20px', opacity: '0.3' }}
                          />
                          <span>暂未配置外部 Skill，点击从 ai-hub 添加</span>
                        </div>
                      )}
                    </div>
                  </div>

                  {/* ──── Section: 企业微信机器人（对齐 External Skills 风格） ──── */}
                  <div style={s.sectionCard} data-field='wechat_bot_bindings'>
                    <div style={s.sectionHeader}>
                      <span
                        style={{
                          ...s.sectionIcon,
                          backgroundColor: 'rgba(24, 144, 255, 0.1)',
                          color: '#1890ff',
                        }}
                      >
                        <MessageOutlined />
                      </span>
                      <div>
                        <div style={s.sectionTitle}>企业微信机器人</div>
                        <div style={s.sectionDesc}>
                          绑定企业微信机器人接收消息路由到该 agent（每个 agent 最多绑定 1 个）
                        </div>
                      </div>
                      <div
                        style={{
                          marginLeft: 'auto',
                          display: 'flex',
                          gap: '8px',
                        }}
                      >
                        <Tag color='default' style={{ marginRight: '4px' }}>
                          {wechatBindings.value.length} / 1
                        </Tag>
                        {isEdit.value && wechatBindings.value.length === 0 ? (
                          <Button
                            size='small'
                            onClick={openWechatBindModal}
                            disabled={
                              loadingWechatBindings.value ||
                              submittingWechatBinding.value
                            }
                          >
                            <PlusOutlined />
                            绑定
                          </Button>
                        ) : null}
                      </div>
                    </div>
                    {!isEdit.value ? (
                      <div
                        style={{
                          ...s.capabilityCard,
                          justifyContent: 'center',
                          color: '#8c8c8c',
                          padding: '32px 24px',
                          cursor: 'default',
                        }}
                      >
                        <MessageOutlined
                          style={{ fontSize: '20px', opacity: 0.3 }}
                        />
                        {renderWechatBotBindingHint()}
                      </div>
                    ) : wechatListUnavailable.value ? (
                      <div
                        style={{
                          ...s.capabilityCard,
                          justifyContent: 'center',
                          color: '#d48806',
                          padding: '20px 24px',
                          cursor: 'default',
                          border: '1px dashed rgba(250, 173, 20, 0.45)',
                          backgroundColor: 'rgba(250, 173, 20, 0.04)',
                        }}
                      >
                        <WarningOutlined style={{ fontSize: '16px' }} />
                        <span>
                          企业微信绑定服务暂不可用；若刚刚部署，可稍后刷新页面重试
                        </span>
                      </div>
                    ) : (
                      <div style={s.capabilityGrid}>
                        {wechatBindings.value.map((b) => (
                          <div
                            key={b.id ?? b.botCode}
                            style={{
                              ...s.capabilityCard,
                              flexWrap: 'wrap',
                              gap: '10px',
                              padding: '14px 16px',
                              border: '1px solid var(--color-border)',
                              borderRadius: '8px',
                              backgroundColor: 'var(--color-white)',
                              cursor: 'default',
                            }}
                          >
                            <div
                              style={{
                                ...s.capabilityIcon,
                                backgroundColor: 'rgba(24, 144, 255, 0.12)',
                                color: '#1890ff',
                                width: '36px',
                                height: '36px',
                                fontSize: '16px',
                              }}
                            >
                              <MessageOutlined />
                            </div>
                            <div
                              style={{
                                ...s.capabilityInfo,
                                flex: '1',
                                minWidth: 0,
                              }}
                            >
                              <div
                                style={{
                                  ...s.capabilityLabel,
                                  display: 'flex',
                                  alignItems: 'center',
                                  gap: '8px',
                                  flexWrap: 'wrap',
                                }}
                              >
                                <span>企业微信机器人</span>
                                <span
                                  style={{
                                    display: 'inline-flex',
                                    alignItems: 'center',
                                    gap: '4px',
                                    padding: '2px 8px',
                                    borderRadius: '4px',
                                    backgroundColor:
                                      'rgba(82, 196, 26, 0.12)',
                                    color: '#389e0d',
                                    fontSize: '11px',
                                    fontWeight: '500',
                                  }}
                                >
                                  已绑定
                                </span>
                              </div>
                              {(b.applicant || b.timeCreated) && (
                                <div
                                  style={{
                                    ...s.capabilityValue,
                                    marginTop: '2px',
                                    color: '#8c8c8c',
                                    fontSize: '12px',
                                  }}
                                >
                                  {b.applicant ? `绑定人：${b.applicant}` : ''}
                                  {b.applicant && b.timeCreated ? ' · ' : ''}
                                  {b.timeCreated
                                    ? `绑定于 ${new Date(b.timeCreated).toLocaleString('zh-CN', { hour12: false })}`
                                    : ''}
                                </div>
                              )}
                            </div>
                            <Tooltip title='解绑并删除已保存的机器人凭证'>
                              <Button
                                type='text'
                                size='small'
                                danger
                                onClick={() =>
                                  removeWechatBinding(
                                    formData.value.agent_name,
                                    b.botCode,
                                  )
                                }
                                style={{ flexShrink: 0, padding: '4px' }}
                              >
                                <DeleteOutlined
                                  style={{ fontSize: '12px' }}
                                />
                              </Button>
                            </Tooltip>
                          </div>
                        ))}
                        {wechatBindings.value.length === 0 &&
                        !loadingWechatBindings.value ? (
                          <div
                            style={{
                              ...s.capabilityCard,
                              justifyContent: 'center',
                              color: '#8c8c8c',
                              padding: '32px 24px',
                              cursor: 'pointer',
                            }}
                            onClick={openWechatBindModal}
                          >
                            <MessageOutlined
                              style={{ fontSize: '20px', opacity: '0.3' }}
                            />
                            {renderWechatBotBindingHint()}
                          </div>
                        ) : null}
                        {loadingWechatBindings.value ? (
                          <div
                            style={{
                              ...s.capabilityCard,
                              justifyContent: 'center',
                              color: '#8c8c8c',
                              padding: '20px 24px',
                              cursor: 'default',
                            }}
                          >
                            <Spin size='small' />
                            <span style={{ marginLeft: '8px' }}>加载中…</span>
                          </div>
                        ) : null}
                      </div>
                    )}
                  </div>

                  {/* ──── Section: 更多 ──── */}
                  <div style={s.sectionCard}>
                    <div style={s.sectionHeader}>
                      <span
                        style={{
                          ...s.sectionIcon,
                          backgroundColor: '#f5f5f5',
                          color: '#8c8c8c',
                        }}
                      >
                        <EllipsisOutlined />
                      </span>
                      <div>
                        <div style={s.sectionTitle}>更多</div>
                      </div>
                    </div>
                    <div
                      style={s.fieldGroup}
                      class={fieldFlashClass('feishu_root_link')}
                    >
                      <div
                        style={{
                          display: 'flex',
                          alignItems: 'center',
                          gap: '4px',
                        }}
                      >
                        <div style={s.fieldLabel}>飞书 SOP 链接</div>
                        {aiTouchedFields.value.has('feishu_root_link') ? (
                          <Tag
                            color='blue'
                            style={{ marginLeft: '6px', fontSize: '11px' }}
                          >
                            AI 已填充
                          </Tag>
                        ) : null}
                        <Button
                          type='link'
                          size='small'
                          icon={<ToolOutlined />}
                          onClick={goToSopHarness}
                          style={{
                            padding: '0 2px',
                            fontSize: '12px',
                            height: 'auto',
                          }}
                        >
                          优化 SOP
                        </Button>
                      </div>
                      <Input
                        v-model:value={formData.value.feishu_root_link}
                        placeholder='https://xxx.feishu.cn/wiki/...'
                        size='large'
                      />
                      <div style={s.fieldHint}>
                        填写飞书知识库文档的根节点链接，Agent
                        会检索该节点下所有子文档作为 SOP 知识来源
                      </div>
                    </div>
                  </div>
                </div>
              )}
            </div>
            <div
              class='agent-harness-drag-handle'
              style={s.dragHandle}
              onMousedown={onHarnessDragStart}
            />
            <div
              style={{
                ...s.rightPanelWrap,
                width: `${harnessPanelWidth.value}px`,
              }}
            >
              <AgentHarnessPanel
                ref={harnessPanelRef as any}
                mode={harnessMode.value}
                targetField={harnessTargetField.value}
                targetFieldLabel={
                  FIELD_REFINE_LABELS[harnessTargetField.value] || ''
                }
                snapshot={buildPayload()}
                agentName={formData.value.agent_name || 'default'}
                quickActions={QUICK_FIELD_ACTIONS}
                backable
                initialDraftSnapshot={initialDraftSnapshotForPanel.value}
                onPatchApply={applyAgentPatch}
                onRequestField={(f: string) => openHarnessFieldRefine(f)}
                onBackToIdle={backToHarnessIdle}
              />
            </div>
          </div>
        )}

        <RpModal state={rpModal} onConfirm={confirmRpAndDiscover} />

        <ColumnSelectModal
          state={colSelectModal}
          onConfirm={confirmColumnSelect}
          onToggleAll={toggleAllColumns}
        />

        <McpAddModal
          state={mcpAddModal}
          filterListByKeyword={filterMcpListByKeyword}
          getItemId={getMcpItemId}
          isAlreadyAdded={isMcpAlreadyAdded}
          onToggle={toggleMcpSelection}
          onConfirm={confirmAddMcpFromRemote}
          onSwitchToManual={openMcpModalManual}
        />

        <SkillDetailModal state={skillDetailModal} />

        <SkillAddModal
          state={skillAddModal}
          onKeywordInput={onSkillKeywordInput}
          isAlreadyAdded={isSkillAlreadyAdded}
          onToggle={toggleSkillSelection}
          onConfirm={confirmAddSkillsFromRemote}
        />

        <SkillRefreshFailureModal
          state={skillRefreshFailureModal}
          onConfirmRemove={confirmRemoveFromFailureModal}
        />

        <McpEditModal state={mcpModal} onSave={saveMcpModal} />

        <Modal
          open={wechatBindModal.visible}
          title='绑定企业微信机器人'
          okText='确定绑定'
          cancelText='取消'
          confirmLoading={submittingWechatBinding.value}
          onOk={() => submitWechatBind(formData.value.agent_name)}
          onCancel={closeWechatBindModal}
          destroyOnClose
          width={480}
        >
          <div style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}>
            <div>
              <div
                style={{
                  fontSize: '12px',
                  color: '#595959',
                  marginBottom: '4px',
                }}
              >
                token <span style={{ color: '#f5222d' }}>*</span>
              </div>
              <Input.Password
                v-model:value={wechatBindModal.token}
                placeholder='企业微信机器人后台复制'
                allowClear
              />
            </div>
            <div>
              <div
                style={{
                  fontSize: '12px',
                  color: '#595959',
                  marginBottom: '4px',
                }}
              >
                encodingAesKey <span style={{ color: '#f5222d' }}>*</span>
              </div>
              <Input.Password
                v-model:value={wechatBindModal.encodingAesKey}
                placeholder='企业微信机器人后台复制'
                allowClear
              />
            </div>
            <div
              style={{
                fontSize: '12px',
                color: '#8c8c8c',
                lineHeight: 1.6,
                padding: '8px 12px',
                backgroundColor: 'rgba(24, 144, 255, 0.06)',
                borderRadius: '6px',
              }}
            >
              提交后会把该企业微信机器人挂到当前 agent 上；同一个 agent 只能绑一个机器人，
              如需替换请先解绑再绑定新的。
            </div>
          </div>
        </Modal>
      </div>
    );
  },
});
