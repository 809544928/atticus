import {
  ArrowLeftOutlined,
  ExperimentOutlined,
  FileTextOutlined,
  StopOutlined,
  UnorderedListOutlined,
} from '@ant-design/icons-vue';
import {
  Button,
  Drawer,
  Modal,
  Spin,
  Tabs,
  message,
} from 'ant-design-vue';
import { computed, defineComponent, onMounted, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';

import { usePolling } from '@/hooks/use-polling';
import LifesaverResource from '@/resources/lifesaver';
import { userCanViewEvalCenter } from '@/utils/eval-center-permission';

import SpecCardList from '../components/SpecCardList';
import StatusChip from '../components/StatusChip';
import { formatDateTimeMinute } from '../constants';
import {
  EXPERIMENT_LIST_PATH,
  experimentDetailPath,
  experimentRunsPath,
} from '../routes';
import { styles } from '../styles';
import PhaseTimeline from './components/PhaseTimeline';
import ReportTab from './components/ReportTab';
import ResultTab from './components/ResultTab';
import SamplesTab from './components/SamplesTab';

const ACTIVE_RUN_STATUSES = new Set([
  'pending',
  'running',
  'waiting_review',
  'cancelling',
]);


interface RunResponse {
  run_id: string;
  experiment_id: string;
  status: string;
  current_phase: string | null;
  started_at: string | null;
  completed_at: string | null;
  sample_count: number;
  judgment_count: number;
  phase_counts: Record<string, any>;
  phase_timeline: Record<string, { started_at?: string; completed_at?: string; skipped?: boolean }>;
  error_message: string | null;
  spec_snapshot: any | null;
}

interface ExperimentMeta {
  experiment_id: string;
  name: string;
  is_admin: boolean;
  spec: any;
  datasource: string;
}

type TabKey = 'result' | 'report' | 'samples';

function formatDuration(startedAt: string | null, completedAt: string | null): string {
  if (!startedAt) return '—';
  const start = new Date(startedAt).getTime();
  const end = completedAt ? new Date(completedAt).getTime() : Date.now();
  const seconds = Math.max(0, Math.round((end - start) / 1000));
  if (seconds < 60) return `${seconds}s`;
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  if (m < 60) return `${m}m${s.toString().padStart(2, '0')}s`;
  const h = Math.floor(m / 60);
  return `${h}h${(m % 60).toString().padStart(2, '0')}m`;
}

/**
 * Run-detail page at ``/experiment/:id/runs/:runId``.
 *
 * Layout (spec §4.5, plan C): a sticky status strip on top (always
 * visible regardless of which tab is active), then three core tabs.
 * Spec snapshot is a side drawer trigger in the strip — that's the
 * "this run was launched against THIS spec" deep link.
 *
 * Each tab is implemented as its own component to keep this file from
 * ballooning. The tab components polling-fetch their data; this page
 * polls the run row itself (status / phase / counts).
 */
export default defineComponent({
  name: 'ExperimentRunDetailPage',
  setup() {
    const route = useRoute();
    const router = useRouter();
    /** Track ``route.params.{id,runId}`` reactively — keep these in
     * sync if the route changes without a full unmount/mount, so any
     * polling tick or imperative call uses the current path. */
    const experimentId = computed(() => (route.params.id as string) || '');
    const runId = computed(() => (route.params.runId as string) || '');

    const canView = ref(false);
    const permissionLoaded = ref(false);
    const meta = ref<ExperimentMeta | null>(null);
    const run = ref<RunResponse | null>(null);
    const loading = ref(false);

    const activeTab = ref<TabKey>(
      (route.query.tab as TabKey) === 'report' || (route.query.tab as TabKey) === 'samples'
        ? (route.query.tab as TabKey)
        : 'result',
    );
    const specDrawerOpen = ref(false);

    const isActive = computed(() => run.value && ACTIVE_RUN_STATUSES.has(run.value.status));

    const loadMeta = async () => {
      const id = experimentId.value;
      if (!id) {
        message.error('缺少 experiment_id');
        router.push(EXPERIMENT_LIST_PATH);
        return false;
      }
      try {
        const res = await LifesaverResource.getExperiment({ experimentId: id });
        const body = res?.data?.body;
        if (!body) {
          message.error('实验不存在');
          router.push(EXPERIMENT_LIST_PATH);
          return false;
        }
        meta.value = {
          experiment_id: body.experiment_id,
          name: body.name,
          is_admin: !!body.is_admin,
          spec: body.spec,
          datasource: body.datasource,
        };
        if (!meta.value.is_admin) {
          message.warning('Run 详情仅实验管理员可见');
          router.push(experimentDetailPath(id));
          return false;
        }
        return true;
      } catch {
        message.error('加载实验信息失败');
        return false;
      }
    };

    const loadRun = async () => {
      const id = runId.value;
      if (!id) return;
      loading.value = true;
      try {
        const res = await LifesaverResource.getRun({ runId: id });
        const body = res?.data?.body;
        if (!body) {
          message.error('Run 不存在');
          router.push(experimentRunsPath(experimentId.value));
          return;
        }
        run.value = body as RunResponse;
      } catch {
        // ignore
      } finally {
        loading.value = false;
      }
    };

    onMounted(async () => {
      canView.value = await userCanViewEvalCenter();
      permissionLoaded.value = true;
      if (!canView.value) return;
      const ok = await loadMeta();
      if (ok) await loadRun();
    });

    // Poll run row at 3s while it's in an active state. Stops on terminal.
    const polling = usePolling<unknown>({
      fetcher: loadRun,
      shouldPoll: () =>
        !!runId.value
        && !!run.value
        && ACTIVE_RUN_STATUSES.has(run.value.status),
      interval: 3000,
    });

    /** Latch: when a child tab navigates here via emit (eg. ReportTab's
     * "go to sample" chip), it writes the URL itself in a single
     * ``router.replace`` so we don't fight it. The activeTab watcher
     * skips its own URL write for that one tick.
     *
     * Without this latch the watcher races the child's ``router.replace``:
     * ``activeTab.value = 'samples'`` fires synchronously *before* vue-
     * router has applied the child's query update, so the watcher reads
     * the stale ``route.query`` and overwrites ``sample_id``. */
    const skipNextTabUrlWrite = ref(false);

    // Keep the URL ?tab= synced with the active tab so refresh / share-link
    // preserves user state (spec §4.5.4).
    watch(activeTab, (next) => {
      if (skipNextTabUrlWrite.value) {
        skipNextTabUrlWrite.value = false;
        return;
      }
      router.replace({ ...route, query: { ...route.query, tab: next } });
    });

    const confirmCancel = () => {
      if (!run.value) return;
      Modal.confirm({
        title: '取消该 Run？',
        width: 460,
        content: () => (
          <div style={{ fontSize: '13px', color: '#555', lineHeight: '1.6' }}>
            <p style={{ margin: '0 0 8px' }}>
              此操作将停止 <code>{runId.value}</code> 当前正在执行的 phase。
            </p>
            <ul style={{ paddingLeft: '18px', margin: 0 }}>
              <li>已写入的样本和评估结果<strong>保留</strong></li>
              <li>已完成的 phase 不会回滚</li>
              <li>Run 状态变为 <code>cancelled</code>，<strong>不可恢复</strong></li>
              <li>如需重新评估，请创建新 Run</li>
            </ul>
          </div>
        ),
        okText: '确认取消',
        okType: 'danger',
        cancelText: '不取消',
        onOk: async () => {
          try {
            await LifesaverResource.cancelRun({ runId: runId.value });
            message.success('已请求取消');
            await polling.pull();
          } catch {
            // ignore
          }
        },
      });
    };

    return () => {
      if (!permissionLoaded.value || !meta.value) {
        return (
          <div style={{ display: 'flex', justifyContent: 'center', paddingTop: '120px' }}>
            <Spin size="large" />
          </div>
        );
      }
      if (!canView.value) {
        return (
          <div style={{ padding: '120px', textAlign: 'center', color: 'var(--color-gray)' }}>
            暂无权限查看评测中心
          </div>
        );
      }

      const r = run.value;
      const canCancel = r ? (ACTIVE_RUN_STATUSES.has(r.status) && r.status !== 'cancelling') : false;

      return (
        <div style={styles.pageContainer}>
          <div style={styles.pageContent}>
            {/* Breadcrumb */}
            <div style={styles.pageBreadcrumb}>
              <Button
                type="text"
                icon={<ArrowLeftOutlined />}
                onClick={() => router.push(experimentRunsPath(experimentId.value))}
                style={{ paddingLeft: 0 }}
              >返回 Runs 列表</Button>
              <span style={{ color: 'var(--color-gray)', fontSize: 'var(--text-sm)' }}>
                {meta.value.name} ·
                <a onClick={() => router.push(experimentDetailPath(experimentId.value))} style={{ marginLeft: '4px' }}>
                  实验主页
                </a>
              </span>
            </div>

            {/* Status Strip — always visible */}
            <div style={{ ...styles.surfaceCard, padding: '18px 22px' }}>
              {loading.value && !r ? (
                <Spin />
              ) : !r ? (
                <span style={{ color: 'var(--color-gray)' }}>未找到 Run</span>
              ) : (
                <>
                  <div
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      gap: '12px',
                      flexWrap: 'wrap',
                      marginBottom: '14px',
                    }}
                  >
                    <code style={{ fontSize: 'var(--text-base)', fontWeight: 600, fontFamily: 'var(--font-mono)' }}>{r.run_id}</code>
                    <StatusChip status={r.status} />
                    <span style={{ color: 'var(--color-gray)', fontSize: 'var(--text-sm)' }}>
                      {r.started_at && formatDateTimeMinute(r.started_at)}
                      {' · '}
                      用时 {formatDuration(r.started_at, r.completed_at)}
                      {' · '}
                      {r.sample_count} 样本
                      {r.judgment_count > 0 && ` · ${r.judgment_count} judgments`}
                    </span>
                    <span style={{ marginLeft: 'auto', display: 'inline-flex', gap: '8px' }}>
                      <Button
                        size="small"
                        icon={<ExperimentOutlined />}
                        onClick={() => { specDrawerOpen.value = true; }}
                      >Spec snapshot</Button>
                      {canCancel && (
                        <Button size="small" danger icon={<StopOutlined />} onClick={confirmCancel}>
                          取消 Run
                        </Button>
                      )}
                    </span>
                  </div>
                  <PhaseTimeline
                    status={r.status}
                    currentPhase={r.current_phase}
                    phaseTimeline={r.phase_timeline}
                    phaseCounts={r.phase_counts}
                    sampleCount={r.sample_count}
                  />
                  {r.error_message && (
                    <div
                      style={{
                        marginTop: '12px',
                        padding: '10px 14px',
                        background: 'rgba(255,59,48,0.08)',
                        borderRadius: 'var(--radius-md)',
                        fontSize: 'var(--text-sm)',
                        color: 'var(--color-error)',
                      }}
                    >
                      <strong>失败原因：</strong> {r.error_message}
                    </div>
                  )}
                </>
              )}
            </div>

            {/* Tabs */}
            <Tabs
              v-model:activeKey={activeTab.value}
              tabBarStyle={{ marginBottom: '12px' }}
            type="line"
          >
            <Tabs.TabPane key="result" tab={
              <span><ExperimentOutlined /> Result</span>
            }>
              {activeTab.value === 'result' && r && (
                <ResultTab
                  runId={runId.value}
                  runStatus={r.status}
                  spec={r.spec_snapshot ?? meta.value.spec}
                  onNavigateSamples={() => {
                    // ResultTab already wrote the URL (with tab/evaluator
                    // /label/...) inside ``router.replace`` before
                    // emitting; latch the activeTab watcher so it
                    // doesn't overwrite that with a stale snapshot.
                    skipNextTabUrlWrite.value = true;
                    activeTab.value = 'samples';
                  }}
                />
              )}
            </Tabs.TabPane>
            <Tabs.TabPane key="report" tab={
              <span><FileTextOutlined /> Report</span>
            }>
              {activeTab.value === 'report' && r && (
                <ReportTab
                  runId={runId.value}
                  runStatus={r.status}
                  spec={r.spec_snapshot ?? meta.value.spec}
                  onNavigateSamples={async (payload?: { sampleId?: string }) => {
                    // Write the URL FIRST, then flip activeTab once the
                    // router has applied the new query. Otherwise the
                    // SamplesTab mounts synchronously off ``activeTab``
                    // and reads ``route.query.sample_id`` before our
                    // replace has resolved — so the drawer didn't open
                    // on the *first* navigation, only the second.
                    skipNextTabUrlWrite.value = true;
                    const nextQuery: Record<string, any> = {
                      ...route.query,
                      tab: 'samples',
                    };
                    if (payload?.sampleId) {
                      nextQuery.sample_id = payload.sampleId;
                    } else {
                      delete nextQuery.sample_id;
                    }
                    await router.replace({ ...route, query: nextQuery });
                    activeTab.value = 'samples';
                  }}
                />
              )}
            </Tabs.TabPane>
            <Tabs.TabPane key="samples" tab={
              <span>
                <UnorderedListOutlined /> Samples
                {r && r.sample_count > 0 && (
                  <span style={{ marginLeft: '6px' }}>
                    <StatusChip kind="neutral">{r.sample_count}</StatusChip>
                  </span>
                )}
              </span>
            }>
              {activeTab.value === 'samples' && r && (
                <SamplesTab
                  runId={runId.value}
                  spec={meta.value.spec}
                />
              )}
            </Tabs.TabPane>
          </Tabs>

          {/* Spec Snapshot Drawer — shows the frozen spec the run was
              started against, NOT the experiment's current (possibly
              edited) spec. Falls back to the live spec only for legacy
              rows that predate spec_snapshot persistence. */}
          <Drawer
            title="Spec snapshot — 此 Run 启动时使用的配置"
            open={specDrawerOpen.value}
            onClose={() => { specDrawerOpen.value = false; }}
            width={760}
            destroyOnClose
          >
            <SpecCardList
              datasource={meta.value.datasource}
              spec={r?.spec_snapshot ?? meta.value.spec}
            />
          </Drawer>
          </div>
        </div>
      );
    };
  },
});

