import {
  ExportOutlined,
  LeftOutlined,
  RightOutlined,
} from '@ant-design/icons-vue';
import { Button, Drawer, Empty, Spin, Tooltip } from 'ant-design-vue';
import { computed, defineComponent, ref, watch, type PropType } from 'vue';

import LifesaverResource from '@/resources/lifesaver';

import ContentBlock from './ContentBlock';
import StatusChip from './StatusChip';

export interface SampleDrawerRef {
  run_id: string;
  sample_id: string;
}

interface ReviewTaskInfo {
  task_id: string;
  evaluator_id: string;
  status: string;
  assignee: string | null;
  assigned_by: string | null;
  blind_to: string[];
  due_at: string | null;
  created_at: string | null;
  updated_at: string | null;
  reassign_count: number;
  previous_reviewers: string[];
}

interface SelectedContent {
  path?: string;
  /** Selector kind that produced this content (jsonpath / agent /
   * unified_agent). Determines the small label rendered next to the
   * input/output title. */
  kind?: string;
  modality?: string;
  value?: any;
  /** Reasoning emitted by an agent selector — not present for jsonpath. */
  reasoning?: string;
  /** Actual model the agent used (filled in by eval-runtime; only
   * present for agent / unified_agent selectors). */
  model?: string;
  error?: string;
}

interface JudgmentDetail {
  judgment_id: string;
  evaluator_id: string;
  evaluator_name: string;
  evaluator_kind: string;
  evaluator_version: string;
  is_calibrator: boolean;
  criterion: string;
  score_name: string;
  score_data_type: string;
  value: boolean | number | string | null;
  reasoning: string | null;
  error_message: string | null;
  metadata: Record<string, any>;
  created_at: string | null;
  selected_input: SelectedContent | null;
  selected_output: SelectedContent | null;
  review_task: ReviewTaskInfo | null;
}

interface SampleDetail {
  sample_id: string;
  record_id: string;
  run_id: string;
  record: Record<string, any>;
  sample: Record<string, any>;
  judgments: JudgmentDetail[];
}

const KIND_LABEL: Record<string, string> = {
  rule: '规则',
  llm_judge: 'LLM',
  human: '人工',
};

const DATA_TYPE_LABEL: Record<string, string> = {
  boolean: '布尔',
  categorical: '分类',
  numeric: '数值',
  text: '文本',
};

function fmtTime(iso: string | null | undefined): string {
  if (!iso) return '—';
  return new Date(iso).toLocaleString('zh-CN', {
    month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit',
  });
}

function fmtElapsed(start: string | null, end: string | null): string {
  if (!start || !end) return '';
  const seconds = Math.max(0, Math.round((new Date(end).getTime() - new Date(start).getTime()) / 1000));
  if (seconds < 60) return `${seconds}s`;
  const m = Math.floor(seconds / 60);
  if (m < 60) return `${m}m${seconds % 60}s`;
  const h = Math.floor(m / 60);
  return `${h}h${m % 60}m`;
}

function formatValue(v: unknown, dataType: string): string {
  if (v == null) return '—';
  if (dataType === 'boolean') return v ? 'true' : 'false';
  if (dataType === 'numeric' && typeof v === 'number') return Number(v).toFixed(2);
  return String(v);
}

function valueChipKind(v: unknown, dataType: string): 'success' | 'error' | 'info' | 'neutral' {
  if (v == null) return 'neutral';
  if (dataType === 'boolean') return v ? 'success' : 'error';
  if (dataType === 'categorical') return 'info';
  return 'neutral';
}

/** Decide what the left panel should show for one ``selected_*`` slot.
 *
 * The actual value rendering (Markdown / JSON pretty-print / primitive)
 * is delegated to ``ContentBlock`` so this drawer stays visually
 * identical to ``ReviewDrawer``/``RecordViewer``. This helper only
 * picks between "render a block", "show an inline error", and "show a
 * placeholder when no selector is configured".
 */
type SelectedRender =
  | { kind: 'block'; value: unknown }
  | { kind: 'placeholder'; text: string };

function selectedRender(content: SelectedContent | null | undefined): SelectedRender {
  if (!content) return { kind: 'placeholder', text: '此评估器未配置选择器' };
  if (content.error) return { kind: 'placeholder', text: `选择器报错：${content.error}` };
  if (content.value == null) return { kind: 'placeholder', text: '—' };
  return { kind: 'block', value: content.value };
}

