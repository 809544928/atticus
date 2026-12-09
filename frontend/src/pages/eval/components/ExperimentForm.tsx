/**
 * ExperimentForm — controlled experiment editor.
 *
 * Used by:
 * - create-page.tsx (submit POST /experiments)
 * - edit-page.tsx   (submit PUT /experiments/:id)
 * - detail.tsx      (readonly)
 * - ExperimentHarnessPanel host pages (Phase D — onPatchApply merges
 *   into props.value via the parent's onChange).
 *
 * Props.value is a *single* normalized shape (ExperimentFormValue).
 * The page wrapper hydrates the lifesaver response into this shape via
 * experimentFormHydrate.ts before mounting.
 *
 * Page chrome that does NOT live here (kept in page wrappers — see
 * create-page / edit-page / detail):
 *   - top bar (back button, page title, experiment meta line)
 *   - left timeline sidebar nav + IntersectionObserver
 *   - the info banner above the form
 *   - the bottom action bar (cancel / submit)
 *   - permission gate, page loading spinner
 *   - the actual submit handler (uses ``fromExperimentFormValue``)
 *
 * What lives here: the four section cards (基本信息 / 采样配置 /
 * 评估器 / 结果配置), the preview drawer (试筛选 + 试跑) which is
 * driven by the form's sampler config, and the floating "open drawer"
 * FAB. All option lists are loaded inside ``onMounted`` so the form
 * is self-contained.
 */

import {
  CheckCircleFilled,
  CloseCircleFilled,
  DeleteOutlined,
  DownOutlined,
  ExclamationCircleFilled,
  ExperimentOutlined,
  EyeOutlined,
  InfoCircleOutlined,
  MinusCircleOutlined,
  PlusOutlined,
} from '@ant-design/icons-vue';
import {
  Alert,
  AutoComplete,
  Button,
  DatePicker,
  Drawer,
  Form,
  Input,
  InputNumber,
  Select,
  Spin,
  Switch,
  Tabs,
  Tag,
  Tooltip,
  message,
} from 'ant-design-vue';
import dayjs from 'dayjs';
import {
  Transition,
  computed,
  defineComponent,
  nextTick,
  onBeforeUnmount,
  onMounted,
  ref,
  watch,
  type PropType,
} from 'vue';

import LifesaverResource from '@/resources/lifesaver';

import EvaluatorForm, {
  type EvaluatorFormValues,
} from './EvaluatorForm';
import {
  makeEmptyPair,
  newMetadataFilterRow,
  type EvalPair,
  type MetadataFilterRow,
} from '../experimentFormHydrate';

const v = (name: string) => `var(${name})`;

type TrySamplePreview = {
  record_id: string;
  start_time?: string;
  tags: string[];
  metadata: Record<string, unknown>;
};

/** Normalize try-sample API body so preview render never assumes shape. */
function normalizeTrySamplePreview(raw: unknown): TrySamplePreview | null {
  if (!raw || typeof raw !== 'object') return null;
  const body = raw as Record<string, unknown>;
  const recordId = body.record_id;
  if (typeof recordId !== 'string' || !recordId.trim()) return null;

  const tags = Array.isArray(body.tags)
    ? body.tags.map((t) => String(t)).filter((t) => t.length > 0)
    : [];

  let metadata: Record<string, unknown> = {};
  const meta = body.metadata;
  if (meta && typeof meta === 'object' && !Array.isArray(meta)) {
    metadata = meta as Record<string, unknown>;
  } else if (typeof meta === 'string') {
    try {
      const parsed = JSON.parse(meta);
      if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
        metadata = parsed as Record<string, unknown>;
      }
    } catch {
      metadata = {};
    }
  }

  const start_time = typeof body.start_time === 'string' ? body.start_time : undefined;
  return { record_id: recordId.trim(), start_time, tags, metadata };
}

const KIND_TAG_MAP: Record<string, { color: string; label: string }> = {
  rule: { color: 'green', label: '规则' },
  llm_judge: { color: 'purple', label: 'LLM 评审' },
  human: { color: 'blue', label: '人工' },
};

const STRATEGY_OPTIONS = [
  { value: 'all', label: '全量采样' },
  { value: 'random', label: '随机采样' },
  { value: 'stratified', label: '分组均衡采样' },
  { value: 'failure_biased', label: '失败偏向采样' },
];

const STRATEGY_DESC: Record<string, string> = {
  all: '获取指定时间范围和筛选条件内的所有数据，不做任何采样',
  random: '对符合条件的数据按给定采样率随机抽取，可通过 seed 控制可复现性',
  stratified: '按指定维度（如 alert_level、status 等）分组后，在每组内按比例采样，确保各组在最终样本中有代表性',
  failure_biased: '优先采集失败/异常数据，适用于关注异常 case 质量的场景',
};

const MAX_ITEMS_UPPER_LIMIT = 10000;

/** 分歧/边界策略需先完成主评估再定校准子集，由策略自动推导，不向用户暴露开关 */
const calibratorDependsOnPrimary = (strategy: string) =>
  strategy === 'disagreement' || strategy === 'borderline';

const THRESHOLD_OPERATORS = [
  { value: '>=', label: '>=' },
  { value: '>', label: '>' },
  { value: '<=', label: '<=' },
  { value: '<', label: '<' },
  { value: '==', label: '==' },
];

/** Mirrors edit.tsx ``samplerForm`` (reactive). */
export interface ExperimentSamplerFormValue {
  strategy: string;
  sample_rate: number;
  max_items: number | undefined;
  seed: number | undefined;
  stratify_by: string[];
  include_tags: string[];
  exclude_tags: string[];
  time_range: [dayjs.Dayjs, dayjs.Dayjs] | null;
  metadata_filter: MetadataFilterRow[];
}

/** Mirrors edit.tsx ``calibratorRule`` (reactive). */
export interface ExperimentCalibratorRuleValue {
  strategy: string;
  sample_rate: number;
  max_items_per_pair: number | undefined;
  stratify_by: string[];
  seed: number | undefined;
}

/**
 * Mirrors edit.tsx ``resultForm`` (reactive). ``phase_timeouts`` here are
 * display values in their natural unit (minutes / days). Conversion to /
 * from seconds happens at submit / hydrate boundaries — see
 * ``hydrateExperimentForm``.
 */
export interface ExperimentResultFormValue {
  enable_analyzer: boolean;
  analyzer_instructions: string;
  phase_timeouts: {
    sample_min: number;
    eval_min: number;
    review_days: number;
    result_min: number;
    analyze_min: number;
  };
}

/** Mirrors edit.tsx ``basicForm`` (reactive). */
export interface ExperimentBasicFormValue {
  name: string;
  description: string;
  datasource: string | undefined;
  eval_datasource: string | undefined;
}

export interface ExperimentFormValue {
  basic: ExperimentBasicFormValue;
  sampler: ExperimentSamplerFormValue;
  /** Evaluator + calibrator pairs (UI-shaped — flatten to spec.evaluators
   * / .calibrators / .result_spec.agreements at submit time). */
  pairs: EvalPair[];
  calibrator_rule: ExperimentCalibratorRuleValue;
  result: ExperimentResultFormValue;
  /** Index of the currently-expanded pair card (null = all collapsed). */
  expanded_pair_index: number | null;
  /** Whether the "advanced settings" section is expanded. */
  show_advanced: boolean;
}

