import { DownOutlined, RightOutlined } from '@ant-design/icons-vue';
import { Tabs } from 'ant-design-vue';
import dayjs from 'dayjs';
import { defineComponent, ref, type PropType } from 'vue';

import { EVALUATOR_KIND_TAG_STYLE, SEMANTIC_CHIP_STYLE } from '../styles';

interface JsonPathSelector {
  kind?: 'jsonpath';
  path?: string;
}

interface AgentSelector {
  kind: 'agent';
  instruction?: string;
  model?: string | null;
}

interface UnifiedAgentSelector {
  kind: 'unified_agent';
  instruction?: string;
  model?: string | null;
}

/** Per-side selector inside ``PairedSelectors``. */
type LeafSelector = JsonPathSelector | AgentSelector;

interface PairedSelectors {
  kind: 'paired';
  input?: LeafSelector;
  output?: LeafSelector;
}

type SelectorSpec = PairedSelectors | UnifiedAgentSelector;

interface PromptSpec {
  system?: string;
  user_template?: string;
  output_schema?: Record<string, any>;
  model?: string | null;
  temperature?: number | null;
}

interface ScoreSchema {
  name?: string;
  data_type?: string;
  categories?: string[];
  min_value?: number | null;
  max_value?: number | null;
}

interface EvaluatorSpec {
  evaluator_id: string;
  name?: string;
  version?: string;
  kind: string;
  target?: string;
  selectors?: SelectorSpec;
  criterion?: string;
  rule?: string | null;
  prompt?: PromptSpec | null;
  review_queue?: string | null;
  review_members?: string[];
  review_assignment?: string;
  score_schema?: ScoreSchema;
}

interface AgreementSpec {
  primary_evaluator_id: string;
  calibrator_evaluator_id: string;
  method: string | null;
  min_samples?: number;
  threshold_operator?: string | null;
  threshold_value?: number | null;
}

interface MetadataFilterClause {
  field: string;
  operator: string;
  value: any;
}

interface SamplerSpec {
  name?: string;
  strategy?: string;
  sample_rate?: number;
  max_items?: number;
  seed?: number | null;
  stratify_by?: string[];
  query?: {
    time_range?: { start?: string; end?: string };
    include_tags?: string[];
    exclude_tags?: string[];
    metadata_filters?: MetadataFilterClause[];
  };
}

interface CalibratorSamplingRule {
  strategy?: string;
  sample_rate?: number;
  max_items_per_pair?: number | null;
  stratify_by?: string[];
  seed?: number | null;
}

interface SpecShape {
  datasource?: string;
  sample_datasource?: string;
  eval_datasource?: string;
  sampler?: SamplerSpec;
  evaluators?: EvaluatorSpec[];
  calibrators?: EvaluatorSpec[];
  calibrator_sampling_rule?: CalibratorSamplingRule | null;
  result_spec?: {
    agreements?: AgreementSpec[];
  };
  analyzer_spec?: { instructions?: string } | null;
  phase_timeouts?: {
    sample_s?: number;
    eval_s?: number;
    review_s?: number;
    result_s?: number;
    analyze_s?: number;
  };
}

const KIND_LABEL: Record<string, string> = {
  rule: 'rule',
  llm_judge: 'llm_judge',
  human: 'human',
};

const SAMPLER_STRATEGY_LABEL: Record<string, string> = {
  all: '全量',
  random: '随机',
  stratified: '分组均衡',
  failure_biased: '失败偏向',
};

const CALIBRATOR_STRATEGY_LABEL: Record<string, string> = {
  all: '全量',
  random: '随机',
  stratified: '分组均衡',
  metadata_biased: '元数据偏向',
  disagreement: '分歧优先',
  borderline: '边界样本优先',
};

const PILL_BASE: Record<string, string | number> = {
  display: 'inline-flex',
  alignItems: 'center',
  padding: '2px 9px',
  borderRadius: '999px',
  fontSize: 'var(--text-xs)',
  fontWeight: 500,
  lineHeight: 1.4,
};

function kindPillStyle(kind: string) {
  const t = EVALUATOR_KIND_TAG_STYLE[kind];
  return {
    ...PILL_BASE,
    background: t?.background ?? SEMANTIC_CHIP_STYLE.neutral.background,
    color: t?.color ?? SEMANTIC_CHIP_STYLE.neutral.color,
  };
}