interface CalibratorPair {
  primary_evaluator_id: string;
  calibrator_evaluator_id: string;
}

/**
 * Sample detail drawer used by the Run-detail Samples tab. Sibling of
 * ``ReviewDrawer`` — shows a list of evaluator+calibrator pairs on
 * the left, with the currently-focused judgment's *actual* selected
 * input / output on the right (different evaluators may have
 * different selectors, so each judgment shows its own slice).
 */
export default defineComponent({
  name: 'SampleDrawer',
  props: {
    open: { type: Boolean, default: false },
    samples: { type: Array as PropType<SampleDrawerRef[]>, default: () => [] },
    currentIndex: { type: Number, default: 0 },
    /** Pairs from ``spec.result_spec.agreements`` so the drawer can
     * group primary + calibrator into the same evaluator card and
     * highlight rows with disagreement. */
    calibratorPairs: { type: Array as PropType<CalibratorPair[]>, default: () => [] },
    /** Optional Langfuse base URL for the "open trace" affordance. */
    langfuseTraceUrl: { type: String, default: '' },
  },
  emits: ['update:open', 'update:currentIndex'],
  setup(props, { emit }) {
    const detail = ref<SampleDetail | null>(null);
    const loading = ref(false);
    /** Active judgment for the LEFT panel: the user can flip between
     * primary / calibrator within a card to inspect the calibrator's
     * own selected input/output. Defaults to the first card's primary. */
    const activeJudgmentId = ref<string | null>(null);

    const currentRef = computed<SampleDrawerRef | null>(() => {
      if (!props.samples.length) return null;
      const idx = Math.max(0, Math.min(props.currentIndex, props.samples.length - 1));
      return props.samples[idx] ?? null;
    });

    const load = async () => {
      const ref0 = currentRef.value;
      if (!ref0) return;
      loading.value = true;
      try {
        const res = await LifesaverResource.getRunSampleDetail({
          runId: ref0.run_id,
          sampleId: ref0.sample_id,
        });
        detail.value = (res?.data?.body || null) as SampleDetail | null;
        // Reset the active judgment to the first non-calibrator one.
        const firstPrimary = detail.value?.judgments.find(j => !j.is_calibrator)
          ?? detail.value?.judgments[0];
        activeJudgmentId.value = firstPrimary?.judgment_id ?? null;
      } catch {
        // ignore — keep last data displayed
      } finally {
        loading.value = false;
      }
    };

    watch(() => [props.open, currentRef.value?.sample_id], () => {
      if (props.open && currentRef.value) {
        detail.value = null;
        void load();
      }
    });

    const goPrev = () => {
      if (props.currentIndex > 0) emit('update:currentIndex', props.currentIndex - 1);
    };
    const goNext = () => {
      if (props.currentIndex < props.samples.length - 1) {
        emit('update:currentIndex', props.currentIndex + 1);
      }
    };

    const close = () => emit('update:open', false);

    /** Group judgments into evaluator cards: primary + paired calibrator. */
    const cards = computed(() => {
      const d = detail.value;
      if (!d) return [];

      const primaryByEval = new Map<string, JudgmentDetail>();
      const calibratorByEval = new Map<string, JudgmentDetail>();
      for (const j of d.judgments) {
        if (j.is_calibrator) calibratorByEval.set(j.evaluator_id, j);
        else primaryByEval.set(j.evaluator_id, j);
      }

      const pairLookup = new Map<string, string>();
      for (const p of props.calibratorPairs) {
        pairLookup.set(p.primary_evaluator_id, p.calibrator_evaluator_id);
      }

      type Card = {
        primary: JudgmentDetail;
        calibrator: JudgmentDetail | null;
        disagree: boolean;
      };

      const out: Card[] = [];
      const consumed = new Set<string>();
      for (const primary of primaryByEval.values()) {
        const calId = pairLookup.get(primary.evaluator_id);
        let cal: JudgmentDetail | null = null;
        if (calId) {
          cal = calibratorByEval.get(calId) ?? null;
          if (cal) consumed.add(calId);
        }
        const disagree = !!cal
          && primary.value !== null
          && cal.value !== null
          && primary.value !== cal.value;
        out.push({ primary, calibrator: cal, disagree });
      }
      for (const cal of calibratorByEval.values()) {
        if (consumed.has(cal.evaluator_id)) continue;
        out.push({ primary: cal, calibrator: null, disagree: false });
      }
      return out;
    });

    /** Look up the active judgment for the LEFT panel. */
    const activeJudgment = computed<JudgmentDetail | null>(() => {
      const d = detail.value;
      if (!d || !activeJudgmentId.value) return null;
      return d.judgments.find(j => j.judgment_id === activeJudgmentId.value) ?? null;
    });

    return () => {
      const ref0 = currentRef.value;
      const total = props.samples.length;
      return (
        <Drawer
          open={props.open}
          onClose={close}
          width={1200}
          title={null}
          destroyOnClose
          bodyStyle={{ padding: 0, height: '100%', overflow: 'hidden' }}
          v-slots={{
            header: () => (
              <div style={{ display: 'flex', alignItems: 'center', gap: '10px', padding: '6px 0' }}>
                <Button size="small" disabled={props.currentIndex === 0} onClick={goPrev} icon={<LeftOutlined />} />
                <span style={{ fontSize: '12px', color: '#888' }}>
                  {total > 0 ? `${props.currentIndex + 1} / ${total}` : '0 / 0'}
                </span>
                <Button size="small" disabled={props.currentIndex >= total - 1} onClick={goNext} icon={<RightOutlined />} />
                {ref0 && (
                  <code style={{ fontSize: '13px', color: '#444', marginLeft: '4px' }}>
                    {ref0.sample_id.length > 24 ? `${ref0.sample_id.slice(0, 24)}…` : ref0.sample_id}
                  </code>
                )}
                {detail.value?.record_id && (
                  <Tooltip title={detail.value.record_id}>
                    <span style={{ fontSize: '12px', color: '#aaa' }}>
                      record: {detail.value.record_id.length > 22
                        ? `${detail.value.record_id.slice(0, 22)}…`
                        : detail.value.record_id}
                    </span>
                  </Tooltip>
                )}
                {props.langfuseTraceUrl && detail.value?.record_id && (
                  <a
                    href={`${props.langfuseTraceUrl.replace(/\/$/, '')}/${detail.value.record_id}`}
                    target="_blank"
                    rel="noreferrer"
                    style={{ fontSize: '12px', marginLeft: '4px' }}
                  >Langfuse <ExportOutlined /></a>
                )}
              </div>
            ),
          }}
        >
          {loading.value && !detail.value ? (
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', padding: '60px 0' }}>
              <Spin size="large" />
            </div>
          ) : !detail.value ? (
            <Empty description="样本不存在或加载失败" style={{ padding: '60px 0' }} />
          ) : (
            // Two-pane layout. Each pane has its own ``overflowY: auto`` —
            // and the ``minHeight: 0`` on every flex parent in the chain
            // is what actually lets the inner ``auto`` overflow trigger
            // (without it, content would push the column taller than
            // the drawer body and the page-level scrollbar would appear
            // instead of an internal one).
            <div style={{ display: 'flex', height: '100%', minHeight: 0 }}>
              {/* LEFT — selected_input / selected_output of the active judgment */}
              <div
                style={{
                  flex: '1 1 58%',
                  borderRight: '1px solid #f0f0f0',
                  padding: '18px 20px',
                  overflowY: 'auto',
                  display: 'flex',
                  flexDirection: 'column',
                  gap: '14px',
                  minHeight: 0,
                  minWidth: 0,
                }}
              >
                {renderActivePanel(activeJudgment.value)}
              </div>

              {/* RIGHT — evaluator card list. Header is sticky so
                  scrolling a long list doesn't lose the "评估结果（N）"
                  context. */}
              <div
                style={{
                  flex: '1 1 42%',
                  overflowY: 'auto',
                  display: 'flex',
                  flexDirection: 'column',
                  minHeight: 0,
                  minWidth: 0,
                }}
              >
                <div
                  style={{
                    position: 'sticky',
                    top: 0,
                    background: '#fff',
                    zIndex: 1,
                    padding: '14px 20px 10px',
                    fontSize: '13px',
                    fontWeight: 600,
                    color: '#333',
                    borderBottom: '1px solid #f0f0f0',
                    display: 'flex',
                    alignItems: 'center',
                    gap: '10px',
                  }}
                >
                  <span>评估结果（{cards.value.length}）</span>
                  {cards.value.length > 1 && (
                    <span style={{ fontSize: '11px', color: '#999', fontWeight: 400, marginLeft: 'auto' }}>
                      点击展开 / 收起
                    </span>
                  )}
                </div>
                <div style={{ padding: '12px 20px 20px', display: 'flex', flexDirection: 'column', gap: '10px' }}>
                  {cards.value.length === 0 && (
                    <Empty description="此样本暂无评估" style={{ padding: '32px 0' }} />
                  )}
                  {cards.value.map(card => renderEvaluatorCard(
                    card,
                    activeJudgmentId.value,
                    (id) => { activeJudgmentId.value = id || null; },
                  ))}
                </div>
              </div>
            </div>
          )}
        </Drawer>
      );
    };
  },
});

