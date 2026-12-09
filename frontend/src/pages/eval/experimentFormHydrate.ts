import dayjs from 'dayjs';
import customParseFormat from 'dayjs/plugin/customParseFormat';
import localeData from 'dayjs/plugin/localeData';
import weekOfYear from 'dayjs/plugin/weekOfYear';
import weekYear from 'dayjs/plugin/weekYear';
import weekday from 'dayjs/plugin/weekday';

import type { ExperimentFormValue } from './components/ExperimentForm';
import {
  makeEmptyEvaluator,
  type EvaluatorFormValues,
} from './components/EvaluatorForm';

dayjs.extend(customParseFormat);
dayjs.extend(weekday);
dayjs.extend(localeData);
dayjs.extend(weekOfYear);
dayjs.extend(weekYear);

/** One metadata filter row in the experiment form (stable ``id`` for list keys). */
export type MetadataFilterRow = {
  id: string;
  key: string;
  operator: string;
  value: string;
};

export function newMetadataFilterRow(
  partial?: Partial<Pick<MetadataFilterRow, 'key' | 'operator' | 'value'>>,
): MetadataFilterRow {
  return {
    id: crypto.randomUUID(),
    key: '',
    operator: 'eq',
    value: '',
    ...partial,
  };
}

export interface AgreementConfig {
  method: string | undefined;
  min_samples: number;
  threshold_operator: string | undefined;
  threshold_value: number | undefined;
}

export interface EvalPair {
  evaluator: EvaluatorFormValues;
  enableCalibrator: boolean;
  calibrator: EvaluatorFormValues;
  enableAgreement: boolean;
  agreement: AgreementConfig;
  activeTab: string;
}

export function makeEmptyPair(index: number, defaultTarget = 'trace'): EvalPair {
  return {
    evaluator: makeEmptyEvaluator(index, defaultTarget),
    enableCalibrator: false,
    calibrator: makeEmptyEvaluator(index + 1000, defaultTarget),
    enableAgreement: false,
    agreement: {
      method: undefined,
      min_samples: 30,
      threshold_operator: undefined,
      threshold_value: undefined,
    },
    activeTab: 'evaluator',
  };
}

/** Normalize a leaf selector (jsonpath | agent) coming from the
 * backend. Treats unknown / malformed shapes as "jsonpath with empty
 * path" so the form still renders — the user can fix it visually
 * rather than getting a silent 500 from the validator later. */
export function mapLeafSelector(raw: any, side: 'input' | 'output') {
  if (raw && raw.kind === 'agent') {
    return {
      kind: 'agent' as const,
      instruction: typeof raw.instruction === 'string' ? raw.instruction : '',
      ...(raw.model ? { model: String(raw.model) } : {}),
    };
  }
  // Default: jsonpath. Preserves legacy ``input_selector`` / ``output_selector``
  // shape that older specs used before the unified discriminator union.
  const path =
    (raw && typeof raw.path === 'string' && raw.path)
    || (side === 'input' ? '$.input' : '$.output');
  return { kind: 'jsonpath' as const, path };
}