export default defineComponent({
  name: 'ExperimentForm',
  props: {
    value: {
      type: Object as PropType<ExperimentFormValue>,
      required: true,
    },
    onChange: {
      type: Function as PropType<(next: ExperimentFormValue) => void>,
      required: true,
    },
    readonly: { type: Boolean, default: false },
    submitMode: {
      type: String as PropType<'create' | 'edit'>,
      default: 'create',
    },
    /** D-phase: parent tells us the AI helper panel is open so we can
     *  hide the preview-drawer toggle (avoids two right-side drawers
     *  colliding; the AI panel covers the same fields the preview is
     *  for, so the second toggle would be visual noise + UX trap). */
    aiPanelOpen: {
      type: Boolean,
      default: false,
    },
  },
  setup(props, ctx) {
    const isReadonly = computed(() => props.readonly);

    // ── D-phase: field-level highlight + auto-scroll ─────────────
    //
    // The AI panel emits patches via the parent. After applying, the
    // parent calls ``formRef.value?.highlightPaths(paths, scrollTo)``
    // (exposed below). We track which dotted paths are currently
    // highlighted as a reactive Set; the render reads it via
    // ``isHighlighted(path)`` and applies a flash CSS class that
    // auto-fades. Pure visual feedback — no state-shape impact.
    const highlightedPaths = ref<Set<string>>(new Set());
    const isHighlighted = (path: string) => highlightedPaths.value.has(path);
    const HIGHLIGHT_DURATION_MS = 1500;
    let highlightTimer: ReturnType<typeof setTimeout> | null = null;
    /** Map a leaf path to the section it belongs to. AI patches often
     *  produce sub-paths like ``sampler.rate`` or ``spec.evaluators``;
     *  the form renders highlight at the **section** granularity (one
     *  flash per section card) which is enough for the user to locate
     *  the change without per-input markup. */
    const pathToSection = (path: string): string | null => {
      if (path.startsWith('basic.')) return 'section-basic';
      if (path.startsWith('sampler.')) return 'section-sampler';
      if (
        path === 'spec.evaluators'
        || path === 'spec.calibrators'
        || path === 'spec.result_spec.agreements'
        || path.startsWith('pairs.')
      ) {
        return 'section-evaluators';
      }
      if (
        path.startsWith('result.')
        || path.startsWith('spec.analyzer_spec')
        || path.startsWith('spec.phase_timeouts')
      ) {
        return 'section-result';
      }
      return null;
    };
    const highlightPaths = (paths: string[], scrollTo?: string) => {
      if (!paths.length) return;
      const sections = new Set<string>();
      for (const p of paths) {
        const sec = pathToSection(p);
        if (sec) sections.add(sec);
      }
      if (!sections.size) return;
      const next = new Set(highlightedPaths.value);
      for (const s of sections) next.add(s);
      highlightedPaths.value = next;
      if (highlightTimer) clearTimeout(highlightTimer);
      highlightTimer = setTimeout(() => {
        highlightedPaths.value = new Set();
        highlightTimer = null;
      }, HIGHLIGHT_DURATION_MS);
      const scrollSec = scrollTo ? pathToSection(scrollTo) : null;
      const target = scrollSec ?? Array.from(sections)[0];
      if (target) {
        nextTick(() => {
          const el = document.getElementById(target) as HTMLElement | null;
          if (el) {
            el.scrollIntoView({ block: 'start', behavior: 'smooth' });
          }
        });
      }
    };

    // ── Section helpers — shallow-merge into a top-level field so
    // mechanical mutations from the original reactive() blocks become
    // single onChange emits. ────────────────────────────────────
    const setBasic = (patch: Partial<ExperimentBasicFormValue>) => {
      props.onChange({
        ...props.value,
        basic: { ...props.value.basic, ...patch },
      });
    };
    const setSampler = (patch: Partial<ExperimentSamplerFormValue>) => {
      props.onChange({
        ...props.value,
        sampler: { ...props.value.sampler, ...patch },
      });
    };
    const setCalibratorRule = (patch: Partial<ExperimentCalibratorRuleValue>) => {
      props.onChange({
        ...props.value,
        calibrator_rule: { ...props.value.calibrator_rule, ...patch },
      });
    };
    const setResult = (patch: Partial<ExperimentResultFormValue>) => {
      props.onChange({
        ...props.value,
        result: { ...props.value.result, ...patch },
      });
    };
    const setResultPhaseTimeouts = (
      patch: Partial<ExperimentResultFormValue['phase_timeouts']>,
    ) => {
      props.onChange({
        ...props.value,
        result: {
          ...props.value.result,
          phase_timeouts: { ...props.value.result.phase_timeouts, ...patch },
        },
      });
    };
    const setPairs = (next: EvalPair[]) => {
      props.onChange({ ...props.value, pairs: next });
    };
    const setExpandedPairIndex = (idx: number | null) => {
      props.onChange({ ...props.value, expanded_pair_index: idx });
    };
    const setShowAdvanced = (val: boolean) => {
      props.onChange({ ...props.value, show_advanced: val });
    };

    /** Replace pair at ``i`` and emit. */
    const setPair = (i: number, next: EvalPair) => {
      const arr = [...props.value.pairs];
      arr[i] = next;
      setPairs(arr);
    };
    /** Patch a single field on pair ``i`` and emit. */
    const updatePair = (i: number, patch: Partial<EvalPair>) => {
      setPair(i, { ...props.value.pairs[i], ...patch });
    };
    /** Patch a single field on pair[i].agreement. */
    const updatePairAgreement = (
      i: number,
      patch: Partial<EvalPair['agreement']>,
    ) => {
      const pair = props.value.pairs[i];
      setPair(i, {
        ...pair,
        agreement: { ...pair.agreement, ...patch },
      });
    };

    // ── Option lists (loaded once on mount). Tied to form fields, not
    // page-level concerns, so they live here. ─────────────────────
    const datasourceOptions = ref<{ value: string; label: string }[]>([]);
    const datasourceOptionsWithTargets = ref<
      {
        value: string;
        label: string;
        targets: {
          value: string;
          label: string;
          fields?: { name: string; value_type?: string; doc?: string }[];
        }[];
        ref_metadata_fields?: { value: string; label: string }[];
      }[]
    >([]);
    const kindOptions = ref<{ value: string; label: string }[]>([]);
    const modelOptions = ref<{ value: string; label: string }[]>([]);
    const dataTypeOptions = ref<{ value: string; label: string }[]>([]);
    const metadataOperatorOptions = ref<{ value: string; label: string }[]>([]);

    type AgreementMethodOption = {
      value: string;
      label: string;
      compatible_data_types: string[];
      recommended_when: string[];
    };
    const agreementMethodOptions = ref<AgreementMethodOption[]>([]);

    const fetchOptions = async () => {
      try {
        const res = await LifesaverResource.getAllOptions(); const body = res?.data?.body ?? {};
        datasourceOptionsWithTargets.value = (body.datasources ?? []).map((o: any) => ({
          value: o.value,
          label: o.label,
          targets: (o.targets ?? []).map((t: any) => ({
            value: t.value,
            label: t.label || t.value,
            fields: (t.fields ?? []).map((f: any) => ({
              name: f.name,
              value_type: f.value_type,
              doc: f.doc,
            })),
          })),
          ref_metadata_fields: (o.ref_metadata_fields ?? []).map((f: any) => ({
            value: f.value,
            label: f.label || f.value,
          })),
        }));
        metadataOperatorOptions.value = (body.metadata_filter_operators ?? []).map((o: any) => ({
          value: o.value,
          label: o.label,
        }));
        datasourceOptions.value = datasourceOptionsWithTargets.value.map((o) => ({
          value: o.value,
          label: o.label,
        }));
        kindOptions.value = (body.evaluator_kinds ?? []).map((o: any) => ({ value: o.value, label: o.label }));
        modelOptions.value = (body.models ?? []).map((o: any) => ({ value: o.value, label: o.label }));
        dataTypeOptions.value = (body.score_data_types ?? []).map((o: any) => ({ value: o.value, label: o.label }));
        agreementMethodOptions.value = (body.agreement_methods ?? []).map((o: any) => ({
          value: o.value,
          label: o.label,
          compatible_data_types: o.compatible_data_types ?? [],
          recommended_when: o.recommended_when ?? [],
        }));
      } catch { /* ignore */ }
    };

    onMounted(() => {
      fetchOptions();
    });

    const effectiveEvalDatasource = computed(() =>
      props.value.basic.eval_datasource || props.value.basic.datasource,
    );

    const evaluatorTargetOptions = computed(() => {
      const ds = datasourceOptionsWithTargets.value.find((d) => d.value === effectiveEvalDatasource.value);
      return ds?.targets ?? [];
    });

    const defaultEvaluatorTarget = () => evaluatorTargetOptions.value[0]?.value ?? 'trace';

    const syncEvaluatorTargetsForDatasource = () => {
      const targets = evaluatorTargetOptions.value;
      if (!targets.length) return;
      const valid = new Set(targets.map((t) => t.value));
      const fallback = targets[0].value;
      let mutated = false;
      const nextPairs = props.value.pairs.map((pair) => {
        let nextPair = pair;
        if (!valid.has(pair.evaluator.target)) {
          nextPair = {
            ...nextPair,
            evaluator: { ...nextPair.evaluator, target: fallback },
          };
          mutated = true;
        }
        if (!valid.has(nextPair.calibrator.target)) {
          nextPair = {
            ...nextPair,
            calibrator: { ...nextPair.calibrator, target: nextPair.evaluator.target },
          };
          mutated = true;
        }
        return nextPair;
      });
      if (mutated) setPairs(nextPairs);
    };

    watch(effectiveEvalDatasource, () => {
      syncEvaluatorTargetsForDatasource();
    });

    // ── data_type watcher: clear incompatible method on change ──
    watch(
      () => props.value.pairs.map((p) => p.evaluator.score_schema?.data_type),
      (newTypes, oldTypes) => {
        if (!oldTypes) return;
        const pairs = props.value.pairs;
        let mutated = false;
        const nextPairs = pairs.map((pair, i) => {
          if (i >= (oldTypes?.length ?? 0)) return pair;
          if (newTypes[i] === oldTypes[i]) return pair;
          let nextPair = pair;
          if (nextPair.enableAgreement && nextPair.agreement.method) {
            const compatible = filteredAgreementMethods(nextPair);
            if (!compatible.some((m) => m.value === nextPair.agreement.method)) {
              nextPair = {
                ...nextPair,
                agreement: { ...nextPair.agreement, method: undefined },
              };
              mutated = true;
            }
          }
          if (newTypes[i] === 'text' && nextPair.enableAgreement) {
            nextPair = { ...nextPair, enableAgreement: false };
            mutated = true;
          }
          return nextPair;
        });
        if (mutated) {
          setPairs(nextPairs);
        }
      },
      { deep: true },
    );

    // ── Pair helpers ──
    const addPair = () => {
      const next = [
        ...props.value.pairs,
        makeEmptyPair(props.value.pairs.length, defaultEvaluatorTarget()),
      ];
      props.onChange({
        ...props.value,
        pairs: next,
        expanded_pair_index: next.length - 1,
      });
    };
    const removePair = (index: number) => {
      const next = [...props.value.pairs];
      next.splice(index, 1);
      let nextExpanded = props.value.expanded_pair_index;
      if (nextExpanded === index) nextExpanded = null;
      else if (nextExpanded !== null && nextExpanded > index) nextExpanded -= 1;
      props.onChange({
        ...props.value,
        pairs: next,
        expanded_pair_index: nextExpanded,
      });
    };
    const togglePair = (index: number) => {
      setExpandedPairIndex(props.value.expanded_pair_index === index ? null : index);
    };
    const hasAnyCalibrator = () => props.value.pairs.some((p) => p.enableCalibrator);

    // ── Selector / evaluator serialization (used for dry-run) ──
    const serializeSelectorSpec = (sel: EvaluatorFormValues['selectors']): any => {
      if (sel.kind === 'unified_agent') {
        const out: any = {
          kind: 'unified_agent',
          instruction: sel.instruction ?? '',
        };
        if (sel.model) out.model = sel.model;
        return out;
      }
      const leaf = (l: any) => {
        if (l?.kind === 'agent') {
          const o: any = { kind: 'agent', instruction: l.instruction ?? '' };
          if (l.model) o.model = l.model;
          return o;
        }
        return { kind: 'jsonpath', path: l?.path ?? '' };
      };
      return {
        kind: 'paired',
        input: leaf(sel.input),
        output: leaf(sel.output),
      };
    };

    const parseMetadataValue = (raw: string): any => {
      const s = raw.trim();
      if (!s) return '';
      if (s === 'true') return true;
      if (s === 'false') return false;
      try { return JSON.parse(s); } catch { /* string */ }
      const n = Number(s);
      if (s !== '' && !Number.isNaN(n)) return n;
      return raw;
    };
    const buildMetadataFilters = (): { key: string; operator: string; value: any }[] => {
      const out: { key: string; operator: string; value: any }[] = [];
      for (const item of props.value.sampler.metadata_filter) {
        const key = item.key.trim();
        if (!key) continue;
        out.push({
          key,
          operator: item.operator || 'eq',
          value: parseMetadataValue(item.value),
        });
      }
      return out;
    };
    const addMetadataRow = () => {
      setSampler({
        metadata_filter: [...props.value.sampler.metadata_filter, newMetadataFilterRow()],
      });
    };
    const removeMetadataRow = (id: string) => {
      const filtered = props.value.sampler.metadata_filter.filter((row) => row.id !== id);
      if (filtered.length !== props.value.sampler.metadata_filter.length) {
        setSampler({ metadata_filter: filtered });
      }
    };
    const refMetadataFieldOptions = computed(() => {
      const ds = datasourceOptionsWithTargets.value.find((d) => d.value === effectiveEvalDatasource.value);
      return ds?.ref_metadata_fields ?? [];
    });
    /** Return agreement methods compatible with the primary evaluator's data_type. */
    const filteredAgreementMethods = (pair: EvalPair) => {
      const dt = pair.evaluator.score_schema?.data_type;
      if (!dt) return [];
      return agreementMethodOptions.value.filter((m) =>
        m.compatible_data_types.includes(dt),
      );
    };

    /** Auto-pick a recommended agreement method for the pair's data_type. */
    const pickRecommendedMethod = (pair: EvalPair): string | undefined => {
      const dt = pair.evaluator.score_schema?.data_type;
      if (!dt) return undefined;
      const match = agreementMethodOptions.value.find((m) =>
        m.recommended_when.includes(dt) && m.compatible_data_types.includes(dt),
      );
      return match?.value;
    };

    /** Whether any side of the pair has data_type=text. */
    const isTextPair = (pair: EvalPair): boolean =>
      pair.evaluator.score_schema?.data_type === 'text'
      || pair.calibrator.score_schema?.data_type === 'text';

    /** Whether both sides have the same data_type. */
    const isPairDataTypeConsistent = (pair: EvalPair): boolean =>
      !!pair.evaluator.score_schema?.data_type
      && pair.evaluator.score_schema.data_type === pair.calibrator.score_schema?.data_type;

    type AgreementRowStatus =
      | { level: 'ok' }
      | { level: 'off' }
      | { level: 'warn'; tip: string }
      | { level: 'error'; tip: string };

    const getAgreementRowStatus = (pair: EvalPair): AgreementRowStatus => {
      if (!pair.enableAgreement) return { level: 'off' };
      if (!pair.enableCalibrator) return { level: 'warn', tip: '一致性已开启但校准器未启用' };
      if (isTextPair(pair)) return { level: 'error', tip: '文本类型不支持一致性指标' };
      if (!isPairDataTypeConsistent(pair)) return { level: 'error', tip: '主评估器与校准器的评分类型不一致' };
      if (!pair.agreement.method) return { level: 'warn', tip: '请选择一致性计算方法' };
      const methods = filteredAgreementMethods(pair);
      if (!methods.some((m) => m.value === pair.agreement.method)) {
        return { level: 'error', tip: `当前评分类型不支持 ${pair.agreement.method}` };
      }
      return { level: 'ok' };
    };

    const dryRunQuery = computed(() => {
      const q: Record<string, any> = {};
      const sampler = props.value.sampler;
      if (sampler.time_range?.[0] && sampler.time_range?.[1]) {
        q.time_range = {
          start: sampler.time_range[0].toISOString(),
          end: sampler.time_range[1].toISOString(),
        };
      }
      if (sampler.include_tags.length) q.include_tags = sampler.include_tags;
      if (sampler.exclude_tags.length) q.exclude_tags = sampler.exclude_tags;
      const mf = buildMetadataFilters();
      if (mf.length) q.metadata_filters = mf;
      return q;
    });

    // ── Preview Drawer (试筛选 + 试跑) ──
    const previewDrawerOpen = ref(false);
    const previewDrawerTab = ref<'sample' | 'dryrun'>('sample');
    const trySampleLoading = ref(false);
    const trySampleResult = ref<TrySamplePreview | null>(null);
    const dryRunLoading = ref(false);
    const dryRunResult = ref<Record<string, any> | null>(null);
    const dryRunEvaluatorLabel = ref('');

    const openPreviewDrawer = (tab: 'sample' | 'dryrun') => {
      previewDrawerTab.value = tab;
      previewDrawerOpen.value = true;
    };

    const handleTrySample = async () => {
      const basic = props.value.basic;
      const sampler = props.value.sampler;
      if (!basic.datasource) { message.warning('请先选择数据源'); return; }
      trySampleResult.value = null;
      trySampleLoading.value = true;
      openPreviewDrawer('sample');
      try {
        const payload: any = { datasource: basic.datasource };
        if (sampler.time_range?.[0] && sampler.time_range?.[1]) {
          payload.time_range = {
            start: sampler.time_range[0].toISOString(),
            end: sampler.time_range[1].toISOString(),
          };
        }
        if (sampler.include_tags.length) payload.include_tags = sampler.include_tags;
        if (sampler.exclude_tags.length) payload.exclude_tags = sampler.exclude_tags;
        const mf = buildMetadataFilters();
        if (mf.length) payload.metadata_filters = mf;

        const res = await LifesaverResource.trySample(payload);
        const st = res?.data?.status;
        if (st && st.code !== 0) {
          message.warning(st.detail || '未找到匹配的数据');
          return;
        }
        const preview = normalizeTrySamplePreview(res?.data?.body);
        if (!preview) {
          message.warning('未找到匹配的数据');
          return;
        }
        trySampleResult.value = preview;
      } catch {
        message.error('试筛选请求失败');
      } finally {
        trySampleLoading.value = false;
      }
    };

    const handleDryRun = async (evValues: EvaluatorFormValues) => {
      const basic = props.value.basic;
      if (!basic.datasource) { message.warning('请先选择数据源'); return; }
      dryRunResult.value = null;
      dryRunLoading.value = true;
      dryRunEvaluatorLabel.value = evValues.name || '未命名评估器';
      openPreviewDrawer('dryrun');
      try {
        const ev: Record<string, any> = { target: evValues.target || 'trace' };
        if (evValues.kind) ev.kind = evValues.kind;
        if (evValues.selectors) {
          ev.selectors = serializeSelectorSpec(evValues.selectors);
        }
        if (evValues.score_schema?.name && evValues.score_schema?.data_type) {
          ev.score_schema = { ...evValues.score_schema };
        }
        if (evValues.criterion) ev.criterion = evValues.criterion;
        if (evValues.kind === 'rule' && evValues.rule) ev.rule = evValues.rule;
        if (evValues.kind === 'llm_judge' && evValues.prompt) {
          let os = {};
          try { os = JSON.parse(evValues.prompt.output_schema || '{}'); } catch { /* ignore */ }
          ev.prompt = {
            model: evValues.prompt.model,
            temperature: evValues.prompt.temperature,
            system: evValues.prompt.system,
            user_template: evValues.prompt.user_template,
            output_schema: os,
          };
        }
        const payload: Record<string, any> = {
          datasource: basic.datasource,
          query: dryRunQuery.value,
          evaluator: ev,
        };
        const res = await LifesaverResource.dryRun(payload);
        const st = res?.data?.status;
        if (st && st.code !== 0) {
          message.error(st.detail || '试跑失败');
          return;
        }
        dryRunResult.value = res?.data?.body ?? null;
      } catch (e: any) {
        message.error(e?.message || '试跑请求失败');
      } finally {
        dryRunLoading.value = false;
      }
    };

    // ── Render helpers ──
    const infoLabel = (label: string, tip: string) => (
      <span style={{ display: 'inline-flex', alignItems: 'center', gap: '4px' }}>{label}<Tooltip title={tip}><InfoCircleOutlined style={{ color: v('--color-gray'), fontSize: '12px' }} /></Tooltip></span>
    );
    const sectionCard = { background: v('--color-white'), borderRadius: v('--radius-lg'), padding: '24px 28px', boxShadow: v('--shadow-soft'), marginBottom: '16px', scrollMarginTop: '80px' };
    const secHead = (title: string, desc: string, right?: any) => (
      <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', marginBottom: '20px' }}>
        <div><div style={{ fontSize: '15px', fontWeight: '600', color: v('--color-black'), marginBottom: '4px' }}>{title}</div><div style={{ fontSize: '12px', color: v('--color-gray') }}>{desc}</div></div>
        {right}
      </div>
    );
    const g2 = { display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '0 16px' } as const;
    const g3 = { display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', gap: '0 16px' } as const;

    // ── Eval pair row ──
    const indexColors = ['#6C5CE7', '#00b894', '#e17055', '#0984e3', '#d63031', '#fdcb6e', '#6c5ce7', '#00cec9'];
    const COL_TYPE = '88px';
    const COL_SCORE = '110px';
    const COL_AGREE = '56px';
    const colActionWidth = () => (isReadonly.value ? '28px' : '52px');
    const kindTag = (kind: string) => {
      const k = KIND_TAG_MAP[kind] || { color: 'default', label: kind || '-' };
      return <Tag color={k.color} style={{ margin: 0, fontSize: '11px', lineHeight: '20px', borderRadius: '10px', padding: '0 8px' }}>{k.label}</Tag>;
    };
    const renderPairRow = (pair: EvalPair, index: number) => {
      const isExp = props.value.expanded_pair_index === index;
      const idxColor = indexColors[index % indexColors.length];
      return (
        <div key={pair.evaluator.evaluator_id} style={{
          borderRadius: 'var(--radius-md)', overflow: 'hidden', marginBottom: '10px',
          border: `1px solid ${isExp ? 'rgba(108,92,231,0.32)' : '#EEEEF2'}`,
          transition: 'all 0.2s ease',
          background: 'var(--color-white)',
        }}>
          {/* Summary row */}
          <div class="eval-pair-row" onClick={() => togglePair(index)} style={{
            display: 'flex', alignItems: 'center', padding: '0 12px',
            background: isExp ? 'rgba(108,92,231,0.04)' : 'var(--color-white)',
            cursor: 'pointer', userSelect: 'none', transition: 'background 0.2s',
            minHeight: '48px',
          }}>
            {/* Index badge */}
            <span style={{
              width: '24px', height: '24px', borderRadius: '7px', flexShrink: '0',
              display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
              fontSize: '11px', fontWeight: '700', color: '#fff',
              background: isExp ? v('--color-primary') : idxColor,
              marginRight: '10px', transition: 'background 0.2s',
            }}>{index + 1}</span>
            {/* Evaluator name */}
            <span style={{ flex: '1', minWidth: '0', fontSize: '13px', fontWeight: '500', color: v('--color-black'), overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
              {pair.evaluator.name || <span style={{ color: v('--color-gray'), fontStyle: 'italic' }}>未命名</span>}
            </span>
            {/* Evaluator kind */}
            <span style={{ width: COL_TYPE, flexShrink: '0', padding: '0 6px' }}>{kindTag(pair.evaluator.kind)}</span>
            {/* Calibrator name */}
            <span style={{ flex: '1', minWidth: '0', fontSize: '13px', color: pair.enableCalibrator ? v('--color-black') : '#d9d9d9', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
              {pair.enableCalibrator
                ? (pair.calibrator.name || <span style={{ color: v('--color-gray'), fontStyle: 'italic' }}>未命名校准器</span>)
                : '—'}
            </span>
            {/* Calibrator kind */}
            <span style={{ width: COL_TYPE, flexShrink: '0', padding: '0 6px' }}>
              {pair.enableCalibrator ? kindTag(pair.calibrator.kind) : <span style={{ fontSize: '12px', color: '#e0e0e0' }}>—</span>}
            </span>
            {/* Score name */}
            <span style={{ width: COL_SCORE, flexShrink: '0', fontSize: '12px', color: v('--color-gray'), padding: '0 6px', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
              {pair.evaluator.score_schema?.name || <span style={{ color: '#d9d9d9' }}>-</span>}
            </span>
            {/* Agreement status */}
            <span style={{ width: COL_AGREE, flexShrink: '0', textAlign: 'center' }}>
              {(() => {
                const st = getAgreementRowStatus(pair);
                if (st.level === 'off') return <span style={{ fontSize: '12px', color: '#e0e0e0' }}>-</span>;
                if (st.level === 'ok') return <Tooltip title="一致性配置正常"><span style={{ display: 'inline-flex', alignItems: 'center', justifyContent: 'center', width: '20px', height: '20px', borderRadius: '50%', background: 'rgba(52,199,89,0.12)' }}><CheckCircleFilled style={{ color: '#34C759', fontSize: '12px' }} /></span></Tooltip>;
                if (st.level === 'error') return <Tooltip title={st.tip}><span style={{ display: 'inline-flex', alignItems: 'center', justifyContent: 'center', width: '20px', height: '20px', borderRadius: '50%', background: 'rgba(255,77,79,0.08)' }}><CloseCircleFilled style={{ color: '#ff4d4f', fontSize: '12px' }} /></span></Tooltip>;
                return <Tooltip title={st.tip}><span style={{ display: 'inline-flex', alignItems: 'center', justifyContent: 'center', width: '20px', height: '20px', borderRadius: '50%', background: 'rgba(250,173,20,0.08)' }}><ExclamationCircleFilled style={{ color: '#faad14', fontSize: '12px' }} /></span></Tooltip>;
              })()}
            </span>
            {/* Actions */}
            <span style={{ width: colActionWidth(), flexShrink: '0', display: 'flex', alignItems: 'center', justifyContent: 'flex-end', gap: '4px', paddingRight: '6px' }}>
              <DownOutlined style={{ fontSize: '10px', color: isExp ? v('--color-primary') : v('--color-gray'), transition: 'transform 0.25s ease', transform: isExp ? 'rotate(0)' : 'rotate(-90deg)' }} />
              {!isReadonly.value && (
                <Button type="text" danger size="small"
                  icon={<DeleteOutlined style={{ fontSize: '11px' }} />}
                  onClick={(e: Event) => { e.stopPropagation(); removePair(index); }}
                  style={{ width: '22px', height: '22px', padding: 0, borderRadius: '4px' }} />
              )}
            </span>
          </div>
          {/* Expanded detail */}
          <Transition name="slide-down">
            {isExp && (
              <div style={{ borderTop: `1px solid #EEEEF2`, background: '#FAFAFC', padding: '20px 24px' }}>
                <Tabs
                  activeKey={pair.activeTab}
                  onUpdate:activeKey={(tab: string) => updatePair(index, { activeTab: tab })}
                  size="small"
                  class="eval-detail-tabs"
                >
                  {{
                    default: () => [
                      <Tabs.TabPane key="evaluator" tab="评估器">
                        <div style={{ paddingTop: '16px' }}>
                          <EvaluatorForm
                            modelValue={pair.evaluator}
                            readonly={isReadonly.value}
                            onUpdate:modelValue={(val: EvaluatorFormValues) => {
                              const cur = props.value.pairs[index];
                              const next: EvalPair = {
                                ...cur,
                                evaluator: val,
                                calibrator: cur.calibrator.target !== val.target
                                  ? { ...cur.calibrator, target: val.target }
                                  : cur.calibrator,
                              };
                              setPair(index, next);
                            }}
                            kindOptions={kindOptions.value}
                            modelOptions={modelOptions.value}
                            dataTypeOptions={dataTypeOptions.value}
                            targetOptions={evaluatorTargetOptions.value}
                            datasource={effectiveEvalDatasource.value ?? ''}
                            samplerQuery={dryRunQuery.value}
                            onDryRun={(ev: EvaluatorFormValues) => handleDryRun(ev)}
                          />
                        </div>
                      </Tabs.TabPane>,
                      <Tabs.TabPane key="calibrator" tab="校准器">
                        <div style={{ paddingTop: '16px' }}>
                          <div style={{ display: 'inline-flex', alignItems: 'center', gap: '8px', marginBottom: '16px', padding: '6px 12px', borderRadius: 'var(--radius-md)', background: pair.enableCalibrator ? 'rgba(52,199,89,0.10)' : '#FAFAFC', border: `1px solid ${pair.enableCalibrator ? 'rgba(52,199,89,0.28)' : v('--color-border')}`, transition: 'all 0.2s' }}>
                            <Switch
                              size="small"
                              checked={pair.enableCalibrator}
                              disabled={isReadonly.value}
                              onChange={(c: boolean | string | number) => {
                                const on = !!c;
                                const cur = props.value.pairs[index];
                                setPair(index, {
                                  ...cur,
                                  enableCalibrator: on,
                                  enableAgreement: on ? cur.enableAgreement : false,
                                });
                              }}
                            />
                            <span style={{ fontSize: '13px', fontWeight: '500', color: pair.enableCalibrator ? '#1C8C3A' : v('--color-gray') }}>启用校准器</span>
                            <Tooltip title="配置独立校准器，用于评估一致性"><InfoCircleOutlined style={{ color: v('--color-gray'), fontSize: '12px' }} /></Tooltip>
                          </div>
                          {pair.enableCalibrator
                            ? <EvaluatorForm
                                modelValue={pair.calibrator}
                                readonly={isReadonly.value}
                                onUpdate:modelValue={(val: EvaluatorFormValues) => {
                                  updatePair(index, { calibrator: val });
                                }}
                                kindOptions={kindOptions.value}
                                modelOptions={modelOptions.value}
                                dataTypeOptions={dataTypeOptions.value}
                                targetOptions={evaluatorTargetOptions.value}
                                lockTarget
                                datasource={effectiveEvalDatasource.value ?? ''}
                                samplerQuery={dryRunQuery.value}
                                onDryRun={(ev: EvaluatorFormValues) => handleDryRun(ev)}
                              />
                            : <div style={{ textAlign: 'center', padding: '24px 0', fontSize: '13px', color: v('--color-gray'), background: '#fafafa', borderRadius: '8px', border: `1px dashed ${v('--color-border')}` }}>开启上方开关以配置校准器</div>}
                        </div>
                      </Tabs.TabPane>,
                      <Tabs.TabPane key="agreement" tab="一致性评估">
                        <div style={{ paddingTop: '16px' }}>
                          <div style={{ display: 'inline-flex', alignItems: 'center', gap: '8px', marginBottom: '16px', padding: '6px 12px', borderRadius: 'var(--radius-md)', background: pair.enableAgreement ? 'var(--color-primary-light)' : '#FAFAFC', border: `1px solid ${pair.enableAgreement ? 'rgba(108,92,231,0.3)' : v('--color-border')}`, transition: 'all 0.2s' }}>
                            <Switch
                              size="small"
                              checked={pair.enableAgreement}
                              disabled={isReadonly.value || !pair.enableCalibrator || isTextPair(pair)}
                              onChange={(c: boolean | string | number) => {
                                const on = !!c;
                                const cur = props.value.pairs[index];
                                if (on && isTextPair(cur)) { message.warning('文本类型不支持一致性指标'); return; }
                                const recommended = on && !cur.agreement.method ? pickRecommendedMethod(cur) : cur.agreement.method;
                                setPair(index, {
                                  ...cur,
                                  enableAgreement: on,
                                  agreement: { ...cur.agreement, method: recommended },
                                });
                              }}
                            />
                            <span style={{ fontSize: '13px', fontWeight: '500', color: pair.enableAgreement ? 'var(--color-primary)' : v('--color-gray') }}>启用一致性评估</span>
                            <Tooltip title="计算主评估器与校准器的评分一致性系数"><InfoCircleOutlined style={{ color: v('--color-gray'), fontSize: '12px' }} /></Tooltip>
                          </div>
                          {pair.enableCalibrator && pair.enableAgreement ? (() => {
                            const methods = filteredAgreementMethods(pair);
                            const dtMismatch = pair.enableCalibrator && !isPairDataTypeConsistent(pair);
                            const methodInvalid = pair.agreement.method && !methods.some((m) => m.value === pair.agreement.method);
                            return (
                              <div>
                                {dtMismatch && (
                                  <Alert type="warning" showIcon banner style={{ marginBottom: '12px', borderRadius: '8px' }} message="主评估器与校准器的评分类型不一致，请先调整为相同类型" />
                                )}
                                {methodInvalid && (
                                  <Alert type="error" showIcon banner style={{ marginBottom: '12px', borderRadius: '8px' }} message={`当前评分类型不支持 ${pair.agreement.method}，请重新选择`} />
                                )}
                                <Form layout="vertical" disabled={isReadonly.value}><div style={g3}>
                                  <Form.Item v-slots={{ label: () => infoLabel('计算方法', '根据评分类型自动过滤可选方法') }}>
                                    <Select
                                      value={pair.agreement.method}
                                      onUpdate:value={(val: string | undefined) => {
                                        updatePairAgreement(index, { method: val });
                                      }}
                                      options={methods.map((m) => ({ value: m.value, label: m.label }))}
                                      placeholder="请选择"
                                      allowClear
                                      status={methodInvalid ? 'error' : undefined}
                                    />
                                  </Form.Item>
                                  <Form.Item label="最少重叠样本">
                                    <InputNumber
                                      value={pair.agreement.min_samples}
                                      onUpdate:value={(val: number) => {
                                        updatePairAgreement(index, { min_samples: val });
                                      }}
                                      min={1}
                                      style={{ width: '100%' }}
                                    />
                                  </Form.Item>
                                  <Form.Item v-slots={{ label: () => infoLabel('通过阈值', '如 >= 0.6') }}>
                                    <div style={{ display: 'flex', gap: '6px' }}>
                                      <Select
                                        value={pair.agreement.threshold_operator}
                                        onUpdate:value={(val: string | undefined) => {
                                          updatePairAgreement(index, { threshold_operator: val });
                                        }}
                                        options={THRESHOLD_OPERATORS}
                                        style={{ width: '72px' }}
                                        placeholder="op"
                                        allowClear
                                      />
                                      <InputNumber
                                        value={pair.agreement.threshold_value}
                                        onUpdate:value={(val: number | undefined) => {
                                          updatePairAgreement(index, { threshold_value: val });
                                        }}
                                        min={0}
                                        max={1}
                                        step={0.05}
                                        style={{ flex: '1' }}
                                        placeholder="值"
                                      />
                                    </div>
                                  </Form.Item>
                                </div></Form>
                              </div>
                            );
                          })() : <div style={{ textAlign: 'center', padding: '24px 0', fontSize: '13px', color: v('--color-gray'), background: '#fafafa', borderRadius: '8px', border: `1px dashed ${v('--color-border')}` }}>{!pair.enableCalibrator ? '请先启用校准器' : isTextPair(pair) ? '文本类型不支持一致性指标' : '开启上方开关以配置'}</div>}
                        </div>
                      </Tabs.TabPane>,
                    ],
                  }}
                </Tabs>
              </div>
            )}
          </Transition>
        </div>
      );
    };

    const renderCalibratorSamplingRule = () => (
      <div style={{
        marginTop: '20px',
        padding: '20px 24px',
        borderRadius: 'var(--radius-md)',
        background: '#FAFAFC',
        border: '1px solid #EEEEF2',
      }}>
        <div style={{ fontSize: 'var(--text-sm)', fontWeight: '600', color: 'var(--color-black)', marginBottom: '14px', display: 'flex', alignItems: 'center', gap: '6px' }}>
          校准采样规则
          <Tooltip title="控制从主评估结果中如何抽取样本给校准器">
            <InfoCircleOutlined style={{ fontSize: '13px', color: 'var(--color-gray)' }} />
          </Tooltip>
        </div>
        <Form layout="vertical" disabled={isReadonly.value}>
          <div style={g2}>
            <Form.Item v-slots={{ label: () => infoLabel('校准策略', '决定哪些样本送去校准器二次评审') }}>
              <Select
                value={props.value.calibrator_rule.strategy}
                onUpdate:value={(val: string) => setCalibratorRule({ strategy: val })}
                options={[
                  { value: 'all', label: '全量' }, { value: 'random', label: '随机' }, { value: 'stratified', label: '分组均衡' },
                  { value: 'metadata_biased', label: '元数据偏向' }, { value: 'disagreement', label: '分歧优先' }, { value: 'borderline', label: '边界样本优先' },
                ]}
              />
            </Form.Item>
            {props.value.calibrator_rule.strategy !== 'all' && (
              <Form.Item label="采样率">
                <InputNumber
                  value={props.value.calibrator_rule.sample_rate}
                  onUpdate:value={(val: number) => setCalibratorRule({ sample_rate: val })}
                  min={0}
                  max={1}
                  step={0.1}
                  style={{ width: '160px' }}
                />
              </Form.Item>
            )}
          </div>
          <div style={g2}>
            <Form.Item v-slots={{ label: () => infoLabel('每对最大样本数', '每对最多校准多少条') }}>
              <InputNumber
                value={props.value.calibrator_rule.max_items_per_pair}
                onUpdate:value={(val: number | undefined) => setCalibratorRule({ max_items_per_pair: val })}
                min={1}
                style={{ width: '160px' }}
                placeholder="不限"
              />
            </Form.Item>
            {(props.value.calibrator_rule.strategy === 'random' || props.value.calibrator_rule.strategy === 'stratified') && (
              <Form.Item label="随机种子">
                <InputNumber
                  value={props.value.calibrator_rule.seed}
                  onUpdate:value={(val: number | undefined) => setCalibratorRule({ seed: val })}
                  style={{ width: '160px' }}
                  placeholder="可选"
                />
              </Form.Item>
            )}
          </div>
          {props.value.calibrator_rule.strategy === 'stratified' && (
            <Form.Item label="分组维度">
              <Select
                value={props.value.calibrator_rule.stratify_by}
                onUpdate:value={(val: string[]) => setCalibratorRule({ stratify_by: val })}
                mode="tags"
                placeholder="输入字段名后按回车添加"
                tokenSeparators={[',', ' ']}
              />
            </Form.Item>
          )}
          {calibratorDependsOnPrimary(props.value.calibrator_rule.strategy) && (
            <div style={{ fontSize: '12px', color: v('--color-gray'), lineHeight: '1.5', marginTop: '-8px' }}>
              此策略需等待主评估完成后再抽取校准样本，与主评估串行执行。
            </div>
          )}
        </Form>
      </div>
    );

    // ── D-phase: expose imperative API to parent (page wrappers) ──
    //
    // Pages call ``formRef.value?.highlightPaths(['sampler.rate'],
    // 'sampler.rate')`` after applying an AI patch. The compose pattern
    // (vs. prop-driven) keeps highlight state owned by the form so a
    // subsequent re-flash of the same path retriggers the animation
    // without round-tripping through the parent.
    ctx.expose({ highlightPaths });

    onBeforeUnmount(() => {
      if (highlightTimer) clearTimeout(highlightTimer);
    });

    return () => {
      const basic = props.value.basic;
      const sampler = props.value.sampler;
      const result = props.value.result;
      const showAdvanced = props.value.show_advanced;

      // Global keyframes for the highlight flash. Single declaration —
      // every highlighted field references the same animation name.
      const flashKeyframes = `
        @keyframes experiment-form-flash {
          0% { background: rgba(108, 92, 231, 0.20); box-shadow: 0 0 0 4px rgba(108, 92, 231, 0.12); }
          100% { background: transparent; box-shadow: 0 0 0 0 transparent; }
        }
      `;

      const flashStyle = (sectionId: string) =>
        isHighlighted(sectionId)
          ? { animation: `experiment-form-flash ${HIGHLIGHT_DURATION_MS}ms ease-out` }
          : {};

      return (
        <div>
          <style>{flashKeyframes}</style>
          {/* 基本信息 */}
          <div
            id="section-basic"
            style={{ ...sectionCard, ...flashStyle('section-basic') }}
          >
            {secHead('基本信息', '实验的基础描述信息')}
            <Form layout="vertical" disabled={isReadonly.value}>
              <Form.Item label="实验名称" required>
                <Input
                  value={basic.name}
                  onUpdate:value={(val: string) => setBasic({ name: val })}
                  placeholder="输入实验名称"
                />
              </Form.Item>
              <div style={g2}>
                <Form.Item label="采样数据源" required>
                  <Select
                    value={basic.datasource}
                    onUpdate:value={(val: string | undefined) => setBasic({ datasource: val })}
                    options={datasourceOptions.value}
                    placeholder="选择采样数据源"
                  />
                </Form.Item>
                <Form.Item v-slots={{ label: () => infoLabel('评估数据源', '评估阶段加载内容的数据源，留空则与采样数据源相同') }}>
                  <Select
                    value={basic.eval_datasource}
                    onUpdate:value={(val: string | undefined) => setBasic({ eval_datasource: val })}
                    options={[{ label: '与采样数据源相同', value: undefined }, ...datasourceOptions.value]}
                    placeholder="与采样数据源相同"
                    allowClear
                  />
                </Form.Item>
              </div>
              <Form.Item label="描述">
                <Input.TextArea
                  value={basic.description}
                  onUpdate:value={(val: string) => setBasic({ description: val })}
                  rows={3}
                  placeholder="可选，描述实验目的和背景..."
                />
              </Form.Item>
            </Form>
          </div>

          {/* 采样配置 */}
          <div
            id="section-sampler"
            style={{ ...sectionCard, ...flashStyle('section-sampler') }}
          >
            {secHead('采样配置', '配置如何从数据源抽取评测样本')}

            <div style={{ fontSize: '13px', fontWeight: '600', color: v('--color-black'), marginBottom: '14px' }}>数据筛选</div>
            <Form layout="vertical" disabled={isReadonly.value}>
              <div style={g2}>
                <Form.Item v-slots={{ label: () => infoLabel('时间范围', '评测数据的起止时间') }}>
                  <DatePicker.RangePicker
                    value={sampler.time_range}
                    onUpdate:value={(val: [dayjs.Dayjs, dayjs.Dayjs] | null) => setSampler({ time_range: val })}
                    showTime
                    format="YYYY-MM-DD HH:mm:ss"
                    style={{ width: '100%' }}
                    placeholder={['开始时间', '结束时间']}
                  />
                </Form.Item>
              </div>
              <div style={g2}>
                <Form.Item v-slots={{ label: () => infoLabel('包含标签', '输入后回车确认，支持多个') }}>
                  <Select
                    value={sampler.include_tags}
                    onUpdate:value={(val: string[]) => setSampler({ include_tags: val })}
                    mode="tags"
                    placeholder="输入标签后回车"
                    tokenSeparators={[',']}
                  />
                </Form.Item>
                <Form.Item v-slots={{ label: () => infoLabel('排除标签', '输入后回车确认，支持多个') }}>
                  <Select
                    value={sampler.exclude_tags}
                    onUpdate:value={(val: string[]) => setSampler({ exclude_tags: val })}
                    mode="tags"
                    placeholder="输入标签后回车"
                    tokenSeparators={[',']}
                  />
                </Form.Item>
              </div>
              <Form.Item v-slots={{ label: () => infoLabel('元数据筛选', '字段可从下拉选择或自行输入；比较符 + 值在本地过滤 ref metadata') }}>
                {sampler.metadata_filter.map((item, idx) => (
                  <div key={item.id} style={{ display: 'flex', gap: '8px', marginBottom: '8px', alignItems: 'center', flexWrap: 'wrap' }}>
                    <AutoComplete
                      value={item.key}
                      onUpdate:value={(val: string) => {
                        const next = [...sampler.metadata_filter];
                        next[idx] = { ...next[idx], key: val };
                        setSampler({ metadata_filter: next });
                      }}
                      placeholder="字段（下拉或自定义）"
                      style={{ width: '180px' }}
                      options={refMetadataFieldOptions.value}
                      allowClear
                      filterOption={(input: string, option: { value?: string }) =>
                        String(option?.value ?? '').toLowerCase().includes(input.toLowerCase())
                      }
                    />
                    <Select
                      value={item.operator}
                      onUpdate:value={(val: string) => {
                        const next = [...sampler.metadata_filter];
                        next[idx] = { ...next[idx], operator: val };
                        setSampler({ metadata_filter: next });
                      }}
                      style={{ width: '120px' }}
                      options={metadataOperatorOptions.value}
                    />
                    <Input
                      value={item.value}
                      onUpdate:value={(val: string) => {
                        const next = [...sampler.metadata_filter];
                        next[idx] = { ...next[idx], value: val };
                        setSampler({ metadata_filter: next });
                      }}
                      placeholder="值"
                      style={{ width: '200px' }}
                    />
                    {!isReadonly.value && (
                      <MinusCircleOutlined style={{ color: v('--color-gray'), cursor: 'pointer', fontSize: '14px' }} onClick={() => removeMetadataRow(item.id)} />
                    )}
                  </div>
                ))}
                {!isReadonly.value && (
                  <Button type="dashed" onClick={addMetadataRow} icon={<PlusOutlined />} size="small" style={{ width: '240px' }}>添加筛选条件</Button>
                )}
              </Form.Item>
              {!isReadonly.value && (
                <div style={{ display: 'flex', alignItems: 'center', gap: '12px', marginTop: '4px' }}>
                  <Button
                    size="small"
                    icon={<ExperimentOutlined />}
                    loading={trySampleLoading.value}
                    onClick={handleTrySample}
                    style={{ borderRadius: '6px' }}
                  >
                    试筛选
                  </Button>
                  <span style={{ fontSize: '12px', color: v('--color-gray') }}>随机获取一条符合条件的数据，预览可用的标签和元数据字段</span>
                </div>
              )}
            </Form>

            <div style={{ height: '1px', background: v('--color-border'), margin: '20px 0' }} />
            <div style={{ fontSize: '13px', fontWeight: '600', color: v('--color-black'), marginBottom: '14px' }}>采样策略</div>
            <Form layout="vertical" disabled={isReadonly.value}>
              <div style={g3}>
                <Form.Item v-slots={{ label: () => infoLabel('采样策略', '选择如何从数据源中抽取评测样本') }}>
                  <Select
                    value={sampler.strategy}
                    onUpdate:value={(val: string) => setSampler({ strategy: val })}
                    options={STRATEGY_OPTIONS}
                  />
                </Form.Item>
                <Form.Item v-slots={{ label: () => infoLabel('最大样本数', `上限 ${MAX_ITEMS_UPPER_LIMIT.toLocaleString()}`) }}>
                  <InputNumber
                    value={sampler.max_items}
                    onUpdate:value={(val: number | undefined) => setSampler({ max_items: val })}
                    min={1}
                    max={MAX_ITEMS_UPPER_LIMIT}
                    style={{ width: '100%' }}
                    placeholder="不限"
                  />
                </Form.Item>
                {sampler.strategy !== 'all' && (
                  <Form.Item label="采样率">
                    <InputNumber
                      value={sampler.sample_rate}
                      onUpdate:value={(val: number) => setSampler({ sample_rate: val })}
                      min={0}
                      max={1}
                      step={0.1}
                      style={{ width: '100%' }}
                    />
                  </Form.Item>
                )}
              </div>
              {sampler.strategy && <div style={{ fontSize: '12px', color: v('--color-gray'), lineHeight: '1.5', marginTop: '-8px', marginBottom: '12px' }}>{STRATEGY_DESC[sampler.strategy]}</div>}
              <div style={g2}>
                {(sampler.strategy === 'random' || sampler.strategy === 'failure_biased') && (
                  <Form.Item v-slots={{ label: () => infoLabel('随机种子', '相同 seed 可复现') }}>
                    <InputNumber
                      value={sampler.seed}
                      onUpdate:value={(val: number | undefined) => setSampler({ seed: val })}
                      style={{ width: '160px' }}
                      placeholder="可选"
                    />
                  </Form.Item>
                )}
                {sampler.strategy === 'stratified' && (
                  <Form.Item v-slots={{ label: () => infoLabel('分组维度', '指定用于分组均衡采样的元数据字段名') }}>
                    <Select
                      value={sampler.stratify_by}
                      onUpdate:value={(val: string[]) => setSampler({ stratify_by: val })}
                      mode="tags"
                      placeholder="输入字段名后按回车添加"
                      tokenSeparators={[',', ' ']}
                    />
                  </Form.Item>
                )}
              </div>
            </Form>
          </div>

          {/* 评估器 */}
          <div
            id="section-evaluators"
            style={{ ...sectionCard, ...flashStyle('section-evaluators') }}
          >
            {secHead(
              '评估器',
              isReadonly.value ? '每行为一组评估对，点击展开查看详情' : '每行为一组评估对，点击展开编辑',
              !isReadonly.value ? (
                <Button type="primary" ghost size="small" icon={<PlusOutlined />} onClick={addPair}
                  style={{ borderRadius: '6px', fontWeight: '500' }}>添加评估对</Button>
              ) : undefined,
            )}
            {props.value.pairs.length > 0 && (
              <div style={{
                display: 'flex', alignItems: 'center', fontSize: '12px', color: 'var(--color-gray)', fontWeight: '500',
                padding: '8px 12px', marginBottom: '8px',
                background: '#FAFAFC', borderRadius: 'var(--radius-md)',
              }}>
                <span style={{ width: '34px', flexShrink: '0' }}>#</span>
                <span style={{ flex: '1' }}>评估器</span>
                <span style={{ width: COL_TYPE, flexShrink: '0', paddingLeft: '6px' }}>评估类型</span>
                <span style={{ flex: '1' }}>校准器</span>
                <span style={{ width: COL_TYPE, flexShrink: '0', paddingLeft: '6px' }}>校准类型</span>
                <span style={{ width: COL_SCORE, flexShrink: '0', paddingLeft: '6px' }}>评分名称</span>
                <span style={{ width: COL_AGREE, flexShrink: '0', textAlign: 'center' }}>一致性</span>
                <span style={{ width: colActionWidth(), flexShrink: '0', textAlign: 'right', paddingRight: '6px' }}>{isReadonly.value ? '' : '操作'}</span>
              </div>
            )}

            {props.value.pairs.length === 0 && (
              <div
                style={{
                  textAlign: 'center',
                  padding: isReadonly.value ? '32px 16px' : '36px 16px',
                  borderRadius: 'var(--radius-md)',
                  border: `1px dashed ${v('--color-border')}`,
                  background: '#FAFAFC',
                  cursor: isReadonly.value ? 'default' : 'pointer',
                  transition: 'border-color 0.2s, background 0.2s',
                }}
                onClick={() => { if (!isReadonly.value) addPair(); }}
              >
                <div style={{ fontSize: '24px', lineHeight: 1, marginBottom: '8px', color: isReadonly.value ? 'rgba(0,0,0,0.12)' : v('--color-primary'), opacity: isReadonly.value ? 1 : 0.5 }}>+</div>
                <div style={{ fontSize: 'var(--text-sm)', color: v('--color-gray') }}>
                  {isReadonly.value ? '暂无评估对' : '暂无评估对，点击此处或右上角「添加评估对」开始配置'}
                </div>
              </div>
            )}

            {props.value.pairs.map((p, i) => renderPairRow(p, i))}

            {hasAnyCalibrator() && renderCalibratorSamplingRule()}
          </div>

          {/* 结果配置 */}
          <div
            id="section-result"
            style={{ ...sectionCard, ...flashStyle('section-result') }}
          >
            {secHead('结果配置', '评估结果的汇总和分析方式')}
            <Form layout="vertical" disabled={isReadonly.value}>
              <Form.Item label="启用分析报告">
                <Switch
                  checked={result.enable_analyzer}
                  onUpdate:checked={(val: boolean) => setResult({ enable_analyzer: val })}
                />
                <span style={{ marginLeft: '8px', fontSize: '12px', color: v('--color-gray') }}>
                  开启后，pipeline 完成时会调用 analyzer agent 生成分析报告
                </span>
              </Form.Item>
              {result.enable_analyzer && (
                <Form.Item
                  v-slots={{
                    label: () => (
                      <span style={{ display: 'inline-flex', alignItems: 'center', gap: '4px' }}>
                        附加指令（可选）
                        <Tooltip title="自由文本，会附加在 analyzer 的 system prompt 之后；系统级约束（输出格式、advisory only、引用规范）不可被覆盖。留空则使用默认 prompt。">
                          <InfoCircleOutlined style={{ color: v('--color-gray'), fontSize: '13px' }} />
                        </Tooltip>
                      </span>
                    ),
                  }}
                >
                  <Input.TextArea
                    value={result.analyzer_instructions}
                    onUpdate:value={(val: string) => setResult({ analyzer_instructions: val })}
                    rows={4}
                    maxlength={2000}
                    showCount
                    placeholder="例：用中文输出；重点关注 P0 alert 失败；按 evaluator 维度分组案例…"
                    style={{ fontSize: '13px' }}
                  />
                </Form.Item>
              )}
            </Form>
            <a style={{ display: 'inline-flex', alignItems: 'center', gap: '4px', fontSize: '12px', color: v('--color-primary'), cursor: 'pointer', userSelect: 'none', marginTop: '8px' }}
              onClick={() => { setShowAdvanced(!showAdvanced); }}>
              <DownOutlined style={{ fontSize: '10px', transition: 'transform 0.2s', transform: showAdvanced ? 'rotate(0)' : 'rotate(-90deg)' }} />
              {showAdvanced ? '收起高级设置' : '展开高级设置'}
            </a>
            {showAdvanced && (
              <div style={{ marginTop: '16px', paddingTop: '16px', borderTop: `1px solid ${v('--color-border')}` }}>
                <Form layout="vertical" disabled={isReadonly.value}>
                  <div style={{ fontSize: '13px', fontWeight: '500', color: v('--color-black'), marginBottom: '12px' }}>阶段超时</div>
                  <div style={{ display: 'grid', gridTemplateColumns: 'repeat(5, 1fr)', gap: '0 12px' }}>
                    <Form.Item label="采样（分钟）">
                      <InputNumber
                        value={result.phase_timeouts.sample_min}
                        onUpdate:value={(val: number) => setResultPhaseTimeouts({ sample_min: val })}
                        min={1}
                        style={{ width: '100%' }}
                      />
                    </Form.Item>
                    <Form.Item label="评估/校准（分钟）">
                      <InputNumber
                        value={result.phase_timeouts.eval_min}
                        onUpdate:value={(val: number) => setResultPhaseTimeouts({ eval_min: val })}
                        min={1}
                        style={{ width: '100%' }}
                      />
                    </Form.Item>
                    <Form.Item label="人审（天）">
                      <InputNumber
                        value={result.phase_timeouts.review_days}
                        onUpdate:value={(val: number) => setResultPhaseTimeouts({ review_days: val })}
                        min={1}
                        style={{ width: '100%' }}
                      />
                    </Form.Item>
                    <Form.Item label="结果（分钟）">
                      <InputNumber
                        value={result.phase_timeouts.result_min}
                        onUpdate:value={(val: number) => setResultPhaseTimeouts({ result_min: val })}
                        min={1}
                        style={{ width: '100%' }}
                      />
                    </Form.Item>
                    <Form.Item label="分析（分钟）">
                      <InputNumber
                        value={result.phase_timeouts.analyze_min}
                        onUpdate:value={(val: number) => setResultPhaseTimeouts({ analyze_min: val })}
                        min={1}
                        style={{ width: '100%' }}
                      />
                    </Form.Item>
                  </div>
                </Form>
              </div>
            )}
          </div>

          {/* ── Preview Drawer Toggle ──
              Edge-attached "tab" form: half-rounded vertical strip at
              right:0, doesn't impinge on page content. Auto-hidden when
              the parent page wrapper signals the AI panel is open
              (avoids two right-side drawers colliding); the parent
              communicates this via the global ``__experimentAiPanelOpen``
              flag set on body — see create-page / edit-page. */}
          {!isReadonly.value && !props.aiPanelOpen && (
            <div
              onClick={() => { previewDrawerOpen.value = !previewDrawerOpen.value; }}
              style={{
                position: 'fixed',
                right: '0',
                top: 'calc(50% + 12px)',
                zIndex: 1001,
                width: '32px',
                height: '64px',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                background: previewDrawerOpen.value
                  ? '#6C5CE7'
                  : 'rgba(108,92,231,0.85)',
                color: '#fff',
                borderRadius: '8px 0 0 8px',
                cursor: 'pointer',
                boxShadow: '-2px 0 8px rgba(0,0,0,0.10)',
                transition: 'background 0.2s, box-shadow 0.2s',
              }}
              onMouseenter={(e: MouseEvent) => {
                (e.currentTarget as HTMLElement).style.background = '#6C5CE7';
              }}
              onMouseleave={(e: MouseEvent) => {
                if (previewDrawerOpen.value) return;
                (e.currentTarget as HTMLElement).style.background = 'rgba(108,92,231,0.85)';
              }}
              title={previewDrawerOpen.value ? '收起预览' : '打开预览'}
            >
              <EyeOutlined style={{ fontSize: '14px' }} />
              {(trySampleResult.value || dryRunResult.value) && (
                <span style={{
                  position: 'absolute', top: '6px', right: '5px',
                  width: '7px', height: '7px', borderRadius: '50%',
                  background: '#52c41a', border: '1px solid #fff',
                }} />
              )}
            </div>
          )}

          {/* ── Preview Drawer (试筛选 + 试跑) ─────────────────── */}
          <Drawer
            open={previewDrawerOpen.value}
            title={null}
            placement="right"
            width={580}
            onClose={() => { previewDrawerOpen.value = false; }}
            v-slots={{
              title: () => (
                <Tabs
                  activeKey={previewDrawerTab.value}
                  onUpdate:activeKey={(tab: 'sample' | 'dryrun') => { previewDrawerTab.value = tab; }}
                  size="small"
                  style={{ marginBottom: '-16px' }}
                >
                  <Tabs.TabPane key="sample" tab={trySampleResult.value ? '数据预览' : '数据预览 (无数据)'} />
                  <Tabs.TabPane key="dryrun" tab={dryRunResult.value ? `评估试跑 — ${dryRunEvaluatorLabel.value}` : '评估试跑 (无数据)'} />
                </Tabs>
              ),
            }}
          >
            {/* ── Tab: 数据预览 ── */}
            {previewDrawerTab.value === 'sample' && (() => {
              if (trySampleLoading.value) return <div style={{ textAlign: 'center', padding: '60px 0' }}><Spin /></div>;
              if (!trySampleResult.value) return <div style={{ textAlign: 'center', padding: '60px 0', fontSize: '13px', color: '#8c8c8c' }}>暂无数据，请点击「试筛选」获取</div>;
              const r = trySampleResult.value;
              const previewTags = r.tags;
              const previewMetadata = r.metadata;
              const isStratified = sampler.strategy === 'stratified';
              const stratifySet = new Set(sampler.stratify_by);
              const filterKeySet = new Set(sampler.metadata_filter.map((f: MetadataFilterRow) => f.key));

              const usageBadge = (label: string, color: string, key: string) => (
                <Tag key={key} color={color} style={{ margin: 0, fontSize: '10px', lineHeight: '16px', padding: '0 5px', borderRadius: '3px' }}>{label}</Tag>
              );

              const fieldRow = (field: string, value: any, usages: string[]) => {
                const inStratify = isStratified && stratifySet.has(field);
                return (
                  <div key={field} style={{ display: 'flex', alignItems: 'baseline', gap: '8px', padding: '6px 0', borderBottom: '1px solid #f5f5f5' }}>
                    <span style={{ width: '130px', flexShrink: 0, fontWeight: '500', fontSize: '12px', color: inStratify ? '#6C5CE7' : '#333', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                      {field}
                      {inStratify && <span style={{ marginLeft: '4px' }}>{usageBadge('已分组', 'purple', `${field}-stratified`)}</span>}
                    </span>
                    <span style={{ flex: 1, fontSize: '12px', color: '#8c8c8c', wordBreak: 'break-all', minWidth: 0 }}>
                      {value == null ? <span style={{ color: '#d9d9d9' }}>—</span> : typeof value === 'object' ? JSON.stringify(value) : String(value)}
                    </span>
                    <span style={{ flexShrink: 0, display: 'flex', gap: '4px', flexWrap: 'wrap' }}>
                      {usages.map((u, idx) => {
                        if (u === '筛选') return usageBadge(filterKeySet.has(field) ? '已用于筛选' : '可筛选', filterKeySet.has(field) ? 'blue' : 'default', `${field}-filter-${idx}`);
                        if (u === '分组') return usageBadge('可分组', 'default', `${field}-stratify-${idx}`);
                        return usageBadge(u, 'default', `${field}-${u}-${idx}`);
                      })}
                    </span>
                  </div>
                );
              };

              return (
                <div>
                  <div style={{ fontSize: '12px', color: '#8c8c8c', marginBottom: '12px' }}>
                    record_id: <span style={{ color: '#333', fontWeight: '500' }}>{r.record_id}</span>
                    {r.start_time && <span style={{ marginLeft: '12px' }}>{dayjs(r.start_time).format('YYYY-MM-DD HH:mm:ss')}</span>}
                  </div>

                  <div style={{ display: 'flex', alignItems: 'center', gap: '8px', padding: '4px 0 8px', borderBottom: '1px solid #e8e8e8', fontSize: '11px', color: '#8c8c8c', fontWeight: '500', textTransform: 'uppercase', letterSpacing: '0.3px' }}>
                    <span style={{ width: '130px', flexShrink: 0 }}>字段</span>
                    <span style={{ flex: 1 }}>示例值</span>
                    <span style={{ flexShrink: 0, width: '120px', textAlign: 'right' }}>可用于</span>
                  </div>

                  {fieldRow('start_time', r.start_time ? dayjs(r.start_time).format('YYYY-MM-DD HH:mm:ss') : null, ['分组'])}

                  <div style={{ display: 'flex', alignItems: 'baseline', gap: '8px', padding: '6px 0', borderBottom: '1px solid #f5f5f5' }}>
                    <span style={{ width: '130px', flexShrink: 0, fontWeight: '500', fontSize: '12px', color: (isStratified && stratifySet.has('tags')) ? '#6C5CE7' : '#333' }}>
                      tags
                      {isStratified && stratifySet.has('tags') && <span style={{ marginLeft: '4px' }}>{usageBadge('已分组', 'purple', 'tags-stratified')}</span>}
                    </span>
                    <span style={{ flex: 1, display: 'flex', flexWrap: 'wrap', gap: '4px', minWidth: 0 }}>
                      {previewTags.length > 0
                        ? previewTags.map((t: string) => (
                          <Tag key={t} style={{ margin: 0, fontSize: '11px', borderRadius: '4px' }}
                            color={sampler.include_tags.includes(t) ? 'green' : sampler.exclude_tags.includes(t) ? 'red' : 'default'}>
                            {t}
                          </Tag>
                        ))
                        : <span style={{ fontSize: '12px', color: '#d9d9d9' }}>—</span>}
                    </span>
                    <span style={{ flexShrink: 0, display: 'flex', gap: '4px' }}>
                      {usageBadge('筛选', 'cyan', 'tags-filter')}
                      {usageBadge('分组', 'default', 'tags-stratify')}
                    </span>
                  </div>

                  {Object.entries(previewMetadata).filter(([k]) => !k.startsWith('_')).map(([k, val]) =>
                    fieldRow(k, val, ['筛选', '分组']),
                  )}

                  {previewMetadata._trace_failed !== undefined && fieldRow('_trace_failed', String(previewMetadata._trace_failed), ['失败偏向采样'])}

                  {isStratified && (
                    <div style={{ marginTop: '14px', padding: '8px 12px', borderRadius: '6px', background: 'rgba(108,92,231,0.04)', fontSize: '12px', color: '#6C5CE7', lineHeight: '1.5' }}>
                      <InfoCircleOutlined style={{ marginRight: '4px' }} />
                      当前为分组均衡采样，「分组维度」可填写: <strong>tags</strong>、<strong>start_time</strong> 或上方任意 metadata key
                    </div>
                  )}
                  {sampler.strategy === 'failure_biased' && (
                    <div style={{ marginTop: '14px', padding: '8px 12px', borderRadius: '6px', background: 'rgba(250,173,20,0.06)', fontSize: '12px', color: '#d48806', lineHeight: '1.5' }}>
                      <InfoCircleOutlined style={{ marginRight: '4px' }} />
                      失败偏向采样依据 <strong>_trace_failed</strong> 字段判断，数据源会自动计算此标记
                    </div>
                  )}
                </div>
              );
            })()}

            {/* ── Tab: 评估试跑 ── */}
            {previewDrawerTab.value === 'dryrun' && (() => {
              if (dryRunLoading.value) return <div style={{ textAlign: 'center', padding: '60px 0' }}><Spin /></div>;
              if (!dryRunResult.value) return <div style={{ textAlign: 'center', padding: '60px 0', fontSize: '13px', color: '#8c8c8c' }}>暂无数据，请在评估器中点击「试跑」</div>;
              const r = dryRunResult.value;
              const hasStep2 = !!r.step2_selected;
              const hasStep3 = r.step3_judgment !== undefined && r.step3_judgment !== null;

              const jsonBlock = (data: any, maxH = '280px') => (
                <pre style={{
                  background: '#f6f6f9', border: '1px solid #EEEEF2', borderRadius: '8px',
                  padding: '12px 16px', fontSize: '12px', fontFamily: 'var(--font-mono, monospace)',
                  lineHeight: '1.6', maxHeight: maxH, overflow: 'auto', margin: '0',
                  whiteSpace: 'pre-wrap', wordBreak: 'break-all',
                }}>
                  {typeof data === 'string' ? data : JSON.stringify(data, null, 2)}
                </pre>
              );

              const stepBadge = (n: number, ok: boolean, err?: string | null) => (
                <span style={{
                  display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
                  width: '22px', height: '22px', borderRadius: '50%',
                  fontSize: '11px', fontWeight: '700', color: '#fff',
                  background: err ? '#ff4d4f' : ok ? '#52c41a' : '#d9d9d9',
                }}>{n}</span>
              );

              const fieldTag = (ok: boolean, err?: string | null) => {
                if (err) return <Tag color="red" style={{ margin: 0, fontSize: '11px' }}>失败</Tag>;
                if (ok) return <Tag color="green" style={{ margin: 0, fontSize: '11px' }}>成功</Tag>;
                return <Tag style={{ margin: 0, fontSize: '11px' }}>未执行</Tag>;
              };

              return (
                <div style={{ display: 'flex', flexDirection: 'column', gap: '20px' }}>
                  {/* Datasource lookup error — surfaces failures from the
                      previously-numbered "加载数据" step (e.g. unknown
                      datasource, no matching records, query crash). The
                      step itself was removed because the lazy resolver
                      model means there's no full record to preview;
                      we only need a place for its error. */}
                  {r.step1_error && (
                    <Alert type="error" showIcon message={r.step1_error} />
                  )}

                  {/* Step 1 — selector extraction */}
                  {hasStep2 && (
                    <div>
                      <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginBottom: '10px' }}>
                        {stepBadge(1, true, (r.step2_selected?.input?.error || r.step2_selected?.output?.error) || null)}
                        <span style={{ fontSize: '14px', fontWeight: '600', color: '#333' }}>选择器提取</span>
                      </div>
                      <div style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}>
                        {r.step2_selected?.input && (
                          <div>
                            <div style={{ display: 'flex', alignItems: 'center', gap: '6px', marginBottom: '6px' }}>
                              <span style={{ fontSize: '12px', fontWeight: '600', color: '#555' }}>Input</span>
                              <Tag color={r.step2_selected.input.error ? 'red' : 'green'} style={{ margin: 0, fontSize: '10px', padding: '0 6px' }}>{r.step2_selected.input.path}</Tag>
                            </div>
                            {r.step2_selected.input.error
                              ? <Alert type="error" showIcon message={r.step2_selected.input.error} />
                              : jsonBlock(r.step2_selected.input.value, '160px')
                            }
                          </div>
                        )}
                        {r.step2_selected?.output && (
                          <div>
                            <div style={{ display: 'flex', alignItems: 'center', gap: '6px', marginBottom: '6px' }}>
                              <span style={{ fontSize: '12px', fontWeight: '600', color: '#555' }}>Output</span>
                              <Tag color={r.step2_selected.output.error ? 'red' : 'green'} style={{ margin: 0, fontSize: '10px', padding: '0 6px' }}>{r.step2_selected.output.path}</Tag>
                            </div>
                            {r.step2_selected.output.error
                              ? <Alert type="error" showIcon message={r.step2_selected.output.error} />
                              : jsonBlock(r.step2_selected.output.value, '160px')
                            }
                          </div>
                        )}
                      </div>
                    </div>
                  )}

                  {/* Step 2 — execute evaluator */}
                  {hasStep3 && (
                    <div>
                      <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginBottom: '10px' }}>
                        {stepBadge(2, !r.step3_judgment?.error, r.step3_judgment?.error)}
                        <span style={{ fontSize: '14px', fontWeight: '600', color: '#333' }}>执行评审</span>
                        {fieldTag(!r.step3_judgment?.error, r.step3_judgment?.error)}
                      </div>
                      {r.step3_judgment?.error && <Alert type="error" showIcon message={r.step3_judgment.error} style={{ marginBottom: '10px' }} />}
                      {r.step3_judgment?.score && (
                        <div style={{ display: 'flex', gap: '14px', flexWrap: 'wrap', marginBottom: '10px' }}>
                          <div style={{ padding: '12px 18px', borderRadius: '10px', background: '#f0f5ff', border: '1px solid #d6e4ff', minWidth: '100px' }}>
                            <div style={{ fontSize: '11px', color: '#8c8c8c', marginBottom: '4px' }}>评分</div>
                            <div style={{ fontSize: '20px', fontWeight: '700', color: '#1890ff' }}>{String(r.step3_judgment.score.value ?? '-')}</div>
                            <div style={{ fontSize: '11px', color: '#aaa', marginTop: '2px' }}>{r.step3_judgment.score.name} ({r.step3_judgment.score.data_type})</div>
                          </div>
                          {r.step3_judgment.reasoning && (
                            <div style={{ flex: 1, minWidth: '200px', padding: '12px 16px', borderRadius: '10px', background: '#f6f6f9', border: '1px solid #EEEEF2' }}>
                              <div style={{ fontSize: '11px', color: '#8c8c8c', marginBottom: '6px' }}>推理过程</div>
                              <div style={{ fontSize: '13px', color: '#333', lineHeight: '1.7', maxHeight: '160px', overflow: 'auto', whiteSpace: 'pre-wrap' }}>{r.step3_judgment.reasoning}</div>
                            </div>
                          )}
                        </div>
                      )}
                      {r.step3_judgment?.metadata && Object.keys(r.step3_judgment.metadata).length > 0 && (
                        <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
                          {Object.entries(r.step3_judgment.metadata).map(([k, val]) => (
                            <Tag key={k} style={{ margin: 0, fontSize: '11px' }}>{k}: {String(val)}</Tag>
                          ))}
                        </div>
                      )}
                    </div>
                  )}

                  {!hasStep3 && hasStep2 && (
                    <div style={{ padding: '12px 16px', borderRadius: '8px', background: '#fffbe6', border: '1px solid #ffe58f', fontSize: '12px', color: '#d48806' }}>
                      <InfoCircleOutlined style={{ marginRight: '4px' }} />
                      评估器配置不完整或为人工类型，已跳过执行步骤
                    </div>
                  )}
                </div>
              );
            })()}
          </Drawer>

          <style>{`
            .slide-down-enter-active, .slide-down-leave-active { transition: all 0.28s cubic-bezier(0.4,0,0.2,1); overflow: hidden; }
            .slide-down-enter-from, .slide-down-leave-to { opacity: 0; max-height: 0; padding-top: 0 !important; padding-bottom: 0 !important; }
            .slide-down-enter-to, .slide-down-leave-from { opacity: 1; max-height: 2000px; }
            .eval-pair-row { transition: background 0.2s, box-shadow 0.2s; }
            .eval-pair-row:hover { background: rgba(108,92,231,0.03) !important; }
            .eval-pair-row:active { background: rgba(108,92,231,0.06) !important; }
            .eval-detail-tabs .ant-tabs-nav { margin-bottom: 0 !important; background: #f2f1f6; border-radius: 8px; padding: 3px; display: inline-flex; }
            .eval-detail-tabs .ant-tabs-nav::before { display: none !important; }
            .eval-detail-tabs .ant-tabs-nav-list { gap: 2px; }
            .eval-detail-tabs .ant-tabs-tab { padding: 5px 14px !important; font-size: 13px !important; font-weight: 500 !important; border-radius: 6px !important; margin: 0 !important; transition: all 0.2s !important; color: #999 !important; }
            .eval-detail-tabs .ant-tabs-tab:hover { color: #555 !important; background: rgba(255,255,255,0.5); }
            .eval-detail-tabs .ant-tabs-tab-active { background: #fff !important; box-shadow: 0 1px 3px rgba(0,0,0,0.08); }
            .eval-detail-tabs .ant-tabs-tab-active .ant-tabs-tab-btn { color: #333 !important; }
            .eval-detail-tabs .ant-tabs-ink-bar { display: none !important; }
          `}</style>
        </div>
      );
    };
  },
});

// Re-export for backwards compatibility — pages import these from
// here in C3 wrappers.
export { makeEmptyPair };