/** LEFT panel — show the active judgment's actual input/output as the
 * evaluator saw them. Falls back gracefully when no judgment is
 * selected (e.g. before initial data load). */
function renderActivePanel(active: JudgmentDetail | null) {
  if (!active) {
    return (
      <div style={{ color: '#888', fontSize: '13px', paddingTop: '40px', textAlign: 'center' }}>
        从右侧选择一个评估结果查看其输入 / 输出
      </div>
    );
  }
  const inputView = selectedRender(active.selected_input);
  const outputView = selectedRender(active.selected_output);
  const headerName = active.evaluator_name || active.evaluator_id;
  return (
    <>
      {/* Active-judgment header */}
      <div
        style={{
          padding: '10px 12px',
          background: active.is_calibrator ? 'rgba(255,149,0,0.06)' : 'rgba(108,92,231,0.06)',
          border: `1px solid ${active.is_calibrator ? 'rgba(255,149,0,0.2)' : 'rgba(108,92,231,0.2)'}`,
          borderRadius: '8px',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap' }}>
          <StatusChip kind={active.is_calibrator ? 'warning' : 'info'}>
            {active.is_calibrator ? '校准器' : '评估器'}
          </StatusChip>
          <strong style={{ fontSize: '14px' }}>{headerName}</strong>
          <StatusChip kind="neutral">{KIND_LABEL[active.evaluator_kind] ?? active.evaluator_kind}</StatusChip>
          <span style={{ fontSize: '12px', color: '#888', marginLeft: 'auto' }}>
            该评估器实际看到的输入 / 输出
          </span>
        </div>
        {active.criterion && (
          <div
            style={{
              marginTop: '8px',
              padding: '6px 10px',
              background: '#fff',
              borderRadius: '6px',
              fontSize: '12px',
              color: '#555',
              lineHeight: 1.6,
            }}
          >
            <span style={{ color: '#888', marginRight: '6px' }}>评估标准</span>
            {active.criterion}
          </div>
        )}
      </div>

      {/* Input — rendered via the shared ContentBlock so the visual
          treatment matches RecordViewer (Markdown, foldable, etc). */}
      {renderSelectedSection('输入', 'input', active.selected_input, inputView)}

      {/* Output */}
      {renderSelectedSection('输出', 'output', active.selected_output, outputView)}
    </>
  );
}

const SELECTOR_KIND_LABEL: Record<string, string> = {
  jsonpath: 'jsonpath',
  agent: 'agent',
  unified_agent: 'unified',
};

/** Render one of the two ``selected_*`` blocks.
 *
 * The actual content is delegated to ``ContentBlock`` so it renders
 * identically to the human-review drawer (Markdown for plain strings,
 * pretty-JSON for objects, foldable header). Per-judgment metadata —
 * selector kind, agent reasoning, model used — is kept here as a small
 * meta-row above the block, because it's specific to "what the
 * evaluator saw" and has no equivalent in plain record viewing.
 *
 * No internal ``maxHeight`` / ``overflow`` is applied: the left pane
 * of the drawer already has its own ``overflowY: auto``, so long
 * inputs scroll with the whole pane instead of nesting a second
 * scrollbar.
 */
function renderSelectedSection(
  title: string,
  side: 'input' | 'output',
  content: SelectedContent | null | undefined,
  view: SelectedRender,
) {
  const kindLabel = content?.kind ? SELECTOR_KIND_LABEL[content.kind] ?? content.kind : null;
  return (
    <div>
      <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginBottom: '6px', flexWrap: 'wrap' }}>
        {kindLabel && (
          <StatusChip kind={content?.kind === 'jsonpath' ? 'neutral' : 'primary'}>
            {kindLabel}
          </StatusChip>
        )}
        {content?.modality && (
          <StatusChip kind="neutral">{content.modality}</StatusChip>
        )}
        {content?.model && (
          <code style={{ fontSize: '11px', color: '#888' }}>model: {content.model}</code>
        )}
      </div>
      {content?.reasoning && (
        <div
          style={{
            fontSize: '12px',
            color: '#555',
            lineHeight: 1.6,
            background: '#fff8ec',
            border: '1px solid #f3dfb5',
            borderRadius: '6px',
            padding: '6px 10px',
            marginBottom: '6px',
            whiteSpace: 'pre-wrap',
            wordBreak: 'break-word',
          }}
        >
          <span style={{ color: '#aa7a25', marginRight: '6px' }}>agent 解释</span>
          {content.reasoning}
        </div>
      )}
      {view.kind === 'block' ? (
        <ContentBlock
          label={title}
          theme={side}
          content={view.value}
          path={content?.path ?? ''}
          markdown
        />
      ) : (
        <div
          style={{
            fontSize: '12.5px',
            color: '#888',
            lineHeight: 1.6,
            background: '#fafbfc',
            border: '1px dashed #e4e7eb',
            borderRadius: '6px',
            padding: '12px',
          }}
        >{view.text}</div>
      )}
    </div>
  );
}

