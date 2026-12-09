import {
  ArrowLeftOutlined,
  CopyOutlined,
  EditOutlined,
  EyeOutlined,
  FileTextOutlined,
  PlayCircleOutlined,
  ReloadOutlined,
} from '@ant-design/icons-vue';
import {
  Button,
  Modal,
  Spin,
  Table,
  Tooltip,
  message,
} from 'ant-design-vue';
import { computed, defineComponent, onMounted, ref } from 'vue';
import { useRoute, useRouter } from 'vue-router';

import LifesaverResource from '@/resources/lifesaver';
import { userCanViewEvalCenter } from '@/utils/eval-center-permission';

import { guardEditWithActiveRun } from './components/active-run-guard';
import SpecCardList from './components/SpecCardList';
import StatusChip from './components/StatusChip';
import { formatDateTimeMinute } from './constants';
import { styles } from './styles';
import {
  EXPERIMENT_LIST_PATH,
  experimentCopyPath,
  experimentDetailPath,
  experimentEditPath,
  experimentRunDetailPath,
  experimentRunsPath,
} from './routes';

const ACTIVE_RUN_STATUSES = new Set([
  'pending',
  'running',
  'waiting_review',
  'cancelling',
]);


interface RunRow {
  run_id: string;
  status: string;
  current_phase: string | null;
  started_at: string | null;
  completed_at: string | null;
  sample_count: number;
  judgment_count: number;
  error_message: string | null;
  started_by: string | null;
}

interface ExperimentDetail {
  experiment_id: string;
  name: string;
  description: string;
  datasource: string;
  spec: any;
  created_by: string | null;
  created_at: string;
  admins: string[];
  is_admin: boolean;
}