function neutralPillStyle() {
  return {
    ...PILL_BASE,
    background: SEMANTIC_CHIP_STYLE.neutral.background,
    color: SEMANTIC_CHIP_STYLE.neutral.color,
  };
}

function infoPillStyle() {
  return {
    ...PILL_BASE,
    background: SEMANTIC_CHIP_STYLE.info.background,
    color: SEMANTIC_CHIP_STYLE.info.color,
  };
}

function formatTimeoutHint(seconds?: number): string {
  if (seconds == null) return '—';
  if (seconds < 3600) return `${Math.round(seconds / 60)}min`;
  if (seconds < 86400) return `${Math.round(seconds / 3600)}h`;
  return `${Math.round(seconds / 86400)}d`;
}

function formatScoreSchema(ss?: ScoreSchema): string {
  if (!ss) return '—';
  const parts: string[] = [];
  if (ss.name) parts.push(ss.name);
  if (ss.data_type) parts.push(ss.data_type);
  if (ss.data_type === 'categorical' && ss.categories?.length) {
    parts.push(`[${ss.categories.join(', ')}]`);
  }
  if (ss.data_type === 'numeric' && ss.min_value != null && ss.max_value != null) {
    parts.push(`[${ss.min_value}, ${ss.max_value}]`);
  }
  return parts.join(' · ');
}

/** Field row used inside the expanded evaluator detail.
 *
 * Note: in Vue JSX, ``<FieldRow>{content}</FieldRow>`` puts ``content``
 * into the default slot — NOT into a ``children`` prop. Reading the
 * value via ``slots.default()`` is essential; trying to read it from
 * ``props.children`` silently renders an empty cell, which is why an
 * earlier version of this page was showing labels with no values. */
function FieldRow(props: { label: string }, { slots }: any) {
  return (
    <div
      style={{
        display: 'grid',
        gridTemplateColumns: '88px 1fr',
        gap: '12px',
        fontSize: 'var(--text-sm)',
        lineHeight: 1.6,
        padding: '4px 0',
      }}
    >
      <span style={{ color: 'var(--color-gray)', fontSize: 'var(--text-xs)', paddingTop: '2px' }}>
        {props.label}
      </span>
      <span style={{ color: 'var(--color-black)', minWidth: 0 }}>{slots.default?.()}</span>
    </div>
  );
}

/** Shared style for code/prompt/schema viewers. ``maxHeight`` ensures
 * long content scrolls instead of pushing the layout; ``overflow: auto``
 * provides both axes — so a long single line of JSON doesn't break the
 * column. Background is darker than the surrounding card so the block
 * reads as "data" rather than UI chrome. */
const PRE_BLOCK: Record<string, string | number> = {
  fontSize: 'var(--text-xs)',
  fontFamily: 'var(--font-mono)',
  background: '#F2F1F6',
  padding: '10px 12px',
  borderRadius: '6px',
  border: '1px solid #E5E5EA',
  color: '#1D1D1F',
  margin: '0',
  maxHeight: '240px',
  overflow: 'auto',
  whiteSpace: 'pre-wrap',
  wordBreak: 'break-word',
  lineHeight: 1.6,
};

/** Indented "evaluator detail" body — used for both primary and calibrator
 * sides inside an expanded evaluator card. Mirrors the field layout of the
 * editor page so users get a familiar structure. */
