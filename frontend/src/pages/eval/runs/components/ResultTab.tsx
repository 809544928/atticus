import { ReloadOutlined } from '@ant-design/icons-vue';
import { Button, Empty, Spin, Tooltip } from 'ant-design-vue';
import { computed, defineComponent, onMounted, ref, type PropType } from 'vue';
import { useRoute, useRouter } from 'vue-router';

import { usePolling } from '@/hooks/use-polling';
import LifesaverResource from '@/resources/lifesaver';

import StatusChip from '../../components/StatusChip';

const ACTIVE_RUN_STATUSES = new Set([
  'pending',
  'running',
  'waiting_review',
  'cancelling',
]);

interface CategoricalAggregate {
  total: number;
  counts: Record<string, number>;
  rates: Record<string, number>;
  error_count: number;
}

interface NumericAggregate {
  total: number;
  mean: number | null;
  median: number | null;
  p50: number | null;
  p95: number | null;
  error_count: number;
}

interface TextAggregate {
  total: number;
  error_count: number;
}

interface ScoreAggregate {
  score_name: string;
  evaluator_id: string;
  evaluator_version?: string;
  is_calibrator: boolean;
  data_type: 'boolean' | 'categorical' | 'numeric' | 'text' | string;
  categorical?: CategoricalAggregate;
  numeric?: NumericAggregate;
  text?: TextAggregate;
}

interface ConfusionCell {
  primary: string;
  calibrator: string;
  count: number;
}

interface AgreementMetric {
  primary_evaluator_id: string;
  calibrator_evaluator_id: string;
  method: string;
  value: number | null;
  overlap_count: number;
  raw_agreement: number | null;
  threshold_operator: string | null;
  threshold_value: number | null;
  passed: boolean | null;
  status: string;
  message?: string | null;
  /** Categorical / boolean confusion matrix as {primary: {calibrator: count}}.
   * Numeric pairs use ``scatter`` instead. Backend yields one of them. */
  confusion_matrix?: Record<string, Record<string, number>> | null;
  scatter?: Array<{ primary: number; calibrator: number }> | null;
  cell_list?: ConfusionCell[] | null;
}

interface EvalResult {
  result_id: string;
  run_id: string;
  sample_count: number;
  judgment_count: number;
  score_summary: Record<string, ScoreAggregate>;
  agreement: AgreementMetric[];
  created_at: string | null;
  updated_at: string | null;
}

// SF System Colors palette — matches the rest of atticus.
const LABEL_COLOR_BY_INDEX = ['#34C759', '#FF9500', '#FF3B30', '#007AFF', '#6C5CE7', '#53DBC9'];

function formatPct(rate: number | null | undefined): string {
  if (rate == null) return '—';
  return `${(rate * 100).toFixed(1)}%`;
}

function formatNum(n: number | null | undefined, digits = 2): string {
  if (n == null || Number.isNaN(n)) return '—';
  return Number(n).toFixed(digits);
}

/** Bar list — pure CSS, no chart lib dependency. */
function CategoricalBars(props: { agg: CategoricalAggregate; ordered?: string[] }) {
  const labels = props.ordered ?? Object.keys(props.agg.counts);
  const total = props.agg.total || 1;
  return (
    <div style={{ display: 'grid', gap: '4px' }}>
      {labels.map((label, i) => {
        const count = props.agg.counts[label] ?? 0;
        const pct = (count / total) * 100;
        return (
          <div
            key={label}
            style={{
              display: 'grid',
              gridTemplateColumns: '90px 1fr 60px',
              gap: '8px',
              fontSize: '12px',
              alignItems: 'center',
            }}
          >
            <span>{label}</span>
            <div
              style={{
                background: '#f0f0f3',
                height: '12px',
                borderRadius: '2px',
                overflow: 'hidden',
              }}
            >
              <div
                style={{
                  background: LABEL_COLOR_BY_INDEX[i % LABEL_COLOR_BY_INDEX.length],
                  height: '100%',
                  width: `${pct}%`,
                  transition: 'width 0.3s',
                }}
              />
            </div>
            <span style={{ color: 'var(--color-gray)', textAlign: 'right' }}>
              {count} ({formatPct(props.agg.rates[label] ?? count / total)})
            </span>
          </div>
        );
      })}
      {props.agg.error_count > 0 && (
        <div style={{ fontSize: '11px', color: '#a8071a' }}>
          错误 {props.agg.error_count}
        </div>
      )}
    </div>
  );
}

