import {
  CheckCircleOutlined,
  ExclamationCircleOutlined,
  ReloadOutlined,
} from '@ant-design/icons-vue';
import { Alert, Button, Empty, Spin, message } from 'ant-design-vue';
import { computed, defineComponent, onMounted, ref, watch, type PropType } from 'vue';

import { usePolling } from '@/hooks/use-polling';
import LifesaverResource from '@/resources/lifesaver';

import StatusChip from '../../components/StatusChip';
import { renderMarkdown } from './report-markdown';

const ACTIVE_RUN_STATUSES = new Set([
  'pending',
  'running',
  'waiting_review',
  'cancelling',
]);

interface Proposal {
  title?: string;
  rationale?: string;
  expected_impact?: string | null;
  supporting_sample_ids?: string[];
}

interface CaseExample {
  sample_id?: string;
  record_id?: string;
  summary?: string;
}

interface EvalReport {
  report_id: string;
  run_id: string;
  title: string;
  content_markdown: string;
  proposals: Proposal[];
  examples: CaseExample[];
  status: 'ok' | 'error' | string;
  error_message: string | null;
  created_at: string | null;
  updated_at: string | null;
}

/** Spec §4.5.3 plan C: split layout — markdown on the left, structured
 * proposals/examples on the right. The chips on the right are the
 * primary navigation device into the Samples tab. */