function EvaluatorDetailBody(props: { ev: EvaluatorSpec }) {
  const { ev } = props;
  const ss = ev.score_schema;
  const isLlm = ev.kind === 'llm_judge';
  const isHuman = ev.kind === 'human';
  const isRule = ev.kind === 'rule';

  return (
    <div
      style={{
        background: '#FAFAFC',
        borderRadius: 'var(--radius-md)',
        padding: '16px 20px',
        border: '1px solid #EEEEF2',
      }}
    >
      <FieldRow label="ID">
        <code style={{ fontFamily: 'var(--font-mono)', fontSize: 'var(--text-xs)' }}>
          {ev.evaluator_id}
        </code>
        {ev.version && (
          <span style={{ marginLeft: '8px', color: 'var(--color-gray)', fontSize: 'var(--text-xs)' }}>
            v{ev.version}
          </span>
        )}
      </FieldRow>
      {ev.target && <FieldRow label="评估目标">{ev.target}</FieldRow>}
      {ev.selectors?.kind === 'paired' && ev.selectors.input && (
        <FieldRow label={ev.selectors.input.kind === 'agent' ? '输入选择器（Agent）' : '输入选择器'}>
          {ev.selectors.input.kind === 'agent' ? (
            <pre style={PRE_BLOCK}>{ev.selectors.input.instruction || ''}</pre>
          ) : (
            <code style={{ fontFamily: 'var(--font-mono)', fontSize: 'var(--text-xs)' }}>
              {ev.selectors.input.path || ''}
            </code>
          )}
        </FieldRow>
      )}
      {ev.selectors?.kind === 'paired' && ev.selectors.output && (
        <FieldRow label={ev.selectors.output.kind === 'agent' ? '输出选择器（Agent）' : '输出选择器'}>
          {ev.selectors.output.kind === 'agent' ? (
            <pre style={PRE_BLOCK}>{ev.selectors.output.instruction || ''}</pre>
          ) : (
            <code style={{ fontFamily: 'var(--font-mono)', fontSize: 'var(--text-xs)' }}>
              {ev.selectors.output.path || ''}
            </code>
          )}
        </FieldRow>
      )}
      {ev.selectors?.kind === 'unified_agent' && (
        <FieldRow label="选择器（Unified Agent）">
          <pre style={PRE_BLOCK}>{ev.selectors.instruction || ''}</pre>
        </FieldRow>
      )}
      {ev.criterion && <FieldRow label="评估标准">{ev.criterion}</FieldRow>}

      {isRule && ev.rule && (
        <FieldRow label="规则表达式">
          <pre style={PRE_BLOCK}>{ev.rule}</pre>
        </FieldRow>
      )}

      {isLlm && ev.prompt && (
        <>
          {(ev.prompt.model || ev.prompt.temperature != null) && (
            <FieldRow label="模型">
              {ev.prompt.model || '默认模型'}
              {ev.prompt.temperature != null && (
                <span style={{ color: 'var(--color-gray)', marginLeft: '8px' }}>
                  · t={ev.prompt.temperature}
                </span>
              )}
            </FieldRow>
          )}
          {ev.prompt.system && (
            <FieldRow label="System Prompt">
              <pre style={PRE_BLOCK}>{ev.prompt.system}</pre>
            </FieldRow>
          )}
          {ev.prompt.user_template && (
            <FieldRow label="User Template">
              <pre style={PRE_BLOCK}>{ev.prompt.user_template}</pre>
            </FieldRow>
          )}
          {ev.prompt.output_schema && Object.keys(ev.prompt.output_schema).length > 0 && (
            <FieldRow label="输出 Schema">
              <pre style={{ ...PRE_BLOCK, whiteSpace: 'pre' }}>
                {JSON.stringify(ev.prompt.output_schema, null, 2)}
              </pre>
            </FieldRow>
          )}
        </>
      )}

      {isHuman && (
        <>
          {ev.review_assignment && (
            <FieldRow label="分配方式">{ev.review_assignment}</FieldRow>
          )}
          {ev.review_members && ev.review_members.length > 0 && (
            <FieldRow label="审核人员">
              <span style={{ display: 'inline-flex', flexWrap: 'wrap', gap: '4px' }}>
                {ev.review_members.map(m => (
                  <span key={m} style={neutralPillStyle()}>{m}</span>
                ))}
              </span>
            </FieldRow>
          )}
          {ev.review_queue && (
            <FieldRow label="审核队列">{ev.review_queue}</FieldRow>
          )}
        </>
      )}

      <FieldRow label="评分">
        {formatScoreSchema(ss)}
      </FieldRow>
    </div>
  );
}

/**
 * Read-only summary of an experiment spec, used on the experiment
 * dashboard. Mirrors the structure of the editor — top "global" strip,
 * evaluator-calibrator-agreement collapsed cards, calibrator sampling
 * rule, analyzer instructions — so users see the same shape they
 * configured.
 */