export function mapEvaluator(ev: any): EvaluatorFormValues {
  const rawSelectors = ev.selectors ?? {};
  const isUnified = rawSelectors?.kind === 'unified_agent';

  const { input_selector: _ignoreIn, output_selector: _ignoreOut, ...rest } = ev;
  void _ignoreIn;
  void _ignoreOut;

  let selectors: EvaluatorFormValues['selectors'];
  if (isUnified) {
    selectors = {
      kind: 'unified_agent',
      instruction:
        typeof rawSelectors.instruction === 'string' ? rawSelectors.instruction : '',
      ...(rawSelectors.model ? { model: String(rawSelectors.model) } : {}),
    };
  } else {
    selectors = {
      kind: 'paired',
      input: mapLeafSelector(rawSelectors?.input ?? ev.input_selector, 'input'),
      output: mapLeafSelector(rawSelectors?.output ?? ev.output_selector, 'output'),
    };
  }

  const evaluator_id =
    rest.evaluator_id || `eval_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;

  return {
    ...rest,
    evaluator_id,
    selectors,
    prompt: ev.prompt
      ? {
          ...ev.prompt,
          output_schema:
            typeof ev.prompt.output_schema === 'string'
              ? ev.prompt.output_schema
              : JSON.stringify(ev.prompt.output_schema ?? {}, null, 2),
        }
      : undefined,
  };
}

export interface HydrateTargets {
  basicForm: { name: string; description: string; datasource: string | undefined; eval_datasource: string | undefined };
  samplerForm: {
    strategy: string;
    sample_rate: number;
    max_items: number | undefined;
    seed: number | undefined;
    stratify_by: string[];
    include_tags: string[];
    exclude_tags: string[];
    time_range: [dayjs.Dayjs, dayjs.Dayjs] | null;
    metadata_filter: MetadataFilterRow[];
  };
  evalPairs: { value: EvalPair[] };
  calibratorRule: {
    strategy: string;
    sample_rate: number;
    max_items_per_pair: number | undefined;
    stratify_by: string[];
    seed: number | undefined;
    metadata_filters: { field: string; operator: string; value: string }[];
    borderline_config: { threshold: number | undefined; margin: number; borderline_values: string[] };
  };
  resultForm: {
    enable_analyzer: boolean;
    /** Free-form instructions appended to the analyzer's system prompt
     * (lifesaver ``AnalyzerSpec.instructions``, max 2000 chars).
     * Empty string is a valid value — means "use defaults". */
    analyzer_instructions: string;
    phase_timeouts: Record<string, number>;
  };
  showAdvanced: { value: boolean };
}

export function hydrateExperimentForm(exp: any, targets: HydrateTargets): void {
  const spec = exp.spec ?? {};
  const sampler = spec.sampler ?? {};
  const query = sampler.query ?? {};

  targets.basicForm.name = exp.name ?? '';
  targets.basicForm.description = exp.description ?? '';
  targets.basicForm.datasource = exp.sample_datasource || exp.datasource;
  targets.basicForm.eval_datasource = exp.eval_datasource || undefined;

  const timeRange =
    query.time_range?.start && query.time_range?.end
      ? ([dayjs(query.time_range.start), dayjs(query.time_range.end)] as [dayjs.Dayjs, dayjs.Dayjs])
      : null;

  Object.assign(targets.samplerForm, {
    strategy: sampler.strategy || 'all',
    sample_rate: sampler.sample_rate ?? 1.0,
    max_items: sampler.max_items,
    seed: sampler.seed,
    stratify_by: sampler.stratify_by ?? [],
    include_tags: query.include_tags ?? [],
    exclude_tags: query.exclude_tags ?? [],
    time_range: timeRange,
    metadata_filter: (() => {
      const filters = query.metadata_filters ?? [];
      if (filters.length) {
        return filters.map((f: any) =>
          newMetadataFilterRow({
            key: f.key ?? '',
            operator: f.operator ?? 'eq',
            value: typeof f.value === 'string' ? f.value : JSON.stringify(f.value ?? ''),
          }),
        );
      }
      if (query.metadata_filter) {
        return Object.entries(query.metadata_filter).map(([k, val]) =>
          newMetadataFilterRow({
            key: k,
            operator: 'eq',
            value: typeof val === 'string' ? val : JSON.stringify(val),
          }),
        );
      }
      return [];
    })(),
  });

  const evList = (spec.evaluators ?? []).map(mapEvaluator);
  const calList = (spec.calibrators ?? []).map((c: any) => c ? mapEvaluator(c) : null);
  const agList: any[] = spec.result_spec?.agreements ?? [];

  targets.evalPairs.value = evList.map((ev: EvaluatorFormValues, i: number) => {
    const cal = calList[i] ?? undefined;
    const ag = agList.find(
      (a: any) =>
        a.primary_evaluator_id === ev.evaluator_id
        || (cal && a.calibrator_evaluator_id === cal.evaluator_id),
    );
    return {
      evaluator: ev,
      enableCalibrator: !!cal,
      calibrator: cal ?? makeEmptyEvaluator(i + 1000),
      enableAgreement: !!ag,
      agreement: ag
        ? {
            method: ag.method || undefined,
            min_samples: ag.min_samples ?? 30,
            threshold_operator: ag.threshold_operator || undefined,
            threshold_value: ag.threshold_value ?? undefined,
          }
        : {
            method: undefined,
            min_samples: 30,
            threshold_operator: undefined,
            threshold_value: undefined,
          },
      activeTab: 'evaluator',
    };
  });

  if (spec.calibrator_sampling_rule) {
    const c = spec.calibrator_sampling_rule;
    Object.assign(targets.calibratorRule, {
      strategy: c.strategy || 'random',
      sample_rate: c.sample_rate ?? 0.3,
      max_items_per_pair: c.max_items_per_pair,
      stratify_by: c.stratify_by ?? [],
      seed: c.seed,
      metadata_filters: (c.metadata_filters ?? []).map((f: any) => ({
        field: f.field ?? '',
        operator: f.operator ?? 'eq',
        value: typeof f.value === 'string' ? f.value : JSON.stringify(f.value ?? ''),
      })),
      borderline_config: {
        threshold: c.borderline_config?.threshold,
        margin: c.borderline_config?.margin ?? 0.1,
        borderline_values: c.borderline_config?.borderline_values ?? [],
      },
    });
  }

  if (spec.analyzer_spec) {
    targets.resultForm.enable_analyzer = true;
    targets.resultForm.analyzer_instructions = spec.analyzer_spec.instructions || '';
  }
  if (spec.phase_timeouts) {
    const pt = spec.phase_timeouts;
    targets.resultForm.phase_timeouts = {
      sample_min: Math.round((pt.sample_s ?? 900) / 60),
      eval_min: Math.round((pt.eval_s ?? 3600) / 60),
      review_days: Math.round((pt.review_s ?? 172800) / 86400),
      result_min: Math.round((pt.result_s ?? 120) / 60),
      analyze_min: Math.round((pt.analyze_s ?? 300) / 60),
    };
  }
  targets.showAdvanced.value = !!(
    spec.analyzer_spec
    || spec.phase_timeouts
  );
}

/** 从已有实验复制配置到创建表单（新 evaluator_id，名称加副本后缀） */
export function hydrateExperimentFormForCopy(exp: any, targets: HydrateTargets): void {
  hydrateExperimentForm(exp, targets);
  const base = (exp.name ?? '').trim();
  targets.basicForm.name = base.endsWith(' (副本)') ? base : `${base} (副本)`;
  targets.evalPairs.value = targets.evalPairs.value.map((pair, i) => {
    const evalId = makeEmptyEvaluator(i).evaluator_id;
    const calId = makeEmptyEvaluator(i + 1000).evaluator_id;
    return {
      ...pair,
      evaluator: { ...pair.evaluator, evaluator_id: evalId },
      calibrator: { ...pair.calibrator, evaluator_id: calId },
    };
  });
}

// ── Controlled-form helpers ──────────────────────────────────────────
//
// ``hydrateExperimentForm`` mutates legacy reactive holders in place.
// The ExperimentForm component owns its state via a single
// ``ExperimentFormValue`` object passed through props. The two helpers
// below bridge the two worlds:
//   - ``toExperimentFormValue`` runs ``hydrateExperimentForm`` against a
//     fresh set of plain holders, then assembles the result into an
//     ``ExperimentFormValue``. Used at page mount time.
//   - ``fromExperimentFormValue`` mirrors the spec assembly from
//     ``edit.tsx#handleSubmit`` (without the validation / network calls).
//     Used at page submit time.
//
// Both are mechanical mirrors of the existing edit.tsx logic — they
// must NOT change defaults, fix bugs, or introduce new shapes. Round-
// trip integrity is the only contract.

/** Build a fresh ``ExperimentFormValue`` with the same defaults the
 * legacy ``reactive(...)`` holders had at page mount in edit.tsx. */
export function makeEmptyExperimentFormValue(): ExperimentFormValue {
  return {
    basic: { name: '', description: '', datasource: undefined, eval_datasource: undefined },
    sampler: {
      strategy: 'all',
      sample_rate: 1.0,
      max_items: undefined,
      seed: undefined,
      stratify_by: [],
      include_tags: [],
      exclude_tags: [],
      time_range: null,
      metadata_filter: [],
    },
    pairs: [],
    calibrator_rule: {
      strategy: 'random',
      sample_rate: 0.3,
      max_items_per_pair: undefined,
      stratify_by: [],
      seed: undefined,
    },
    result: {
      enable_analyzer: false,
      analyzer_instructions: '',
      phase_timeouts: {
        sample_min: 15,
        eval_min: 60,
        review_days: 2,
        result_min: 2,
        analyze_min: 5,
      },
    },
    expanded_pair_index: null,
    show_advanced: false,
  };
}

/** Convert a lifesaver ``ExperimentResponse`` (or copy-source) into the
 * controlled-form value shape. Internally delegates to
 * ``hydrateExperimentForm`` so the conversion is mechanical and the
 * defaults match edit.tsx exactly.
 *
 * Caller picks ``forCopy`` when seeding the create form from another
 * experiment — uses ``hydrateExperimentFormForCopy`` (regenerates
 * evaluator IDs and appends "(副本)" to the name).
 */
export function toExperimentFormValue(
  exp: any,
  opts: { forCopy?: boolean } = {},
): ExperimentFormValue {
  const value = makeEmptyExperimentFormValue();

  // The legacy hydrator mutates reactive holders in place. We give it
  // plain object proxies that write through to ``value``.
  const targets: HydrateTargets = {
    basicForm: value.basic,
    samplerForm: value.sampler,
    evalPairs: { value: value.pairs },
    // The legacy ``calibratorRule`` shape carried two extra fields
    // (``metadata_filters``, ``borderline_config``) that the form UI
    // never actually exposed — they were dead state. We provide
    // throwaway slots here so hydration writes don't blow up.
    calibratorRule: {
      ...value.calibrator_rule,
      metadata_filters: [],
      borderline_config: { threshold: undefined, margin: 0.1, borderline_values: [] },
    },
    resultForm: value.result,
    showAdvanced: { value: value.show_advanced },
  };

  if (opts.forCopy) {
    hydrateExperimentFormForCopy(exp, targets);
  } else {
    hydrateExperimentForm(exp, targets);
  }

  // Re-collect the fields that may have been replaced wholesale (the
  // hydrator does ``targets.evalPairs.value = ...``, not in-place
  // mutation). For the same reason we read back the calibratorRule
  // subset — its strategy/sample_rate/etc. were Object.assign'd onto
  // the reactive holder, so they're already reflected in ``value`` only
  // if we hand the same reference. The throwaway clone above means
  // we now copy back.
  return {
    basic: { ...targets.basicForm },
    sampler: { ...targets.samplerForm },
    pairs: targets.evalPairs.value,
    calibrator_rule: {
      strategy: targets.calibratorRule.strategy,
      sample_rate: targets.calibratorRule.sample_rate,
      max_items_per_pair: targets.calibratorRule.max_items_per_pair,
      stratify_by: targets.calibratorRule.stratify_by,
      seed: targets.calibratorRule.seed,
    },
    result: {
      enable_analyzer: targets.resultForm.enable_analyzer,
      analyzer_instructions: targets.resultForm.analyzer_instructions,
      phase_timeouts: {
        sample_min:
          targets.resultForm.phase_timeouts.sample_min
          ?? value.result.phase_timeouts.sample_min,
        eval_min:
          targets.resultForm.phase_timeouts.eval_min
          ?? value.result.phase_timeouts.eval_min,
        review_days:
          targets.resultForm.phase_timeouts.review_days
          ?? value.result.phase_timeouts.review_days,
        result_min:
          targets.resultForm.phase_timeouts.result_min
          ?? value.result.phase_timeouts.result_min,
        analyze_min:
          targets.resultForm.phase_timeouts.analyze_min
          ?? value.result.phase_timeouts.analyze_min,
      },
    },
    expanded_pair_index: targets.evalPairs.value.length > 0 ? 0 : null,
    show_advanced: targets.showAdvanced.value,
  };
}

const calibratorDependsOnPrimary = (strategy: string) =>
  strategy === 'disagreement' || strategy === 'borderline';

/** Mirrors edit.tsx ``serializeSelectorSpec``. */
function serializeSelectorSpec(sel: EvaluatorFormValues['selectors']): any {
  if (sel.kind === 'unified_agent') {
    const out: any = { kind: 'unified_agent', instruction: sel.instruction ?? '' };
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
  return { kind: 'paired', input: leaf(sel.input), output: leaf(sel.output) };
}

/** Mirrors edit.tsx ``serializeEvaluator``. */
function serializeEvaluator(ev: EvaluatorFormValues): any {
  const r: any = {
    evaluator_id: ev.evaluator_id
      || `eval_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`,
    name: ev.name,
    kind: ev.kind,
    target: ev.target,
    criterion: ev.criterion,
    selectors: serializeSelectorSpec(ev.selectors),
    score_schema: { ...ev.score_schema },
  };
  if (ev.kind === 'rule' && ev.rule) r.rule = ev.rule;
  if (ev.kind === 'human') {
    if (ev.review_queue) r.review_queue = ev.review_queue;
    if (ev.review_members?.length) r.review_members = ev.review_members;
  }
  if (ev.kind === 'llm_judge' && ev.prompt) {
    let os = {};
    try { os = JSON.parse(ev.prompt.output_schema || '{}'); } catch { /* ignore */ }
    r.prompt = {
      model: ev.prompt.model,
      temperature: ev.prompt.temperature,
      system: ev.prompt.system,
      user_template: ev.prompt.user_template,
      output_schema: os,
    };
  }
  if (r.score_schema.data_type !== 'categorical') delete r.score_schema.categories;
  if (r.score_schema.data_type !== 'numeric') {
    delete r.score_schema.min_value;
    delete r.score_schema.max_value;
  }
  return r;
}

function parseMetadataValue(raw: string): any {
  const s = raw.trim();
  if (!s) return '';
  if (s === 'true') return true;
  if (s === 'false') return false;
  try { return JSON.parse(s); } catch { /* string */ }
  const n = Number(s);
  if (s !== '' && !Number.isNaN(n)) return n;
  return raw;
}

function buildMetadataFilters(
  rows: MetadataFilterRow[],
): { key: string; operator: string; value: any }[] {
  const out: { key: string; operator: string; value: any }[] = [];
  for (const item of rows) {
    const key = item.key.trim();
    if (!key) continue;
    out.push({ key, operator: item.operator || 'eq', value: parseMetadataValue(item.value) });
  }
  return out;
}

/** Convert controlled-form value → lifesaver Create/Update payload
 * fragment ``{ name, description, spec }``. Mirrors the spec-assembly
 * portion of ``edit.tsx#handleSubmit`` verbatim. Validation is the
 * caller's responsibility (page wrappers replicate the original
 * message.warning / scrollToSection flow).
 *
 * NOTE: returns ``time_range`` as ISO strings only when both ends are
 * set; the legacy submit refused to proceed otherwise. Callers should
 * validate before invoking.
 */
export function fromExperimentFormValue(value: ExperimentFormValue): {
  name: string;
  description: string;
  datasource: string | undefined;
  sample_datasource: string | undefined;
  eval_datasource: string | undefined;
  spec: Record<string, any>;
} {
  const { basic, sampler, pairs, calibrator_rule, result } = value;

  const evaluators = pairs.map((p) => serializeEvaluator(p.evaluator));
  const hasAnyCalibrator = pairs.some((p) => p.enableCalibrator);
  const calibrators = hasAnyCalibrator
    ? pairs.map((p) => p.enableCalibrator ? serializeEvaluator(p.calibrator) : null)
    : [];
  const agreements = pairs
    .filter((p) => p.enableCalibrator && p.enableAgreement)
    .map((p) => ({
      primary_evaluator_id: p.evaluator.evaluator_id,
      calibrator_evaluator_id: p.calibrator.evaluator_id,
      method: p.agreement.method || null,
      min_samples: p.agreement.min_samples,
      threshold_operator: p.agreement.threshold_operator || null,
      threshold_value: p.agreement.threshold_value ?? null,
    }));

  const metaFilters = buildMetadataFilters(sampler.metadata_filter);
  const query: any = {
    include_tags: sampler.include_tags,
    exclude_tags: sampler.exclude_tags,
  };
  if (sampler.time_range?.[0] && sampler.time_range?.[1]) {
    query.time_range = {
      start: sampler.time_range[0].toISOString(),
      end: sampler.time_range[1].toISOString(),
    };
  }
  if (metaFilters.length) query.metadata_filters = metaFilters;

  const spec: any = {
    sample_datasource: basic.datasource,
    eval_datasource: basic.eval_datasource || undefined,
    sampler: {
      strategy: sampler.strategy,
      sample_rate: sampler.sample_rate,
      max_items: sampler.max_items,
      seed: sampler.seed,
      stratify_by: sampler.stratify_by,
      query,
    },
    evaluators,
    calibrators,
  };
  if (calibrators.length > 0) {
    spec.calibrator_sampling_rule = {
      strategy: calibrator_rule.strategy,
      sample_rate: calibrator_rule.sample_rate,
      max_items_per_pair: calibrator_rule.max_items_per_pair,
      stratify_by: calibrator_rule.stratify_by,
      seed: calibrator_rule.seed,
      depends_on_primary: calibratorDependsOnPrimary(calibrator_rule.strategy),
    };
  }
  if (agreements.length > 0) spec.result_spec = { agreements };
  if (result.enable_analyzer) {
    spec.analyzer_spec = { instructions: result.analyzer_instructions || '' };
  }
  const pt = result.phase_timeouts;
  spec.phase_timeouts = {
    sample_s: pt.sample_min * 60,
    eval_s: pt.eval_min * 60,
    review_s: pt.review_days * 86400,
    result_s: pt.result_min * 60,
    analyze_s: pt.analyze_min * 60,
  };

  return {
    name: basic.name,
    description: basic.description,
    datasource: basic.datasource,
    sample_datasource: basic.datasource,
    eval_datasource: basic.eval_datasource || undefined,
    spec,
  };
}

// ── Client-side validation ───────────────────────────────────────────
//
// Both create-page.tsx and edit-page.tsx ran ~150 lines of identical
// bail-fast validation in their submit handlers (ported verbatim from
// the original ``edit.tsx#handleSubmit``). The shared validator below
// returns the FIRST failure encountered as a structured result so the
// page wrappers can surface ``message.warning`` / ``scrollToSection``
// / pair expansion themselves (those are render-side side effects, not
// pure validation).

export type ValidationFailure = {
  ok: false;
  section: 'section-basic' | 'section-sampler' | 'section-evaluators' | 'section-result';
  /** Index of the failing pair when the failure is pair-scoped — page
   *  wrapper uses this to expand the corresponding pair card. */
  pairIndex?: number;
  message: string;
};

export type ValidationSuccess = { ok: true };

export type ValidationResult = ValidationFailure | ValidationSuccess;

/** Run client-side validation on an ``ExperimentFormValue``. Returns the
 * first failure encountered (mirrors edit.tsx's bail-fast loop). Page
 * wrappers use the result to call ``message.warning`` +
 * ``scrollToSection`` + expand the failing pair. */
export function validateExperimentFormValue(
  value: ExperimentFormValue,
): ValidationResult {
  const basic = value.basic;
  const sampler = value.sampler;
  const pairs = value.pairs;

  // basic info
  if (!basic.name?.trim()) {
    return { ok: false, section: 'section-basic', message: '请填写实验名称' };
  }
  if (basic.name.length > 100) {
    return { ok: false, section: 'section-basic', message: '实验名称不能超过 100 个字符' };
  }
  if (!basic.datasource) {
    return { ok: false, section: 'section-basic', message: '请选择数据源' };
  }
  if (basic.description && basic.description.length > 500) {
    return { ok: false, section: 'section-basic', message: '描述不能超过 500 个字符' };
  }

  // sampler
  if (!sampler.time_range?.[0] || !sampler.time_range?.[1]) {
    return { ok: false, section: 'section-sampler', message: '请选择时间范围' };
  }
  const [rangeStart, rangeEnd] = sampler.time_range;
  if (rangeStart.isAfter(rangeEnd) || rangeStart.isSame(rangeEnd)) {
    return { ok: false, section: 'section-sampler', message: '开始时间必须早于结束时间' };
  }
  if (sampler.strategy === 'stratified' && sampler.stratify_by.length === 0) {
    return { ok: false, section: 'section-sampler', message: '分组均衡采样策略需要指定分层字段' };
  }

  // evaluators
  if (pairs.length === 0) {
    return { ok: false, section: 'section-evaluators', message: '请至少添加一个评估对' };
  }
  for (let i = 0; i < pairs.length; i++) {
    const pair = pairs[i];
    const ev = pair.evaluator;
    const idx = i + 1;
    if (!ev.name?.trim()) {
      return { ok: false, section: 'section-evaluators', pairIndex: i, message: `评估对 #${idx}：请填写评估器名称` };
    }
    if (!ev.kind) {
      return { ok: false, section: 'section-evaluators', pairIndex: i, message: `评估对 #${idx}：请选择评估类型` };
    }
    if (ev.kind === 'rule' && !ev.rule?.trim()) {
      return { ok: false, section: 'section-evaluators', pairIndex: i, message: `评估对 #${idx}：规则类型需要填写规则表达式` };
    }
    if (
      ev.kind === 'llm_judge'
      && (!ev.prompt?.system?.trim() || !ev.prompt?.user_template?.trim())
    ) {
      return { ok: false, section: 'section-evaluators', pairIndex: i, message: `评估对 #${idx}：LLM 评审需要填写 System Prompt 和 User Template` };
    }
    if (ev.kind === 'human' && !ev.review_members?.length) {
      return { ok: false, section: 'section-evaluators', pairIndex: i, message: `评估对 #${idx}：人工类型需要配置审核人员` };
    }
    if (!ev.score_schema?.name?.trim()) {
      return { ok: false, section: 'section-evaluators', pairIndex: i, message: `评估对 #${idx}：请填写评分名称` };
    }
    if (ev.score_schema?.data_type === 'categorical') {
      const cats = ev.score_schema.categories?.filter((c: string) => c.trim());
      if (!cats || cats.length < 2) {
        return { ok: false, section: 'section-evaluators', pairIndex: i, message: `评估对 #${idx}：分类型评分至少需要 2 个类别` };
      }
    }
    if (
      ev.score_schema?.data_type === 'numeric'
      && ev.score_schema.min_value != null
      && ev.score_schema.max_value != null
      && ev.score_schema.min_value >= ev.score_schema.max_value
    ) {
      return { ok: false, section: 'section-evaluators', pairIndex: i, message: `评估对 #${idx}：最小值必须小于最大值` };
    }
    if (pair.enableCalibrator) {
      const cal = pair.calibrator;
      if (!cal.name?.trim()) {
        return { ok: false, section: 'section-evaluators', pairIndex: i, message: `评估对 #${idx}：请填写校准器名称` };
      }
      if (cal.kind === 'rule' && !cal.rule?.trim()) {
        return { ok: false, section: 'section-evaluators', pairIndex: i, message: `评估对 #${idx}：校准器规则类型需要填写规则表达式` };
      }
      if (
        cal.kind === 'llm_judge'
        && (!cal.prompt?.system?.trim() || !cal.prompt?.user_template?.trim())
      ) {
        return { ok: false, section: 'section-evaluators', pairIndex: i, message: `评估对 #${idx}：校准器 LLM 评审需要填写 Prompt` };
      }
      if (cal.kind === 'human' && !cal.review_members?.length) {
        return { ok: false, section: 'section-evaluators', pairIndex: i, message: `评估对 #${idx}：校准器人工类型需要配置审核人员` };
      }
    }
    if (pair.enableCalibrator && pair.enableAgreement) {
      const pDt = ev.score_schema?.data_type;
      const cDt = pair.calibrator.score_schema?.data_type;
      const isText = pDt === 'text' || cDt === 'text';
      if (isText) {
        return { ok: false, section: 'section-evaluators', pairIndex: i, message: `第 ${idx} 对评估器：文本类型不支持一致性指标，请关闭一致性开关` };
      }
      if (pDt !== cDt) {
        return { ok: false, section: 'section-evaluators', pairIndex: i, message: `第 ${idx} 对评估器：主评估器与校准器的评分类型必须相同` };
      }
      if (!pair.agreement.method) {
        return { ok: false, section: 'section-evaluators', pairIndex: i, message: `第 ${idx} 对评估器：请选择一致性计算方法` };
      }
      if (pDt === 'categorical') {
        const pCats = [...(ev.score_schema.categories ?? [])].sort();
        const cCats = [...(pair.calibrator.score_schema?.categories ?? [])].sort();
        if (JSON.stringify(pCats) !== JSON.stringify(cCats)) {
          return { ok: false, section: 'section-evaluators', pairIndex: i, message: `第 ${idx} 对评估器：主评估器与校准器的分类必须完全相同` };
        }
      }
    }
  }

  return { ok: true };
}