function formatDuration(startedAt: string | null, completedAt: string | null): string {
  if (!startedAt) return '';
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
 * Experiment dashboard at ``/experiment/:id``. Replaces the previous
 * read-only ``edit`` reuse — the new view is split into a spec summary
 * (top, collapsible cards) and the latest 5 runs with operational
 * status (bottom). Editing the full spec uses ``/experiment/:id/edit``.
 *
 * Permission model (spec §3):
 *   - Viewer (in eval_center_viewers, not experiment admin): full spec
 *     read + run-status snippets visible. No edit / start-run buttons.
 *   - Admin (system_admin or in admins/created_by): full read + write.
 */
export default defineComponent({
  name: 'ExperimentDetailDashboard',
  setup() {
    const route = useRoute();
    const router = useRouter();
    /** Reactive id — track ``route.params.id`` so navigating between
     * detail pages without unmounting (router reuse) doesn't pin us
     * on the old experimentId, which produces ``/experiments//runs``
     * 404s when the value is briefly empty. */
    const id = computed(() => (route.params.id as string) || '');

    const canView = ref(false);
    const permissionLoaded = ref(false);
    const loading = ref(false);
    const detail = ref<ExperimentDetail | null>(null);
    const recentRuns = ref<RunRow[]>([]);
    const startingRun = ref(false);

    const isAdmin = computed(() => !!detail.value?.is_admin);

    /** Whether the experiment has a run that's still progressing.
     * Used to gate the "执行" button — backend would reject anyway,
     * but we surface the constraint up front so admins don't try.
     * Falls back to ``false`` when the recent-runs list hasn't loaded
     * yet (no harm in optimistic enable; backend is the gate of record). */
    const hasActiveRun = computed(() =>
      recentRuns.value.some(r => ACTIVE_RUN_STATUSES.has(r.status)),
    );

    const loadDetail = async () => {
      const expId = id.value;
      if (!expId) {
        message.error('缺少 experiment_id');
        router.push(EXPERIMENT_LIST_PATH);
        return;
      }
      loading.value = true;
      try {
        const res = await LifesaverResource.getExperiment({ experimentId: expId });
        const body = res?.data?.body;
        if (!body) {
          message.error('实验不存在');
          router.push(EXPERIMENT_LIST_PATH);
          return;
        }
        detail.value = body as ExperimentDetail;
      } catch {
        message.error('加载实验详情失败');
      } finally {
        loading.value = false;
      }
    };

    const loadRecentRuns = async () => {
      const expId = id.value;
      if (!expId || !isAdmin.value) {
        // Viewer doesn't see the runs list; the lookup is admin-only on
        // the backend so we save the call.
        return;
      }
      try {
        // ``@yqg/resource`` reads BOTH path placeholders (``:experimentId``)
        // AND query params from the same ``params`` field when it's
        // present — passing path keys at the call's top level gets
        // ignored, producing /experiments//runs. Always inline path
        // keys into ``params``.
        const res = await LifesaverResource.listRuns({
          params: { experimentId: expId, limit: 5, offset: 0 },
        });
        const items = (res?.data?.body?.items ?? []) as RunRow[];
        recentRuns.value = items;
      } catch {
        // Silent — the panel just shows empty state.
      }
    };

    onMounted(async () => {
      canView.value = await userCanViewEvalCenter();
      permissionLoaded.value = true;
      if (!canView.value) return;
      await loadDetail();
      await loadRecentRuns();
    });

    // No background polling on the dashboard — recent-runs refreshes
    // are triggered explicitly by user actions (启动新 Run, 导航返回时
    // 重新 mount). Drilling into Run 详情 is the place for live status
    // updates; here we keep the page calm.

    const goEdit = () => {
      guardEditWithActiveRun(id.value, router, () => {
        router.push(experimentEditPath(id.value));
      });
    };
    const goCopy = () => router.push(experimentCopyPath(id.value));
    const goAllRuns = () => router.push(experimentRunsPath(id.value));
    const goRunDetail = (runId: string) => router.push(experimentRunDetailPath(id.value, runId));

    const startRun = () => {
      Modal.confirm({
        title: '确认执行',
        content: '将为该实验创建一次新的评测运行，是否继续？',
        okText: '执行',
        cancelText: '取消',
        onOk: async () => {
          startingRun.value = true;
          try {
            await LifesaverResource.createRun({ experimentId: id.value });
            message.success('运行已创建，Pipeline 将自动执行');
            await loadRecentRuns();
          } catch {
            // axios interceptor surfaces the error message.
          } finally {
            startingRun.value = false;
          }
        },
      });
    };

    const recentRunsColumns = [
      {
        title: 'Run',
        dataIndex: 'run_id',
        key: 'run_id',
        width: 160,
        customRender: ({ text }: { text: string }) => (
          <a onClick={() => goRunDetail(text)} style={{ fontFamily: 'ui-monospace, monospace', fontSize: '12px' }}>
            {text.length > 16 ? `${text.slice(0, 16)}…` : text}
          </a>
        ),
      },
      {
        title: '状态',
        dataIndex: 'status',
        key: 'status',
        width: 100,
        customRender: ({ record }: { record: RunRow }) => (
          // No ``current_phase`` suffix here — that pushes the chip to
          // wrap onto two lines and looks scrappy. The phase is visible
          // in the Run-detail page once you drill in.
          <StatusChip status={record.status} />
        ),
      },
      {
        title: '触发人',
        dataIndex: 'started_by',
        key: 'started_by',
        width: 160,
        customRender: ({ text }: { text: string | null }) =>
          text || <span style={{ color: 'var(--color-gray)' }}>—</span>,
      },
      {
        title: '启动时间',
        dataIndex: 'started_at',
        key: 'started_at',
        width: 160,
        customRender: ({ text }: { text: string | null }) =>
          text ? formatDateTimeMinute(text) : '—',
      },
      {
        title: '用时',
        key: 'duration',
        width: 100,
        customRender: ({ record }: { record: RunRow }) =>
          formatDuration(record.started_at, record.completed_at) || '—',
      },
      {
        title: '样本',
        dataIndex: 'sample_count',
        key: 'sample_count',
        width: 80,
        customRender: ({ text }: { text: number }) => text || '—',
      },
      {
        title: '错误',
        dataIndex: 'error_message',
        key: 'error',
        ellipsis: true,
        customRender: ({ text }: { text: string | null }) =>
          text ? (
            <Tooltip title={text}>
              <span style={{ color: '#b3261e', fontSize: '12px' }}>{text}</span>
            </Tooltip>
          ) : '—',
      },
      {
        title: '',
        key: 'actions',
        width: 80,
        customRender: ({ record }: { record: RunRow }) => (
          <Button type="link" size="small" onClick={() => goRunDetail(record.run_id)}>
            查看
          </Button>
        ),
      },
    ];

    return () => {
      if (!permissionLoaded.value) {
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

      const exp = detail.value;
      if (loading.value && !exp) {
        return (
          <div style={{ display: 'flex', justifyContent: 'center', paddingTop: '120px' }}>
            <Spin size="large" />
          </div>
        );
      }
      if (!exp) {
        return (
          <div style={{ padding: '120px', textAlign: 'center', color: 'var(--color-gray)' }}>
            实验不存在
          </div>
        );
      }

      return (
        <div style={styles.pageContainer}>
          <div style={styles.pageContent}>
            {/* Top Bar */}
            <div style={styles.pageBreadcrumb}>
              <Button
                type="text"
                icon={<ArrowLeftOutlined />}
                onClick={() => router.push(EXPERIMENT_LIST_PATH)}
                style={{ paddingLeft: 0 }}
              >返回实验列表</Button>
            </div>

            <div
              style={{
                background: 'var(--color-white)',
                borderRadius: 'var(--radius-lg)',
                padding: '24px 28px',
                boxShadow: 'var(--shadow-soft)',
                marginBottom: '16px',
                display: 'flex',
                justifyContent: 'space-between',
                alignItems: 'flex-start',
                gap: '24px',
              }}
            >
              <div style={{ flex: 1, minWidth: 0 }}>
                <h2
                  style={{
                    fontSize: 'var(--text-2xl)',
                    fontWeight: 700,
                    color: 'var(--color-black)',
                    letterSpacing: '-0.3px',
                    margin: 0,
                    lineHeight: 1.3,
                  }}
                >
                  {exp.name}
                </h2>
                {exp.description && (
                  <p
                    style={{
                      margin: '10px 0 0',
                      color: 'var(--color-gray)',
                      fontSize: 'var(--text-sm)',
                      lineHeight: 1.6,
                    }}
                  >
                    {exp.description}
                  </p>
                )}
                <div
                  style={{
                    display: 'flex',
                    flexWrap: 'wrap',
                    gap: '6px 18px',
                    marginTop: '14px',
                    fontSize: 'var(--text-xs)',
                    color: 'var(--color-gray)',
                  }}
                >
                  <span style={{ display: 'inline-flex', alignItems: 'center', gap: '4px' }}>
                    <span style={{ color: '#BBBBC0', textTransform: 'uppercase', letterSpacing: '0.04em', fontSize: '10px' }}>ID</span>
                    <code style={{ fontFamily: 'var(--font-mono)', color: 'var(--color-black)' }}>{exp.experiment_id}</code>
                  </span>
                  {exp.created_by && (
                    <span style={{ display: 'inline-flex', alignItems: 'center', gap: '4px' }}>
                      <span style={{ color: '#BBBBC0', textTransform: 'uppercase', letterSpacing: '0.04em', fontSize: '10px' }}>创建人</span>
                      <span style={{ color: 'var(--color-black)' }}>{exp.created_by}</span>
                    </span>
                  )}
                  <span style={{ display: 'inline-flex', alignItems: 'center', gap: '4px' }}>
                    <span style={{ color: '#BBBBC0', textTransform: 'uppercase', letterSpacing: '0.04em', fontSize: '10px' }}>创建于</span>
                    <span style={{ color: 'var(--color-black)' }}>{formatDateTimeMinute(exp.created_at)}</span>
                  </span>
                </div>
              </div>
              <div style={{ display: 'flex', gap: '8px', flexShrink: 0, alignItems: 'center' }}>
                {isAdmin.value && (
                  <Button icon={<EditOutlined />} onClick={goEdit}>编辑</Button>
                )}
                <Button icon={<CopyOutlined />} onClick={goCopy}>复制新建</Button>
                {isAdmin.value && (
                  <Tooltip title={hasActiveRun.value ? '当前实验仍在执行中，待结束后再启动新 Run' : ''}>
                    <Button
                      type="primary"
                      icon={<PlayCircleOutlined />}
                      loading={startingRun.value}
                      disabled={hasActiveRun.value}
                      onClick={startRun}
                    >执行</Button>
                  </Tooltip>
                )}
              </div>
            </div>

            {/* Spec Summary */}
            <SpecCardList
              datasource={exp.datasource}
              spec={exp.spec}
            />

            {/* Recent Runs */}
            <div style={{ ...styles.surfaceCard, marginTop: '16px' }}>
              <div
                style={{
                  display: 'flex',
                  justifyContent: 'space-between',
                  alignItems: 'center',
                  marginBottom: '12px',
                }}
              >
                <h3 style={styles.surfaceSectionTitle}>
                  最近 Runs
                  {recentRuns.value.length > 0 && (
                    <span style={{ marginLeft: '8px', color: 'var(--color-gray)', fontWeight: 400, fontSize: 'var(--text-sm)' }}>
                      （{recentRuns.value.length}）
                    </span>
                  )}
                </h3>
                <Button type="link" size="small" onClick={goAllRuns} icon={<EyeOutlined />}>
                  查看全部 Runs →
                </Button>
              </div>
              {!isAdmin.value ? (
                <div
                  style={{
                    padding: '40px 16px',
                    textAlign: 'center',
                    color: 'var(--color-gray)',
                    background: '#FAFAFC',
                    borderRadius: 'var(--radius-md)',
                    border: '1px dashed var(--color-border)',
                    fontSize: 'var(--text-sm)',
                  }}
                >
                  <FileTextOutlined style={{ fontSize: '24px', marginBottom: '8px', display: 'block' }} />
                  运行记录、评测结果与分析报告仅实验管理员可见
                  {exp.admins.length > 0 && (
                    <div style={{ fontSize: 'var(--text-xs)', marginTop: '6px' }}>
                      管理员：{exp.admins.join('、')}
                    </div>
                  )}
                </div>
              ) : recentRuns.value.length === 0 ? (
                <div
                  style={{
                    padding: '40px 16px',
                    textAlign: 'center',
                    color: 'var(--color-gray)',
                    background: '#FAFAFC',
                    borderRadius: 'var(--radius-md)',
                    fontSize: 'var(--text-sm)',
                  }}
                >
                  <ReloadOutlined style={{ fontSize: '24px', marginBottom: '8px', display: 'block' }} />
                  暂无运行记录，点击"启动新 Run"开始评测
                </div>
              ) : (
                <Table
                  columns={recentRunsColumns}
                  dataSource={recentRuns.value}
                  rowKey="run_id"
                  pagination={false}
                  size="small"
                />
              )}
            </div>
          </div>
        </div>
      );
    };
  },
});