export default defineComponent({
  name: 'SpecCardList',
  props: {
    datasource: { type: String, default: '' },
    spec: { type: Object as PropType<SpecShape>, required: true },
  },
  setup(props) {
    const expanded = ref<Set<string>>(new Set());
    const toggle = (key: string) => {
      const s = new Set(expanded.value);
      if (s.has(key)) s.delete(key); else s.add(key);
      expanded.value = s;
    };

    const findCalibratorFor = (primaryId: string): EvaluatorSpec | undefined => {
      const evaluators = props.spec?.evaluators ?? [];
      const calibrators = props.spec?.calibrators ?? [];
      const aggs = props.spec?.result_spec?.agreements ?? [];

      const ag = aggs.find(a => a.primary_evaluator_id === primaryId);
      if (ag) {
        const c = calibrators.find(c => c?.evaluator_id === ag.calibrator_evaluator_id);
        if (c) return c;
      }
      const idx = evaluators.findIndex(e => e.evaluator_id === primaryId);
      if (idx >= 0 && calibrators[idx]) return calibrators[idx];
      return undefined;
    };

    const findAgreementFor = (primaryId: string): AgreementSpec | undefined => {
      return (props.spec?.result_spec?.agreements ?? [])
        .find(a => a.primary_evaluator_id === primaryId);
    };

    return () => {
      const spec = props.spec ?? {};
      const datasource = props.datasource || spec.sample_datasource || spec.datasource || '';
      const evalDatasource = spec.eval_datasource || '';
      const sampler = spec.sampler ?? {};
      const tr = sampler.query?.time_range;
      const tagsIn = sampler.query?.include_tags ?? [];
      const tagsEx = sampler.query?.exclude_tags ?? [];
      const metaFilters = sampler.query?.metadata_filters ?? [];
      const evaluators = spec.evaluators ?? [];
      const calibratorRule = spec.calibrator_sampling_rule;
      const hasAnyCalibrator = (spec.calibrators ?? []).some((c: any) => !!c);
      const analyzerSpec = spec.analyzer_spec;

      return (
        <div
          style={{
            background: 'var(--color-white)',
            borderRadius: 'var(--radius-lg)',
            padding: '20px 24px',
            boxShadow: 'var(--shadow-soft)',
            marginBottom: '16px',
          }}
        >
          <h3 style={{
            fontSize: 'var(--text-base)',
            fontWeight: 600,
            color: 'var(--color-black)',
            margin: '0 0 18px',
          }}>
            实验配置
          </h3>

          {/* ═══ 块 1: 采样配置 ═══ */}
          <Block title="采样配置">
            <KVGrid>
              <KV label="采样数据源">{datasource || '—'}</KV>
              {evalDatasource && <KV label="评估数据源">{evalDatasource}</KV>}
              <KV label="采样策略">
                {SAMPLER_STRATEGY_LABEL[sampler.strategy || ''] || sampler.strategy || '—'}
              </KV>
              {sampler.sample_rate != null && (
                <KV label="采样率">{(sampler.sample_rate * 100).toFixed(0)}%</KV>
              )}
              {sampler.max_items != null && (
                <KV label="最大样本数">{sampler.max_items}</KV>
              )}
              {sampler.seed != null && <KV label="随机种子">{sampler.seed}</KV>}
              {sampler.stratify_by && sampler.stratify_by.length > 0 && (
                <KV label="分层字段">{sampler.stratify_by.join(', ')}</KV>
              )}
              <div style={{ gridColumn: '1 / -1' }}>
                <KV label="时间范围">
                  <span style={{ whiteSpace: 'nowrap', fontVariantNumeric: 'tabular-nums' }}>
                    {tr?.start && tr?.end
                      ? `${dayjs(tr.start).format('YYYY-MM-DD HH:mm')} ~ ${dayjs(tr.end).format('YYYY-MM-DD HH:mm')}`
                      : '—'}
                  </span>
                </KV>
              </div>
            </KVGrid>
            {(tagsIn.length > 0 || tagsEx.length > 0 || metaFilters.length > 0) && (
              <div style={{ borderTop: '1px solid #EEEEF2', marginTop: '12px', paddingTop: '12px', display: 'grid', gap: '8px' }}>
                {tagsIn.length > 0 && (
                  <KV label="包含标签">
                    <span style={{ display: 'inline-flex', flexWrap: 'wrap', gap: '4px' }}>
                      {tagsIn.map(t => (
                        <span key={t} style={neutralPillStyle()}>{t}</span>
                      ))}
                    </span>
                  </KV>
                )}
                {tagsEx.length > 0 && (
                  <KV label="排除标签">
                    <span style={{ display: 'inline-flex', flexWrap: 'wrap', gap: '4px' }}>
                      {tagsEx.map(t => (
                        <span key={t} style={neutralPillStyle()}>{t}</span>
                      ))}
                    </span>
                  </KV>
                )}
                {metaFilters.length > 0 && (
                  <KV label="元数据过滤">
                    <div style={{ display: 'flex', flexDirection: 'column', gap: '4px' }}>
                      {metaFilters.map((f, i) => (
                        <code
                          key={i}
                          style={{
                            fontFamily: 'var(--font-mono)',
                            fontSize: 'var(--text-xs)',
                            background: 'var(--color-white)',
                            padding: '2px 6px',
                            borderRadius: '4px',
                            border: '1px solid #EEEEF2',
                            display: 'inline-block',
                            width: 'fit-content',
                          }}
                        >
                          {f.field} {f.operator} {JSON.stringify(f.value)}
                        </code>
                      ))}
                    </div>
                  </KV>
                )}
              </div>
            )}
          </Block>

          {/* ═══ 块 2: 评估器 ═══ */}
          <Block title={`评估器（${evaluators.length}）`}>
            {evaluators.length === 0 && (
              <div style={{
                padding: '24px',
                textAlign: 'center',
                color: 'var(--color-gray)',
                fontSize: 'var(--text-sm)',
              }}>
                未配置任何评估器
              </div>
            )}
            {evaluators.map((ev, i) => {
            const key = ev.evaluator_id;
            const open = expanded.value.has(key);
            const calibrator = findCalibratorFor(ev.evaluator_id);
            const agreement = findAgreementFor(ev.evaluator_id);

            return (
              <div
                key={key}
                style={{
                  borderTop: i === 0 ? 'none' : '1px solid #EEEEF2',
                }}
              >
                {/* Header — flat row */}
                <div
                  onClick={() => toggle(key)}
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: '8px',
                    padding: '12px 0',
                    cursor: 'pointer',
                    flexWrap: 'wrap',
                  }}
                >
                  {open
                    ? <DownOutlined style={{ fontSize: '11px', color: 'var(--color-gray)' }} />
                    : <RightOutlined style={{ fontSize: '11px', color: 'var(--color-gray)' }} />}
                  <strong style={{ fontSize: 'var(--text-sm)', color: 'var(--color-black)' }}>
                    {ev.name || ev.evaluator_id}
                  </strong>
                  <span style={kindPillStyle(ev.kind)}>{KIND_LABEL[ev.kind] || ev.kind}</span>
                  {ev.score_schema?.data_type && (
                    <span style={neutralPillStyle()}>{ev.score_schema.data_type}</span>
                  )}
                  {calibrator && (
                    <span style={kindPillStyle(calibrator.kind)}>
                      {KIND_LABEL[calibrator.kind] || calibrator.kind} cal
                    </span>
                  )}
                  {agreement && agreement.method && (
                    <span style={infoPillStyle()}>
                      {agreement.method}
                      {agreement.threshold_operator && agreement.threshold_value != null
                        ? ` ${agreement.threshold_operator} ${agreement.threshold_value}`
                        : ''}
                    </span>
                  )}
                  {!calibrator && (
                    <span style={neutralPillStyle()}>无校准</span>
                  )}
                </div>

                {/* Body — tabbed: 主评估器 / 校准器 / 一致性指标
                     mirrors the editor layout so users see the same
                     mental model when reading vs. editing. */}
                {open && (
                  <div style={{ paddingBottom: '14px' }}>
                    <EvaluatorTabs
                      ev={ev}
                      calibrator={calibrator}
                      agreement={agreement}
                    />
                  </div>
                )}
              </div>
            );
          })}

            {/* 校准采样规则 — 内嵌评估器块底部，因为它配置的是同一组校准器的抽样行为 */}
            {hasAnyCalibrator && calibratorRule && (
              <div style={{ borderTop: '1px solid #EEEEF2', marginTop: '8px', paddingTop: '14px' }}>
                <SubLabel>校准采样规则</SubLabel>
                <KVGrid>
                  <KV label="校准策略">
                    {CALIBRATOR_STRATEGY_LABEL[calibratorRule.strategy || ''] || calibratorRule.strategy || '—'}
                  </KV>
                  {calibratorRule.sample_rate != null && (
                    <KV label="采样率">{(calibratorRule.sample_rate * 100).toFixed(0)}%</KV>
                  )}
                  {calibratorRule.max_items_per_pair != null && (
                    <KV label="每对最大样本数">{calibratorRule.max_items_per_pair}</KV>
                  )}
                  {calibratorRule.seed != null && (
                    <KV label="随机种子">{calibratorRule.seed}</KV>
                  )}
                  {calibratorRule.stratify_by && calibratorRule.stratify_by.length > 0 && (
                    <KV label="分层字段">{calibratorRule.stratify_by.join(', ')}</KV>
                  )}
                </KVGrid>
              </div>
            )}
          </Block>

          {/* ═══ 块 3: 结果配置（一致性 / 分析器 / 阶段超时 一体）═══ */}
          <Block title="结果配置" noMargin>
            <KVGrid>
              <KV label="一致性指标">
                {(spec.result_spec?.agreements?.length ?? 0) > 0
                  ? `${spec.result_spec!.agreements!.length} 项`
                  : '—'}
              </KV>
              <KV label="分析器">{analyzerSpec ? '已开启' : '未开启'}</KV>
            </KVGrid>

            {analyzerSpec && analyzerSpec.instructions && analyzerSpec.instructions.trim() && (
              <div style={{ borderTop: '1px solid #EEEEF2', marginTop: '12px', paddingTop: '12px' }}>
                <KV label="附加指令">
                  <pre
                    style={{
                      margin: 0,
                      fontSize: 'var(--text-sm)',
                      color: 'var(--color-black)',
                      fontFamily: 'inherit',
                      whiteSpace: 'pre-wrap',
                      lineHeight: 1.6,
                    }}
                  >
                    {analyzerSpec.instructions}
                  </pre>
                </KV>
              </div>
            )}

            <div style={{ borderTop: '1px solid #EEEEF2', marginTop: '12px', paddingTop: '12px' }}>
              <SubLabel>阶段超时</SubLabel>
              <div
                style={{
                  display: 'grid',
                  gridTemplateColumns: 'repeat(5, 1fr)',
                  gap: '8px',
                }}
              >
                <PhaseCell label="sample" value={formatTimeoutHint(spec.phase_timeouts?.sample_s)} />
                <PhaseCell label="evaluate" value={formatTimeoutHint(spec.phase_timeouts?.eval_s)} />
                <PhaseCell label="review" value={formatTimeoutHint(spec.phase_timeouts?.review_s)} />
                <PhaseCell label="result" value={formatTimeoutHint(spec.phase_timeouts?.result_s)} />
                <PhaseCell label="analyze" value={formatTimeoutHint(spec.phase_timeouts?.analyze_s)} />
              </div>
            </div>
          </Block>
        </div>
      );
    };
  },
});