/**
 * Re-wrap an ExperimentFormValue that came back from JSON.parse —
 * specifically, ``sampler.time_range`` which the form expects as a
 * ``[dayjs.Dayjs, dayjs.Dayjs] | null`` tuple but localStorage stores as
 * ISO strings. Without this revival, AntD's ``RangePicker`` calls
 * ``date1.isAfter()`` on the string and crashes the whole page.
 *
 * Idempotent: if ``time_range`` is already a dayjs tuple it's left
 * unchanged. If it's malformed, it's reset to ``null``.
 */
export function reviveDraftFormValue(fv: ExperimentFormValue): ExperimentFormValue {
  const tr = fv?.sampler?.time_range as unknown;
  let revivedRange: [dayjs.Dayjs, dayjs.Dayjs] | null = null;
  if (Array.isArray(tr) && tr.length === 2) {
    const [a, b] = tr as unknown[];
    const da = dayjs.isDayjs(a) ? (a as dayjs.Dayjs) : a ? dayjs(a as string) : null;
    const db = dayjs.isDayjs(b) ? (b as dayjs.Dayjs) : b ? dayjs(b as string) : null;
    if (da && db && da.isValid() && db.isValid()) {
      revivedRange = [da, db];
    }
  }
  return {
    ...fv,
    sampler: { ...fv.sampler, time_range: revivedRange },
  };
}