/** Stack-style evaluator card. Primary at top; calibrator (if any)
 * underneath — clearly separated, never side-by-side, so the right
 * column stays readable even when many evaluators are present. */
function renderEvaluatorCard(
  card: { primary: JudgmentDetail; calibrator: JudgmentDetail | null; disagree: boolean },
  activeId: string | null,
  setActive: (id: string) => void,
) {
  const { primary, calibrator, disagree } = card;
  // A card is "expanded" when the active judgment lives inside it.
  // Toggle: click the header to expand and activate primary; click
  // again (when already active) to collapse → no judgment is active,
  // left panel shows a placeholder. This naturally enforces "only
  // one card open at a time" without separate state.
  const containsActive = activeId === primary.judgment_id
    || (calibrator && activeId === calibrator.judgment_id);
  const expanded = !!containsActive;
  const onHeaderClick = () => {
    if (expanded) setActive('');                          // collapse
    else setActive(primary.judgment_id);                   // expand + activate primary
  };
  return (
    <div
      key={primary.evaluator_id + (primary.is_calibrator ? '_c' : '')}
      style={{
        border: `1px solid ${disagree ? 'rgba(255,149,0,0.4)' : '#e8e8e8'}`,
        background: '#fff',
        borderRadius: '10px',
        overflow: 'hidden',
      }}
    >
      {/* Card header — always visible; carries a value chip preview
          so the user can scan results without expanding everything. */}
      <div
        onClick={onHeaderClick}
        style={{
          padding: '10px 12px',
          borderBottom: expanded ? '1px solid #f0f0f0' : 'none',
          display: 'flex',
          alignItems: 'center',
          gap: '8px',
          flexWrap: 'wrap',
          cursor: 'pointer',
          background: expanded ? '#fafbff' : '#fff',
          transition: 'background 0.12s',
        }}
      >
        <span
          style={{
            fontSize: '11px',
            color: '#888',
            display: 'inline-block',
            width: '10px',
            transform: expanded ? 'rotate(90deg)' : 'rotate(0deg)',
            transition: 'transform 0.15s',
          }}
        >▶</span>
        <strong style={{ fontSize: '13px', color: '#222' }}>
          {primary.evaluator_name || primary.evaluator_id}
        </strong>
        <StatusChip kind="neutral">{KIND_LABEL[primary.evaluator_kind] ?? primary.evaluator_kind}</StatusChip>
        <StatusChip kind="neutral">{DATA_TYPE_LABEL[primary.score_data_type] ?? primary.score_data_type}</StatusChip>
        {disagree && <StatusChip kind="warning">不一致</StatusChip>}
        <span style={{ marginLeft: 'auto', display: 'inline-flex', gap: '6px', alignItems: 'center' }}>
          <StatusChip kind={valueChipKind(primary.value, primary.score_data_type)}>
            {formatValue(primary.value, primary.score_data_type)}
          </StatusChip>
          {calibrator && (
            <>
              <span style={{ color: '#bbb', fontSize: '11px' }}>vs</span>
              <StatusChip kind={valueChipKind(calibrator.value, calibrator.score_data_type)}>
                {formatValue(calibrator.value, calibrator.score_data_type)}
              </StatusChip>
            </>
          )}
        </span>
      </div>

      {/* Body — only rendered when expanded, so a 10-evaluator sample
          isn't a wall of reasoning text by default. */}
      {expanded && (
        <>
          {renderJudgmentBlock(primary, activeId === primary.judgment_id, false, setActive)}
          {calibrator && (
            <>
              <div style={{ height: '1px', background: '#f0f0f0' }} />
              {renderJudgmentBlock(calibrator, activeId === calibrator.judgment_id, true, setActive)}
            </>
          )}
        </>
      )}
    </div>
  );
}