export default defineComponent({
  name: 'ReportTab',
  props: {
    runId: { type: String, required: true },
    runStatus: { type: String, required: true },
    /** Frozen spec snapshot from the run row — used to decide whether
     * regeneration even makes sense. The backend's regenerate endpoint
     * returns CONFLICT when ``spec_snapshot.analyzer_spec`` is null,
     * so without this gate the user gets a confusing error toast. */
    spec: { type: Object as PropType<any>, default: null },
  },
  emits: ['navigate-samples'],
  setup(props, { emit }) {
    const report = ref<EvalReport | null>(null);
    const loading = ref(false);
    const regenerating = ref(false);
    const lastUpdatedAt = ref<string | null>(null);

    /** ``analyzer_spec`` lives on the spec snapshot. Without it, this
     * run was launched without analysis enabled; regeneration would
     * always fail with CONFLICT. Drives whether we render the
     * 「重新生成 / 生成报告」 button at all. */
    const hasAnalyzer = computed(
      () => !!props.spec?.analyzer_spec,
    );

    const load = async (silent = false) => {
      if (!silent) loading.value = true;
      try {
        const res = await LifesaverResource.getRunReport({ runId: props.runId });
        const body = res?.data?.body as EvalReport | null;
        // Detect when ``updated_at`` advances after a regenerate so we
        // can flip out of the "regenerating" state.
        if (
          regenerating.value
          && body?.updated_at
          && body.updated_at !== lastUpdatedAt.value
        ) {
          regenerating.value = false;
          message.success('报告已更新');
        }
        report.value = body || null;
        lastUpdatedAt.value = body?.updated_at ?? null;
      } catch {
        // ignore
      } finally {
        if (!silent) loading.value = false;
      }
    };

    onMounted(load);

    // Watch runId in case the user navigates between runs without unmount.
    watch(() => props.runId, () => {
      regenerating.value = false;
      lastUpdatedAt.value = null;
      report.value = null;
      void load();
    });

    /** Spec §6.1: poll /report every 5s while:
     *   - regenerate is in flight (regenerating === true), OR
     *   - run status is 'running' (analyzer hasn't run), OR
     *   - the report is missing on a non-terminal run. */
    usePolling<unknown>({
      fetcher: () => load(true),
      shouldPoll: () => {
        if (regenerating.value) return true;
        if (props.runStatus === 'running') return true;
        if (report.value === null && ACTIVE_RUN_STATUSES.has(props.runStatus)) return true;
        return false;
      },
      interval: 5000,
    });

    const triggerRegenerate = async () => {
      regenerating.value = true;
      try {
        await LifesaverResource.regenerateReport({ runId: props.runId });
        message.success('已开始重新生成报告');
        // Snapshot the timestamp so the watcher above detects the bump.
        lastUpdatedAt.value = report.value?.updated_at ?? null;
      } catch {
        regenerating.value = false;
      }
    };

    /** Cross-tab nav: hand the sample_id up to the parent so it can
     * flip the active tab AND write the URL in a single ``router.replace``.
     * Doing both here causes a race — our ``router.replace`` is async,
     * but the parent's ``watch(activeTab)`` synchronously fires another
     * ``router.replace`` (with the *old* ``route.query``) that
     * overwrites the ``sample_id`` we just wrote. Spec §4.5.4. */
    const goToSample = (sampleId: string) => {
      emit('navigate-samples', { sampleId });
    };

    return () => {
      // Loading the very first time.
      if (loading.value && !report.value) {
        return (
          <div style={{ padding: '60px 0', textAlign: 'center' }}>
            <Spin />
          </div>
        );
      }

      // No report row yet.
      if (!report.value) {
        const isActive = ACTIVE_RUN_STATUSES.has(props.runStatus);
        const canRegenerate =
          hasAnalyzer.value
          && (props.runStatus === 'completed' || props.runStatus === 'failed');
        return (
          <Empty
            description={!hasAnalyzer.value
              ? '此 Run 启动时未开启分析器，无法生成分析报告'
              : isActive
                ? '分析报告尚未生成 — Pipeline 仍在执行中'
                : '此 Run 尚未产生分析报告'
            }
            image={Empty.PRESENTED_IMAGE_SIMPLE}
            style={{ padding: '60px 0' }}
          >
            {canRegenerate && (
              <Button
                type="primary"
                icon={<ReloadOutlined />}
                loading={regenerating.value}
                onClick={triggerRegenerate}
              >
                生成报告
              </Button>
            )}
          </Empty>
        );
      }

      const r = report.value;
      const inProgress = regenerating.value || (props.runStatus === 'running');

      return (
        <div>
          {/* Toolbar — title + regenerate state */}
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: '10px',
              padding: '8px 14px',
              background: '#FAFAFC',
              border: '1px solid #EEEEF2',
              borderRadius: 'var(--radius-md)',
              marginBottom: '14px',
            }}
          >
            <strong style={{ fontSize: 'var(--text-base)', color: 'var(--color-black)' }}>{r.title || '分析报告'}</strong>
            {r.status === 'error' && (
              <StatusChip kind="error">
                <ExclamationCircleOutlined style={{ marginRight: '4px' }} /> 生成失败
              </StatusChip>
            )}
            {r.status === 'ok' && !inProgress && (
              <StatusChip kind="success">
                <CheckCircleOutlined style={{ marginRight: '4px' }} /> 已生成
              </StatusChip>
            )}
            {inProgress && (
              <StatusChip kind="info">
                <Spin size="small" style={{ marginRight: '4px' }} /> 生成中
              </StatusChip>
            )}
            <span style={{ fontSize: 'var(--text-sm)', color: 'var(--color-gray)' }}>
              {r.updated_at && `更新于 ${new Date(r.updated_at).toLocaleString('zh-CN')}`}
            </span>
            {/* Toolbar 「重新生成」 has been removed for healthy reports —
                a successfully generated report shouldn't invite the user
                to clobber it.  Regeneration is still available from the
                inline error banner below when ``status === 'error'``,
                and from the empty state when no report exists yet. */}
          </div>

          {/* Error report status — show banner with retry. ``action``
              must be passed as a SLOT in ant-design-vue (the React port
              uses a prop) — passing it as a prop silently rendered
              nothing, which is why the retry button used to disappear. */}
          {r.status === 'error' && (
            <Alert
              type="error"
              showIcon
              message="分析报告生成失败"
              description={r.error_message || '未知错误，请点击「重新生成」重试'}
              style={{ marginBottom: '12px' }}
              v-slots={{
                action: () => hasAnalyzer.value ? (
                  <Button
                    size="small"
                    type="primary"
                    loading={regenerating.value}
                    onClick={triggerRegenerate}
                  >再次重试</Button>
                ) : null,
              }}
            />
          )}

          {/* Body — split into markdown (left, 60%) + structured side (right, 40%) */}
          <div
            style={{
              display: 'grid',
              gridTemplateColumns: 'minmax(0, 3fr) minmax(0, 2fr)',
              gap: '14px',
            }}
          >
            {/* LEFT: full markdown */}
            <div
              style={{
                background: 'var(--color-white)',
                borderRadius: 'var(--radius-lg)',
                padding: '24px 28px',
                boxShadow: 'var(--shadow-soft)',
              }}
            >
              {r.content_markdown ? (
                <div
                  class="report-md"
                  style={{ fontSize: 'var(--text-sm)', lineHeight: '1.7' }}
                  innerHTML={renderMarkdown(r.content_markdown)}
                />
              ) : (
                <div style={{ color: 'var(--color-gray)', fontSize: 'var(--text-sm)' }}>
                  报告正文为空
                </div>
              )}
            </div>

            {/* RIGHT: structured proposals + examples */}
            <div style={{ display: 'flex', flexDirection: 'column', gap: '12px' }}>
              <div
                style={{
                  background: 'var(--color-white)',
                  borderRadius: 'var(--radius-lg)',
                  padding: '16px 18px',
                  boxShadow: 'var(--shadow-soft)',
                }}
              >
                <div style={{ fontSize: 'var(--text-sm)', fontWeight: 600, color: 'var(--color-black)', marginBottom: '10px' }}>
                  改进建议{r.proposals.length > 0 && ` (${r.proposals.length})`}
                </div>
                {r.proposals.length === 0 && (
                  <div style={{ fontSize: '11px', color: 'var(--color-gray)' }}>
                    无结构化建议
                  </div>
                )}
                {r.proposals.map((p, i) => {
                  const ids = p.supporting_sample_ids ?? [];
                  return (
                    <div
                      key={i}
                      style={{
                        border: '1px solid #d0e3ff',
                        borderRadius: '6px',
                        padding: '8px 10px',
                        background: 'linear-gradient(180deg, #f7faff, #fff)',
                        marginBottom: '6px',
                      }}
                    >
                      <div style={{ fontWeight: 600, color: '#1677ff', fontSize: '12px' }}>
                        {p.title || '未命名建议'}
                      </div>
                      {p.rationale && (
                        <div style={{ fontSize: '11px', color: '#555', marginTop: '4px', lineHeight: '1.5' }}>
                          {p.rationale}
                        </div>
                      )}
                      {p.expected_impact && (
                        <div style={{ fontSize: '11px', color: 'var(--color-gray)', marginTop: '4px' }}>
                          预期影响：{p.expected_impact}
                        </div>
                      )}
                      {ids.length > 0 && (
                        <div style={{ marginTop: '8px', display: 'flex', flexWrap: 'wrap', gap: '6px' }}>
                          {ids.slice(0, 6).map(id => (
                            <span
                              key={id}
                              style={{
                                display: 'inline-flex',
                                alignItems: 'center',
                                padding: '2px 8px',
                                borderRadius: '999px',
                                fontSize: '10px',
                                fontFamily: 'var(--font-mono)',
                                background: 'var(--color-primary-light)',
                                color: 'var(--color-primary)',
                                cursor: 'pointer',
                              }}
                              onClick={() => goToSample(id)}
                            >{id.length > 12 ? `${id.slice(0, 12)}…` : id}</span>
                          ))}
                          {ids.length > 6 && (
                            <StatusChip kind="neutral">+{ids.length - 6}</StatusChip>
                          )}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>

              <div
                style={{
                  background: 'var(--color-white)',
                  borderRadius: 'var(--radius-lg)',
                  padding: '16px 18px',
                  boxShadow: 'var(--shadow-soft)',
                }}
              >
                <div style={{ fontSize: 'var(--text-sm)', fontWeight: 600, color: 'var(--color-black)', marginBottom: '10px' }}>
                  典型案例{r.examples.length > 0 && ` (${r.examples.length})`}
                </div>
                {r.examples.length === 0 && (
                  <div style={{ fontSize: 'var(--text-sm)', color: 'var(--color-gray)' }}>
                    无典型案例
                  </div>
                )}
                {r.examples.map((ex, i) => (
                  <div
                    key={i}
                    onClick={() => ex.sample_id && goToSample(ex.sample_id)}
                    style={{
                      borderLeft: '3px solid var(--color-warning)',
                      padding: '8px 12px',
                      background: 'rgba(255,149,0,0.06)',
                      borderRadius: '4px',
                      marginBottom: '6px',
                      cursor: ex.sample_id ? 'pointer' : 'default',
                      fontSize: 'var(--text-sm)',
                      lineHeight: '1.5',
                    }}
                  >
                    {ex.sample_id && (
                      <code style={{ marginRight: '6px', fontWeight: 600, fontFamily: 'var(--font-mono)' }}>{ex.sample_id}</code>
                    )}
                    {ex.summary || <span style={{ color: 'var(--color-gray)' }}>—</span>}
                  </div>
                ))}
              </div>
            </div>
          </div>

          <style>{`
            .report-md h1 { font-size: 18px; font-weight: 600; margin: 18px 0 8px; }
            .report-md h2 { font-size: 16px; font-weight: 600; margin: 16px 0 6px; }
            .report-md h3 { font-size: 14px; font-weight: 600; margin: 12px 0 4px; }
            .report-md p { margin: 6px 0; }
            .report-md ul, .report-md ol { padding-left: 22px; margin: 6px 0; }
            .report-md code { background: #f5f5f5; padding: 0 4px; border-radius: 3px; font-size: 12px; }
            .report-md pre { background: #fafafa; padding: 10px; border-radius: 6px; overflow: auto; font-size: 11px; }
            .report-md blockquote { border-left: 3px solid #d9d9d9; padding-left: 10px; color: #666; margin: 8px 0; }
            .report-md table { border-collapse: collapse; margin: 8px 0; }
            .report-md table th, .report-md table td { border: 1px solid #f0f0f0; padding: 4px 8px; }
          `}</style>
        </div>
      );
    };
  },
});
