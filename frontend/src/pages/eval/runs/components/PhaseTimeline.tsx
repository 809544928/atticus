import { CheckOutlined, CloseOutlined, LoadingOutlined } from '@ant-design/icons-vue';
import { computed, defineComponent, type PropType } from 'vue';

const PHASE_ORDER = ['sample', 'evaluate', 'result', 'analyze'] as const;

const PHASE_LABEL: Record<string, string> = {
  sample: 'sample',
  evaluate: 'evaluate',
  result: 'result',
  analyze: 'analyze',
};

interface PhaseTimelineEntry {
  started_at?: string;
  completed_at?: string;
  skipped?: boolean;
}

function formatDuration(start?: string, end?: string): string {
  if (!start) return '';
  const s = new Date(start).getTime();
  const e = end ? new Date(end).getTime() : Date.now();
  const seconds = Math.max(0, Math.round((e - s) / 1000));
  if (seconds < 60) return `${seconds}s`;
  const m = Math.floor(seconds / 60);
  const sec = seconds % 60;
  if (m < 60) return `${m}m${sec.toString().padStart(2, '0')}s`;
  const h = Math.floor(m / 60);
  return `${h}h${(m % 60).toString().padStart(2, '0')}m`;
}

/**
 * Phase progress strip on the Run-detail status header.
 *
 * Spec §6 plan B: chip series with shimmer on the active phase, plus
 * a thin progress bar under the active phase when it's the evaluate
 * phase (where ``phase_counts.evaluate_done / expected_total`` gives
 * meaningful sub-phase resolution). Sample / result / analyze are
 * single-job phases — for those we show a spinner only.
 */
export default defineComponent({
  name: 'PhaseTimeline',
  props: {
    status: { type: String, required: true },
    currentPhase: { type: String as PropType<string | null>, default: null },
    phaseTimeline: {
      type: Object as PropType<Record<string, PhaseTimelineEntry>>,
      default: () => ({}),
    },
    phaseCounts: {
      type: Object as PropType<Record<string, any>>,
      default: () => ({}),
    },
    sampleCount: { type: Number, default: 0 },
  },
  setup(props) {
    const evaluateProgress = computed(() => {
      const done = Number(props.phaseCounts?.evaluate_done ?? 0);
      const expected = Number(props.phaseCounts?.evaluate_expected ?? 0);
      if (!expected) return null;
      const pct = Math.min(100, Math.round((done / expected) * 100));
      return { done, expected, pct };
    });

    return () => {
      const status = props.status;
      const cancelling = status === 'cancelling';
      const cancelled = status === 'cancelled';
      const failed = status === 'failed';

      return (
        <div style={{ display: 'flex', alignItems: 'center', gap: '6px', flexWrap: 'wrap' }}>
          {PHASE_ORDER.map((phase, idx) => {
            const entry = props.phaseTimeline?.[phase];
            const completedAt = entry?.completed_at;
            const startedAt = entry?.started_at;
            const skipped = entry?.skipped;
            const isCurrent = props.currentPhase === phase;

            // Decide the visual state.
            let state: 'done' | 'active' | 'todo' | 'skipped' | 'failed' | 'cancel';
            if (skipped) state = 'skipped';
            else if (completedAt) state = 'done';
            else if (isCurrent && (cancelling || cancelled)) state = 'cancel';
            else if (isCurrent && failed) state = 'failed';
            else if (isCurrent || (startedAt && !completedAt)) state = 'active';
            else state = 'todo';

            // Aligned with the SF System Colors used by the rest of
            // atticus (see ``--color-*`` tokens in global.less).
            const colors: Record<typeof state, { bg: string; fg: string; border: string }> = {
              done:    { bg: 'rgba(52,199,89,0.14)',   fg: '#1C8C3A',           border: 'rgba(52,199,89,0.32)' },
              active:  { bg: 'var(--color-primary)',   fg: '#fff',              border: 'var(--color-primary)' },
              todo:    { bg: 'rgba(142,142,147,0.10)', fg: 'var(--color-gray)', border: 'transparent' },
              skipped: { bg: '#FAFAFC',                fg: '#BBBBC0',           border: 'transparent' },
              failed:  { bg: 'rgba(255,59,48,0.10)',   fg: 'var(--color-error)', border: 'rgba(255,59,48,0.28)' },
              cancel:  { bg: 'rgba(255,149,0,0.12)',   fg: '#C26900',           border: 'rgba(255,149,0,0.28)' },
            };
            const c = colors[state];

            const duration = state === 'done' || (state === 'active' && startedAt)
              ? formatDuration(startedAt, completedAt)
              : '';

            const icon = state === 'done' ? <CheckOutlined style={{ marginRight: '3px' }} />
              : state === 'active' ? <LoadingOutlined spin style={{ marginRight: '3px' }} />
              : (state === 'failed' || state === 'cancel') ? <CloseOutlined style={{ marginRight: '3px' }} />
              : null;

            return (
              <>
                <span
                  key={phase}
                  style={{
                    background: c.bg,
                    color: c.fg,
                    border: `1px solid ${c.border}`,
                    borderRadius: '12px',
                    padding: '3px 10px',
                    fontSize: '11px',
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: '4px',
                    fontWeight: state === 'active' ? 500 : 400,
                  }}
                >
                  {icon}
                  {PHASE_LABEL[phase]}
                  {state === 'skipped' && <span style={{ marginLeft: '3px', fontStyle: 'italic' }}>skipped</span>}
                  {duration && <span style={{ marginLeft: '3px', opacity: 0.85 }}>{duration}</span>}
                  {state === 'active' && phase === 'evaluate' && evaluateProgress.value && (
                    <span style={{ marginLeft: '3px', opacity: 0.85 }}>
                      {evaluateProgress.value.done}/{evaluateProgress.value.expected}
                    </span>
                  )}
                </span>
                {idx < PHASE_ORDER.length - 1 && (
                  <span style={{ color: '#bbb', fontSize: '10px' }}>→</span>
                )}
              </>
            );
          })}

          {/* Sub-phase progress bar (evaluate only) */}
          {evaluateProgress.value && props.currentPhase === 'evaluate' && (
            <div style={{ flex: '1 0 100%', marginTop: '4px' }}>
              <div
                style={{
                  height: '4px',
                  background: 'var(--color-primary-light)',
                  borderRadius: '2px',
                  overflow: 'hidden',
                }}
              >
                <div
                  style={{
                    width: `${evaluateProgress.value.pct}%`,
                    height: '100%',
                    background: 'var(--color-primary)',
                    transition: 'width 0.3s',
                  }}
                />
              </div>
              <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-gray)', marginTop: '4px' }}>
                evaluate {evaluateProgress.value.pct}% ·
                {' '}{evaluateProgress.value.done}/{evaluateProgress.value.expected} jobs
              </div>
            </div>
          )}
        </div>
      );
    };
  },
});