/* ── Local helpers (kept module-private) ── */

function SubLabel(_props: any, { slots }: any) {
  return (
    <div
      style={{
        fontSize: 'var(--text-xs)',
        color: 'var(--color-gray)',
        margin: '12px 0 6px',
        fontWeight: 500,
      }}
    >
      {slots.default?.()}
    </div>
  );
}

function KV(props: { label: string }, { slots }: any) {
  return (
    <div style={{ display: 'flex', alignItems: 'baseline', gap: '8px' }}>
      <span style={{ color: 'var(--color-gray)', flexShrink: 0 }}>{props.label}</span>
      <span style={{ color: 'var(--color-black)', minWidth: 0 }}>{slots.default?.()}</span>
    </div>
  );
}

function PhaseCell(props: { label: string; value: string }) {
  return (
    <div style={{ textAlign: 'center' }}>
      <div style={{ fontSize: 'var(--text-base)', fontWeight: 600, color: 'var(--color-black)' }}>
        {props.value}
      </div>
      <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-gray)', marginTop: '2px' }}>
        {props.label}
      </div>
    </div>
  );
}

/** Tabbed view for the expanded evaluator body. Mirrors the editor
 * layout (主评估器 / 校准器 / 一致性评估), giving users the same
 * mental model when reading vs. editing.
 *
 * Has its own ``activeKey`` state per instance so users can leave
 * different evaluators on different tabs without one bleeding into
 * the next. */