function NumericCards(props: { agg: NumericAggregate }) {
  const cell = (label: string, value: number | null, color = 'var(--color-primary)') => (
    <div
      style={{
        background: '#fafafa',
        border: '1px solid #f0f0f0',
        borderRadius: '6px',
        padding: '8px 10px',
        textAlign: 'center',
      }}
    >
      <div style={{ fontSize: '15px', fontWeight: 600, color }}>
        {formatNum(value)}
      </div>
      <div style={{ fontSize: '10px', color: 'var(--color-gray)' }}>{label}</div>
    </div>
  );
  return (
    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(4, 1fr)', gap: '6px' }}>
      {cell('mean', props.agg.mean)}
      {cell('p50', props.agg.p50 ?? props.agg.median)}
      {cell('p95', props.agg.p95, 'var(--color-warning)')}
      {cell('error', props.agg.error_count, '#888')}
    </div>
  );
}

/** Confusion matrix table. Cells are clickable → jump to Samples tab
 * filtered by (evaluator_id=primary, label=primary value, has_disagreement=true)
 * — the bridge between Result Tab and Samples Tab (spec §4.5.2). */
function ConfusionMatrix(props: {
  matrix: Record<string, Record<string, number>>;
  primaryLabels: string[];
  calibratorLabels: string[];
  primaryEvaluatorId: string;
  onCellClick: (primaryLabel: string, calibratorLabel: string) => void;
}) {
  return (
    <div style={{ overflowX: 'auto' }}>
      <table
        style={{
          borderCollapse: 'collapse',
          fontSize: '12px',
          margin: '8px 0 0',
        }}
      >
        <thead>
          <tr>
            <th
              style={{
                padding: '6px 8px',
                fontWeight: 500,
                color: 'var(--color-gray)',
                textAlign: 'left',
                fontSize: '11px',
              }}
            >
              primary ↓ / calibrator →
            </th>
            {props.calibratorLabels.map(c => (
              <th
                key={c}
                style={{
                  padding: '6px 12px',
                  fontWeight: 600,
                  background: '#fafafa',
                  borderBottom: '1px solid #f0f0f0',
                }}
              >{c}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {props.primaryLabels.map(p => (
            <tr key={p}>
              <td
                style={{
                  padding: '6px 8px',
                  fontWeight: 600,
                  background: '#fafafa',
                  borderRight: '1px solid #f0f0f0',
                }}
              >{p}</td>
              {props.calibratorLabels.map((c) => {
                const count = props.matrix[p]?.[c] ?? 0;
                const isAgree = p === c;
                return (
                  <td
                    key={c}
                    onClick={() => count > 0 && props.onCellClick(p, c)}
                    style={{
                      padding: '8px 14px',
                      textAlign: 'center',
                      cursor: count > 0 ? 'pointer' : 'default',
                      background: count === 0
                        ? '#fff'
                        : isAgree
                          ? '#f6ffed'
                          : '#fff1f0',
                      color: isAgree ? '#389e0d' : count > 0 ? '#a8071a' : '#bbb',
                      fontWeight: count > 0 ? 600 : 400,
                      border: '1px solid #f0f0f0',
                      transition: 'background 0.15s',
                    }}
                  >
                    {count}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
      <div style={{ fontSize: '11px', color: 'var(--color-gray)', marginTop: '4px' }}>
        点击单元格查看对应的不一致样本 →
      </div>
    </div>
  );
}

export default defineComponent({
  name: 'ResultTab',
  props: {
    runId: { type: String, required: true },
    runStatus: { type: String, required: true },
    /** Frozen spec snapshot from the run row — used to resolve evaluator
     * display names and to identify which score is the *primary* one
     * for the run-level summary card. Falls back to ``evaluator_id`` if
     * names aren't available. */
    spec: { type: Object as PropType<any>, default: null },
  },
  emits: ['navigate-samples'],
  setup(props, { emit }) {
    const router = useRouter();
    const route = useRoute();
    const result = ref<EvalResult | null>(null);
    const loading = ref(false);

    const load = async () => {
      loading.value = true;
      try {
        const res = await LifesaverResource.getRunResult({ runId: props.runId });
        const body = res?.data?.body;
        result.value = body || null;
      } catch {
        // ignore
      } finally {
        loading.value = false;
      }
    };

    onMounted(load);

    /** Spec §6.1: poll /result every 10s while the run is active or in
     * the result/analyze phase. Stops once we get a non-null payload
     * AND the run is no longer active (the response is then stable). */
    usePolling<unknown>({
      fetcher: load,
      shouldPoll: () => {
        if (ACTIVE_RUN_STATUSES.has(props.runStatus) && result.value === null) return true;
        return false;
      },
      interval: 10000,
    });

    /** Cross-tab navigation: update the URL AND emit so the parent
     * (RunDetailPage) can flip its activeTab — ``router.replace`` alone
     * is not enough because the page only reads ``?tab=`` once at
     * setup time, so the Tabs widget would stay on Result while the
     * URL silently said samples.  Spec §4.5.4 cross-tab contract. */
    const goToSamples = (
      primaryEvaluatorId: string,
      primaryLabel: string,
      calibratorLabel: string,
    ) => {
      router.replace({
        ...route,
        query: {
          ...route.query,
          tab: 'samples',
          evaluator: primaryEvaluatorId || undefined,
          label: primaryLabel || undefined,
          calibrator_label: calibratorLabel || undefined,
          has_disagreement:
            primaryLabel && calibratorLabel && primaryLabel !== calibratorLabel
              ? 'true'
              : undefined,
        },
      });
      emit('navigate-samples');
    };

    /** spec snapshot lookup helpers. ``evaluatorById`` returns the full
     * spec entry so the card can show name + criterion; the name-only
     * map is kept for terse references in headers. */
    const evaluatorById = computed<Record<string, any>>(() => {
      const m: Record<string, any> = {};
      const all = [
        ...((props.spec?.evaluators ?? []) as any[]),
        ...((props.spec?.calibrators ?? []) as any[]),
      ];
      for (const ev of all) {
        if (ev?.evaluator_id) m[ev.evaluator_id] = ev;
      }
      return m;
    });

    const evaluatorNameById = computed<Record<string, string>>(() => {
      const m: Record<string, string> = {};
      for (const [id, ev] of Object.entries(evaluatorById.value)) {
        m[id] = ev?.name || id;
      }
      return m;
    });

    /** ``calibrator_evaluator_id`` → list of primary evaluator ids it
     * calibrates against. Drives the "校准 → X / Y" hint shown on
     * calibrator cards so the pairing is no longer mystery. Sourced
     * from ``result_spec.agreements``; a calibrator may pair with
     * multiple primaries, so the value is an array. */
    const primariesByCalibrator = computed<Record<string, string[]>>(() => {
      const out: Record<string, string[]> = {};
      const ags = (props.spec?.result_spec?.agreements ?? []) as any[];
      for (const ag of ags) {
        const cid = ag?.calibrator_evaluator_id;
        const pid = ag?.primary_evaluator_id;
        if (!cid || !pid) continue;
        if (!out[cid]) out[cid] = [];
        if (!out[cid].includes(pid)) out[cid].push(pid);
      }
      return out;
    });

    const evaluatorScores = computed(() => {
      const r = result.value;
      if (!r) return [];
      const all = Object.values(r.score_summary || {});
      // Primary first, calibrators second.
      return [
        ...all.filter(s => !s.is_calibrator),
        ...all.filter(s => s.is_calibrator),
      ];
    });

    /** ``insufficient``-style status codes are not self-explanatory in
     * Chinese; expand them to a sentence that explains what to do. */
    const explainAgreementStatus = (
      status: string,
      ag: AgreementMetric,
    ): string | null => {
      if (status === 'ok') return null;
      if (status === 'insufficient') {
        return `配对样本不足 — 当前 ${ag.overlap_count} 条，未达到 ${ag.method} 计算所需的最小样本数（可在实验配置中调整 min_samples）`;
      }
      if (status === 'invalid_method') {
        return '所选一致性方法与当前评分类型不兼容';
      }
      if (status === 'error') return '一致性计算失败，详见说明';
      return null;
    };

    return () => {
      // Loading on first call.
      if (loading.value && !result.value) {
        return (
          <div style={{ padding: '60px 0', textAlign: 'center' }}>
            <Spin />
          </div>
        );
      }

      // Result not generated yet (run still active or pending).
      if (!result.value) {
        const isActive = ACTIVE_RUN_STATUSES.has(props.runStatus);
        return (
          <Empty
            description={isActive
              ? '评估结果尚未生成 — Pipeline 仍在执行中，将自动刷新'
              : '此 Run 尚未产生评估结果'
            }
            image={Empty.PRESENTED_IMAGE_SIMPLE}
            style={{ padding: '60px 0' }}
          >
            <Button icon={<ReloadOutlined />} onClick={load} loading={loading.value}>
              手动刷新
            </Button>
          </Empty>
        );
      }

      const r = result.value;

      return (
        <div>
          {/* Per-evaluator score summary cards. Each card now leads with
              the *evaluator* (the entity people configured) so it's
              immediately obvious which metric belongs to which judge. */}
          <div
            style={{
              display: 'grid',
              gridTemplateColumns: 'repeat(auto-fill, minmax(380px, 1fr))',
              gap: '12px',
              marginBottom: '20px',
            }}
          >
            {evaluatorScores.value.map((s) => {
              const dt = s.data_type;
              const evSpec = evaluatorById.value[s.evaluator_id];
              const criterion = (evSpec?.criterion ?? '').toString().trim();
              // Pairing line for calibrators: which primary evaluator(s)
              // does this calibrator actually compare against? Without
              // this the user has no way to tell from the cards alone.
              const calibratorPairs = s.is_calibrator
                ? (primariesByCalibrator.value[s.evaluator_id] ?? [])
                : [];
              return (
                <div
                  key={`${s.evaluator_id}_${s.is_calibrator}`}
                  style={{
                    background: 'var(--color-white)',
                    borderRadius: 'var(--radius-lg)',
                    padding: '18px 20px',
                    boxShadow: 'var(--shadow-soft)',
                    ...(s.is_calibrator ? { outline: '1px solid rgba(255,149,0,0.18)' } : {}),
                  }}
                >
                  {/* Header — evaluator identity first, score detail below */}
                  <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap', marginBottom: '4px' }}>
                    <strong style={{ fontSize: 'var(--text-sm)', color: 'var(--color-black)' }}>
                      {evaluatorNameById.value[s.evaluator_id] ?? s.evaluator_id}
                    </strong>
                    {s.is_calibrator
                      ? <StatusChip kind="warning">校准器</StatusChip>
                      : <StatusChip kind="info">评估器</StatusChip>}
                  </div>
                  {/* Pairing hint — only on calibrator cards. */}
                  {calibratorPairs.length > 0 && (
                    <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-gray)', marginBottom: '4px' }}>
                      校准 →{' '}
                      {calibratorPairs.map((pid, idx) => (
                        <span key={pid}>
                          {idx > 0 && '、'}
                          <span style={{ color: 'var(--color-black)' }}>
                            {evaluatorNameById.value[pid] ?? pid}
                          </span>
                        </span>
                      ))}
                    </div>
                  )}
                  <div style={{ display: 'flex', alignItems: 'center', gap: '6px', marginBottom: criterion ? '8px' : '14px', flexWrap: 'wrap' }}>
                    <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-gray)' }}>
                      指标 <code style={{ fontFamily: 'var(--font-mono)' }}>{s.score_name}</code> · {dt}
                    </span>
                    <Tooltip title={s.evaluator_id}>
                      <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-gray)', marginLeft: 'auto', fontFamily: 'var(--font-mono)' }}>
                        {s.evaluator_id.length > 14 ? `${s.evaluator_id.slice(0, 14)}…` : s.evaluator_id}
                      </span>
                    </Tooltip>
                  </div>
                  {/* Evaluation criterion — the rule/prompt's plain-language
                      description. Truncated to one line; full text in tooltip.
                      This is *what the judgment is based on*, the most
                      "context"-bearing field on the card. */}
                  {criterion && (
                    <Tooltip title={criterion} placement="topLeft">
                      <div
                        style={{
                          fontSize: 'var(--text-xs)',
                          color: 'var(--color-gray)',
                          marginBottom: '12px',
                          padding: '6px 10px',
                          background: '#fafafa',
                          borderRadius: '6px',
                          overflow: 'hidden',
                          textOverflow: 'ellipsis',
                          whiteSpace: 'nowrap',
                          cursor: 'help',
                        }}
                      >
                        <span style={{ color: 'var(--color-black)' }}>评估标准：</span>
                        {criterion}
                      </div>
                    </Tooltip>
                  )}
                  {(dt === 'categorical' || dt === 'boolean') && s.categorical && (
                    <CategoricalBars agg={s.categorical} />
                  )}
                  {dt === 'numeric' && s.numeric && <NumericCards agg={s.numeric} />}
                  {dt === 'text' && s.text && (
                    <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '6px' }}>
                      <div style={{ background: '#fafafa', borderRadius: '6px', padding: '8px', textAlign: 'center' }}>
                        <div style={{ fontSize: '15px', fontWeight: 600 }}>{s.text.total}</div>
                        <div style={{ fontSize: '10px', color: 'var(--color-gray)' }}>total</div>
                      </div>
                      <div style={{ background: '#fafafa', borderRadius: '6px', padding: '8px', textAlign: 'center' }}>
                        <div style={{ fontSize: '15px', fontWeight: 600, color: '#888' }}>{s.text.error_count}</div>
                        <div style={{ fontSize: '10px', color: 'var(--color-gray)' }}>error</div>
                      </div>
                    </div>
                  )}
                </div>
              );
            })}
          </div>

          {/* Agreement metrics */}
          {r.agreement.length > 0 && (
            <>
              <h3 style={{ fontSize: 'var(--text-base)', fontWeight: 600, color: 'var(--color-black)', margin: '0 0 12px' }}>一致性指标</h3>
              <div style={{ display: 'grid', gap: '12px' }}>
                {r.agreement.map((ag, i) => {
                  const passed = ag.passed;
                  const matrix = ag.confusion_matrix;
                  const labels = matrix
                    ? Array.from(new Set([
                      ...Object.keys(matrix),
                      ...Object.values(matrix).flatMap(row => Object.keys(row)),
                    ])).sort()
                    : [];
                  const primaryName = evaluatorNameById.value[ag.primary_evaluator_id] ?? ag.primary_evaluator_id;
                  const calibratorName = evaluatorNameById.value[ag.calibrator_evaluator_id] ?? ag.calibrator_evaluator_id;
                  return (
                    <div
                      key={i}
                      style={{
                        background: 'var(--color-white)',
                        borderRadius: 'var(--radius-lg)',
                        padding: '18px 20px',
                        boxShadow: 'var(--shadow-soft)',
                        ...(passed === false ? { outline: '1px solid rgba(255,59,48,0.32)' }
                          : passed === true ? { outline: '1px solid rgba(52,199,89,0.32)' } : {}),
                      }}
                    >
                      {/* Title row */}
                      <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap' }}>
                        <strong style={{ fontSize: 'var(--text-sm)', color: 'var(--color-black)' }}>
                          {primaryName} ↔ {calibratorName}
                        </strong>
                        <StatusChip kind="neutral">{ag.method}</StatusChip>
                        <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-gray)', marginLeft: 'auto' }}>
                          配对样本 {ag.overlap_count}
                          {ag.raw_agreement != null && ` · 原始一致率 ${formatPct(ag.raw_agreement)}`}
                        </span>
                      </div>

                      {/* Headline value — large, the user-asked "最终值".
                          When status != ok the value is null (insufficient
                          / invalid_method / error). We show "—" and a
                          one-sentence explanation underneath instead of a
                          missing big number that confuses the reader. */}
                      <div
                        style={{
                          display: 'flex',
                          alignItems: 'baseline',
                          gap: '12px',
                          marginTop: '12px',
                          marginBottom: '6px',
                          flexWrap: 'wrap',
                        }}
                      >
                        <span style={{ fontSize: '11px', color: 'var(--color-gray)', textTransform: 'uppercase', letterSpacing: '0.5px' }}>
                          一致性最终值
                        </span>
                        <span
                          style={{
                            fontSize: '28px',
                            fontWeight: 700,
                            lineHeight: 1,
                            color: passed === true ? '#1C8C3A' : passed === false ? 'var(--color-error)' : 'var(--color-black)',
                          }}
                        >
                          {formatNum(ag.value, 3)}
                        </span>
                        {ag.threshold_operator && ag.threshold_value != null && ag.value != null && (
                          <StatusChip kind={passed === true ? 'success' : passed === false ? 'error' : 'neutral'}>
                            {passed === true ? '通过' : passed === false ? '未通过' : '未判定'}
                            {' · 阈值 '}{ag.threshold_operator} {ag.threshold_value}
                          </StatusChip>
                        )}
                        {ag.status === 'insufficient' && <StatusChip kind="warning">样本不足，未计算</StatusChip>}
                        {ag.status === 'invalid_method' && <StatusChip kind="warning">方法不兼容</StatusChip>}
                        {ag.status === 'error' && <StatusChip kind="error">计算失败</StatusChip>}
                      </div>

                      {/* Plain-language explanation for non-ok status and
                          backend-supplied notes. ``insufficient`` is the
                          common one — we expand "need >= 30 ..." to a full
                          sentence with actionable hint. */}
                      {(() => {
                        const explained = explainAgreementStatus(ag.status, ag);
                        if (!explained && !ag.message) return null;
                        return (
                          <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-gray)', marginBottom: '12px', lineHeight: 1.55 }}>
                            {explained ?? ag.message}
                          </div>
                        );
                      })()}

                      {matrix && labels.length > 0 && (
                        <ConfusionMatrix
                          matrix={matrix}
                          primaryLabels={labels}
                          calibratorLabels={labels}
                          primaryEvaluatorId={ag.primary_evaluator_id}
                          onCellClick={(p, c) => goToSamples(ag.primary_evaluator_id, p, c)}
                        />
                      )}

                      {ag.scatter && ag.scatter.length > 0 && !matrix && (
                        <div style={{ marginTop: '10px', fontSize: 'var(--text-xs)', color: 'var(--color-gray)' }}>
                          numeric scatter 数据已返回（{ag.scatter.length} 点），可视化将在后续版本中加入
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            </>
          )}

          {r.agreement.length === 0 && evaluatorScores.value.length > 0 && (
            <div style={{ fontSize: '12px', color: 'var(--color-gray)' }}>
              此实验未配置一致性指标
            </div>
          )}

          <div style={{ marginTop: '20px', fontSize: '11px', color: 'var(--color-gray)' }}>
            样本数 {r.sample_count} · judgments {r.judgment_count}
            {r.updated_at && ` · 更新于 ${new Date(r.updated_at).toLocaleString('zh-CN')}`}
          </div>
        </div>
      );
    };
  },
});