function renderJudgmentBlock(
  j: JudgmentDetail,
  active: boolean,
  isCalibratorRow: boolean,
  setActive: (id: string) => void,
) {
  const md = j.metadata ?? {};
  const reviewTask = j.review_task;
  return (
    <div
      onClick={() => setActive(j.judgment_id)}
      style={{
        padding: '10px 12px',
        cursor: 'pointer',
        background: active
          ? (isCalibratorRow ? 'rgba(255,149,0,0.08)' : 'rgba(108,92,231,0.06)')
          : (isCalibratorRow ? 'rgba(255,149,0,0.025)' : '#fff'),
        transition: 'background 0.12s',
        borderLeft: active ? `3px solid ${isCalibratorRow ? '#FF9500' : 'var(--color-primary)'}` : '3px solid transparent',
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginBottom: '6px', flexWrap: 'wrap' }}>
        <StatusChip kind={isCalibratorRow ? 'warning' : 'info'}>
          {isCalibratorRow ? '校准器' : '评估器'}
        </StatusChip>
        <StatusChip kind={valueChipKind(j.value, j.score_data_type)}>
          {formatValue(j.value, j.score_data_type)}
        </StatusChip>
        {j.error_message && (
          <Tooltip title={j.error_message}>
            <span><StatusChip kind="error">出错</StatusChip></span>
          </Tooltip>
        )}
        <span style={{ fontSize: '11px', color: '#999', marginLeft: 'auto' }}>
          {fmtTime(j.created_at)}
        </span>
      </div>

      {j.reasoning && (
        <div
          style={{
            fontSize: '12.5px',
            color: '#333',
            lineHeight: 1.6,
            background: '#fafbfc',
            border: '1px solid #eef0f3',
            borderLeft: `3px solid ${isCalibratorRow ? '#f0c970' : '#cfd5e0'}`,
            padding: '6px 10px',
            borderRadius: '4px',
            marginBottom: '6px',
          }}
        >{j.reasoning}</div>
      )}

      {/* Provenance grid — 12px font so it's actually readable. */}
      <div
        style={{
          fontSize: '12px',
          color: '#555',
          lineHeight: 1.6,
          display: 'grid',
          gridTemplateColumns: '60px 1fr',
          rowGap: '2px',
          columnGap: '8px',
        }}
      >
        {j.evaluator_kind === 'llm_judge' && (
          <>
            {md.model && (<><span style={{ color: '#888' }}>模型</span><span><code>{md.model}</code>{md.temperature != null && ` · t=${md.temperature}`}</span></>)}
            {md.prompt_name && (<><span style={{ color: '#888' }}>prompt</span><span>{md.prompt_name}</span></>)}
            {(md.tokens_in != null || md.tokens_out != null) && (
              <><span style={{ color: '#888' }}>tokens</span>
                <span>
                  {md.tokens_in != null && `in ${md.tokens_in}`}
                  {md.tokens_in != null && md.tokens_out != null && ' / '}
                  {md.tokens_out != null && `out ${md.tokens_out}`}
                </span>
              </>
            )}
            {md.latency_ms != null && (<><span style={{ color: '#888' }}>耗时</span><span>{md.latency_ms}ms</span></>)}
          </>
        )}
        {j.evaluator_kind === 'human' && reviewTask && (
          <>
            <><span style={{ color: '#888' }}>评估人</span><span>{reviewTask.assignee || '—'}</span></>
            {reviewTask.created_at && j.created_at && (
              <><span style={{ color: '#888' }}>用时</span><span>{fmtElapsed(reviewTask.created_at, j.created_at)}</span></>
            )}
            {reviewTask.reassign_count > 0 && (
              <><span style={{ color: '#888' }}>重分配</span>
                <span>{reviewTask.reassign_count} 次</span></>
            )}
            {reviewTask.blind_to.length > 0 && (
              <><span style={{ color: '#888' }}>盲审</span>
                <span><StatusChip kind="primary">blind: {reviewTask.blind_to.join(',')}</StatusChip></span>
              </>
            )}
          </>
        )}
        {j.evaluator_kind === 'rule' && md.rule && (
          <><span style={{ color: '#888' }}>规则</span><span><code style={{ fontSize: '11px' }}>{md.rule}</code></span></>
        )}
      </div>
    </div>
  );
}