const EvaluatorTabs = defineComponent({
  name: 'EvaluatorTabs',
  props: {
    ev: { type: Object as PropType<EvaluatorSpec>, required: true },
    calibrator: { type: Object as PropType<EvaluatorSpec | undefined>, default: undefined },
    agreement: { type: Object as PropType<AgreementSpec | undefined>, default: undefined },
  },
  setup(props) {
    const activeKey = ref('evaluator');
    return () => (
      <div class="spec-eval-tabs" style={{ marginTop: '4px' }}>
        <Tabs
          v-model:activeKey={activeKey.value}
          size="small"
          tabBarStyle={{ marginBottom: '12px' }}
        >
          <Tabs.TabPane key="evaluator" tab="主评估器">
            <EvaluatorDetailBody ev={props.ev} />
          </Tabs.TabPane>
          {props.calibrator && (
            <Tabs.TabPane key="calibrator" tab="校准器">
              <EvaluatorDetailBody ev={props.calibrator} />
            </Tabs.TabPane>
          )}
          {props.agreement && props.agreement.method && (
            <Tabs.TabPane key="agreement" tab="一致性评估">
              <div
                style={{
                  background: '#FAFAFC',
                  borderRadius: 'var(--radius-md)',
                  padding: '16px 20px',
                  border: '1px solid #EEEEF2',
                }}
              >
                <FieldRow label="计算方法">{props.agreement.method}</FieldRow>
                {props.agreement.min_samples != null && (
                  <FieldRow label="最小样本数">{props.agreement.min_samples}</FieldRow>
                )}
                {props.agreement.threshold_operator && props.agreement.threshold_value != null && (
                  <FieldRow label="阈值">
                    {props.agreement.threshold_operator} {props.agreement.threshold_value}
                  </FieldRow>
                )}
              </div>
            </Tabs.TabPane>
          )}
        </Tabs>
      </div>
    );
  },
});

/** Outer "block" container — title + light-gray content area in one
 * piece. Replaces the previous "section title (outside) + framed
 * content (inside)" pattern that produced visually scattered groupings. */
function Block(props: { title: string; noMargin?: boolean }, { slots }: any) {
  return (
    <div
      style={{
        background: 'var(--color-white)',
        border: '1px solid #E5E5EA',
        borderRadius: 'var(--radius-md)',
        marginBottom: props.noMargin ? '0' : '14px',
        overflow: 'hidden',
      }}
    >
      {/* Title bar — slightly darker strip with a left accent gives
          each block a clear identity without burying it in another
          framed card. */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: '10px',
          padding: '10px 18px',
          background: 'linear-gradient(180deg, #F8F8F9 0%, #F2F1F6 100%)',
          borderBottom: '1px solid #E5E5EA',
          fontSize: 'var(--text-sm)',
          fontWeight: 600,
          color: 'var(--color-black)',
          letterSpacing: '0.01em',
        }}
      >
        <span
          style={{
            display: 'inline-block',
            width: '3px',
            height: '14px',
            borderRadius: '2px',
            background: 'var(--color-primary)',
          }}
        />
        {props.title}
      </div>
      <div style={{ padding: '14px 18px 16px' }}>
        {slots.default?.()}
      </div>
    </div>
  );
}

/** Horizontal label/value grid used inside ``Block`` — fills the row
 * with N auto-fit columns so KV pairs flow naturally without nested
 * card chrome. */
function KVGrid(_props: any, { slots }: any) {
  return (
    <div
      style={{
        display: 'grid',
        gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))',
        gap: '8px 20px',
        fontSize: 'var(--text-sm)',
      }}
    >
      {slots.default?.()}
    </div>
  );
}
