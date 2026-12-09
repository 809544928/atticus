import {
  ArrowLeftOutlined,
  PlayCircleOutlined,
  ReloadOutlined,
} from '@ant-design/icons-vue';
import {
  Button,
  DatePicker,
  Input,
  Modal,
  Select,
  Spin,
  Table,
  Tooltip,
  message,
} from 'ant-design-vue';
import dayjs, { Dayjs } from 'dayjs';
import { computed, defineComponent, onMounted, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';

import LifesaverResource from '@/resources/lifesaver';
import { userCanViewEvalCenter } from '@/utils/eval-center-permission';

import StatusChip from '../components/StatusChip';
import { formatDateTimeMinute } from '../constants';
import {
  EXPERIMENT_LIST_PATH,
  experimentDetailPath,
  experimentRunDetailPath,
} from '../routes';
import { styles } from '../styles';

const ACTIVE_RUN_STATUSES = new Set([
  'pending',
  'running',
  'waiting_review',
  'cancelling',
]);

/** Status filter chips. ``cancelled`` collapses 'cancelling' into the
 * same filter so users don't see two near-identical states. The
 * backend list_runs accepts a list — we send both keys when the user
 * picks 「已取消」. */
type StatusFilter = 'all' | 'active' | 'completed' | 'failed' | 'cancelled';

const STATUS_OPTIONS: Array<{ value: StatusFilter; label: string }> = [
  { value: 'all', label: '全部状态' },
  { value: 'active', label: '运行中' },
  { value: 'completed', label: '已完成' },
  { value: 'failed', label: '失败' },
  { value: 'cancelled', label: '已取消' },
];

function statusFilterToBackend(f: StatusFilter): string[] | null {
  if (f === 'all') return null;
  if (f === 'active') return ['pending', 'running', 'waiting_review', 'cancelling'];
  if (f === 'completed') return ['completed'];
  if (f === 'failed') return ['failed'];
  if (f === 'cancelled') return ['cancelled'];
  return null;
}

/** Time-range presets — borrowed from the dashboard page so the
 * vocabulary feels consistent for users who use both pages. */
type TimeRangeKey = 'all' | '5m' | '30m' | '1h' | '3h' | '1d' | '7d' | '30d' | 'custom';

const TIME_PRESETS: Array<{ key: TimeRangeKey; label: string }> = [
  { key: 'all', label: '全部时间' },
  { key: '5m', label: '近 5 分钟' },
  { key: '30m', label: '近 30 分钟' },
  { key: '1h', label: '近 1 小时' },
  { key: '3h', label: '近 3 小时' },
  { key: '1d', label: '近 1 天' },
  { key: '7d', label: '近 7 天' },
  { key: '30d', label: '近 30 天' },
  { key: 'custom', label: '自定义' },
];

const PRESET_DURATION_MS: Partial<Record<TimeRangeKey, number>> = {
  '5m': 5 * 60_000,
  '30m': 30 * 60_000,
  '1h': 60 * 60_000,
  '3h': 3 * 60 * 60_000,
  '1d': 24 * 60 * 60_000,
  '7d': 7 * 24 * 60 * 60_000,
  '30d': 30 * 24 * 60 * 60_000,
};

interface RunRow {
  run_id: string;
  experiment_id: string;
  status: string;
  current_phase: string | null;
  started_at: string | null;
  completed_at: string | null;
  sample_count: number;
  judgment_count: number;
  error_message: string | null;
  started_by: string | null;
}

interface ExperimentMeta {
  experiment_id: string;
  name: string;
  is_admin: boolean;
  admins: string[];
}

const PAGE_SIZE = 20;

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
 * Full Runs list at ``/experiment/:id/runs`` — admin-only.
 *
 * All filters are sent to the backend (``list_runs`` supports
 * ``status[]`` / ``run_id_like`` / ``started_after`` / ``started_before``)
 * and the backend returns ``{ items, total, limit, offset }``, so
 * pagination works against the full result set rather than the
 * current page.
 */
export default defineComponent({
  name: 'ExperimentRunsListPage',
  setup() {
    const route = useRoute();
    const router = useRouter();
    const experimentId = computed(() => (route.params.id as string) || '');

    const canView = ref(false);
    const permissionLoaded = ref(false);
    const meta = ref<ExperimentMeta | null>(null);
    const items = ref<RunRow[]>([]);
    const total = ref(0);
    const loading = ref(false);
    const startingRun = ref(false);

    // ── Filter state ──
    const statusFilter = ref<StatusFilter>('all');
    const runIdSearch = ref('');
    const timeRangeKey = ref<TimeRangeKey>('all');
    /** Used only when ``timeRangeKey === 'custom'``. */
    const customTimeRange = ref<[Dayjs, Dayjs] | null>(null);
    const currentPage = ref(1);

    /** Resolve the active filter into a (started_after, started_before)
     * pair the backend can consume. ``null`` means "no bound on this
     * side". Custom ranges yield exact bounds; preset ranges anchor
     * at "now" and stretch back by their duration. */
    const resolveTimeBounds = (): { started_after?: string; started_before?: string } => {
      const k = timeRangeKey.value;
      if (k === 'all') return {};
      if (k === 'custom') {
        const r = customTimeRange.value;
        if (!r || !r[0] || !r[1]) return {};
        return {
          started_after: r[0].toISOString(),
          started_before: r[1].toISOString(),
        };
      }
      const dur = PRESET_DURATION_MS[k];
      if (!dur) return {};
      return {
        started_after: new Date(Date.now() - dur).toISOString(),
      };
    };

    let runIdDebounce: ReturnType<typeof setTimeout> | undefined;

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
          admins: Array.isArray(body.admins) ? body.admins : [],
        };
        if (!meta.value.is_admin) {
          message.warning('全部 Runs 页仅实验管理员可见');
          router.push(experimentDetailPath(id));
          return false;
        }
        return true;
      } catch {
        message.error('加载实验信息失败');
        router.push(EXPERIMENT_LIST_PATH);
        return false;
      }
    };

    const loadRuns = async () => {
      const id = experimentId.value;
      if (!id) return;
      loading.value = true;
      try {
        const params: Record<string, any> = {
          experimentId: id,
          limit: PAGE_SIZE,
          offset: (currentPage.value - 1) * PAGE_SIZE,
        };
        const statuses = statusFilterToBackend(statusFilter.value);
        // Send as comma-joined string — axios's default array serialization
        // produces ``status[]=`` which FastAPI's query parser rejects.
        // The backend splits on comma. See lifesaver list_runs handler.
        if (statuses && statuses.length > 0) params.status = statuses.join(',');
        const keyword = runIdSearch.value.trim();
        if (keyword) params.run_id_like = keyword;
        const bounds = resolveTimeBounds();
        if (bounds.started_after) params.started_after = bounds.started_after;
        if (bounds.started_before) params.started_before = bounds.started_before;

        const res = await LifesaverResource.listRuns({ params });
        const body = res?.data?.body ?? {};
        items.value = (body.items ?? []) as RunRow[];
        total.value = body.total ?? 0;
      } catch {
        // axios interceptor surfaces the error
      } finally {
        loading.value = false;
      }
    };

    onMounted(async () => {
      canView.value = await userCanViewEvalCenter();
      permissionLoaded.value = true;
      if (!canView.value) return;
      const ok = await loadMeta();
      if (ok) await loadRuns();
    });

    // No background polling — refresh is explicit (toolbar 刷新 button,
    // post-action reloads after 启动/取消, page navigation back). Same
    // rationale as detail.tsx: silent polling occasionally fires with
    // stale ids during route transitions and produces /experiments//
    // 404s, and the dashboard isn't the right place to watch live
    // status anyway (the Run detail page polls at 3s).

    // Reset to page 1 + reload whenever a non-pagination filter changes.
    watch([statusFilter, timeRangeKey, customTimeRange], () => {
      currentPage.value = 1;
      void loadRuns();
    }, { deep: true });

    // run_id input is debounced — typing should not flood the API.
    watch(runIdSearch, () => {
      if (runIdDebounce) clearTimeout(runIdDebounce);
      runIdDebounce = setTimeout(() => {
        currentPage.value = 1;
        void loadRuns();
      }, 300);
    });

    const startRun = () => {
      Modal.confirm({
        title: '确认执行',
        content: '将为该实验创建一次新的评测运行，是否继续？',
        okText: '执行',
        cancelText: '取消',
        onOk: async () => {
          startingRun.value = true;
          try {
            await LifesaverResource.createRun({ experimentId: experimentId.value });
            message.success('运行已创建，Pipeline 将自动执行');
            await loadRuns();
          } catch {
            // ignore
          } finally {
            startingRun.value = false;
          }
        },
      });
    };

    const confirmCancel = (runId: string) => {
      Modal.confirm({
        title: '取消该 Run？',
        width: 460,
        content: () => (
          <div style={{ fontSize: '13px', color: '#555', lineHeight: '1.6' }}>
            <p style={{ margin: '0 0 8px' }}>
              此操作将停止 <code>{runId}</code> 当前正在执行的 phase。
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
            await LifesaverResource.cancelRun({ runId });
            message.success('已请求取消');
            await loadRuns();
          } catch {
            // ignore
          }
        },
      });
    };

    const goRunDetail = (runId: string) =>
      router.push(experimentRunDetailPath(experimentId.value, runId));

    const columns = [
      {
        title: 'Run',
        dataIndex: 'run_id',
        key: 'run_id',
        width: 180,
        customRender: ({ text }: { text: string }) => (
          <a
            onClick={() => goRunDetail(text)}
            style={{ fontFamily: 'var(--font-mono)', fontSize: 'var(--text-xs)' }}
          >{text}</a>
        ),
      },
      {
        title: '状态',
        dataIndex: 'status',
        key: 'status',
        width: 110,
        customRender: ({ record }: { record: RunRow }) => (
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
        title: '样本',
        dataIndex: 'sample_count',
        key: 'sample_count',
        width: 80,
        customRender: ({ text }: { text: number }) => text || '—',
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
          formatDuration(record.started_at, record.completed_at),
      },
      {
        title: '错误',
        dataIndex: 'error_message',
        key: 'error',
        ellipsis: true,
        customRender: ({ text }: { text: string | null }) =>
          text ? (
            <Tooltip title={text}>
              <span style={{ color: 'var(--color-error)', fontSize: '12px' }}>{text}</span>
            </Tooltip>
          ) : '—',
      },
      {
        title: '操作',
        key: 'actions',
        width: 180,
        fixed: 'right' as const,
        customRender: ({ record }: { record: RunRow }) => {
          const isActive = ACTIVE_RUN_STATUSES.has(record.status);
          const canCancel = isActive && record.status !== 'cancelling';
          return (
            <span style={{ display: 'inline-flex', gap: '4px' }}>
              <Button type="link" size="small" onClick={() => goRunDetail(record.run_id)}>
                查看
              </Button>
              {canCancel && (
                <Button
                  type="link"
                  size="small"
                  danger
                  onClick={() => confirmCancel(record.run_id)}
                >取消</Button>
              )}
            </span>
          );
        },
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
      if (!meta.value) {
        return (
          <div style={{ display: 'flex', justifyContent: 'center', paddingTop: '120px' }}>
            <Spin size="large" />
          </div>
        );
      }

      return (
        <div style={styles.pageContainer}>
          <div style={styles.pageContent}>
            <div style={styles.pageBreadcrumb}>
              <Button
                type="text"
                icon={<ArrowLeftOutlined />}
                onClick={() => router.push(experimentDetailPath(experimentId.value))}
                style={{ paddingLeft: 0 }}
              >返回实验主页</Button>
            </div>

            <div
              style={{
                display: 'flex',
                justifyContent: 'space-between',
                alignItems: 'flex-start',
                marginBottom: '24px',
                gap: '16px',
              }}
            >
              <div>
                <div style={{ fontSize: 'var(--text-sm)', color: 'var(--color-gray)' }}>
                  实验：{meta.value.name}
                </div>
                <h2 style={{ ...styles.pageHeading, margin: '4px 0 0' }}>全部 Runs</h2>
              </div>
              <Button
                type="primary"
                icon={<PlayCircleOutlined />}
                loading={startingRun.value}
                onClick={startRun}
              >启动新 Run</Button>
            </div>

            <div
              style={{
                background: 'var(--color-white)',
                borderRadius: 'var(--radius-lg)',
                boxShadow: 'var(--shadow-soft)',
                overflow: 'hidden',
              }}
            >
              {/* Filter bar — 3 controls + refresh. Counts removed
                  per UX feedback ("不必要统计全部 / 运行中 / 已完成
                  的个数"). All filters are server-side. */}
              <div
                style={{
                  padding: '14px 20px',
                  borderBottom: '1px solid var(--color-border)',
                  display: 'flex',
                  gap: '10px',
                  alignItems: 'center',
                  flexWrap: 'wrap',
                }}
              >
                <Input
                  v-model:value={runIdSearch.value}
                  placeholder="搜索 run_id"
                  allowClear
                  style={{ width: '220px' }}
                />
                <Select
                  v-model:value={statusFilter.value}
                  options={STATUS_OPTIONS}
                  style={{ width: '140px' }}
                />
                <Select
                  v-model:value={timeRangeKey.value}
                  options={TIME_PRESETS.map(p => ({ value: p.key, label: p.label }))}
                  style={{ width: '140px' }}
                />
                {timeRangeKey.value === 'custom' && (
                  <DatePicker.RangePicker
                    v-model:value={customTimeRange.value}
                    showTime={{ format: 'HH:mm' }}
                    format="YYYY-MM-DD HH:mm"
                    placeholder={['开始时间', '结束时间']}
                    allowClear={false}
                    presets={[
                      { label: '近 1 小时', value: [dayjs().subtract(1, 'hour'), dayjs()] },
                      { label: '今天', value: [dayjs().startOf('day'), dayjs()] },
                      { label: '近 7 天', value: [dayjs().subtract(7, 'day'), dayjs()] },
                      { label: '近 30 天', value: [dayjs().subtract(30, 'day'), dayjs()] },
                    ]}
                  />
                )}
                <Button
                  type="text"
                  icon={<ReloadOutlined />}
                  onClick={() => void loadRuns()}
                  style={{ marginLeft: 'auto' }}
                >刷新</Button>
              </div>

              <Table
                columns={columns}
                dataSource={items.value}
                rowKey="run_id"
                loading={loading.value}
                scroll={{ x: 1280 }}
                pagination={{
                  current: currentPage.value,
                  pageSize: PAGE_SIZE,
                  total: total.value,
                  showSizeChanger: false,
                  showTotal: (n: number) => `共 ${n} 条`,
                  onChange: (page: number) => {
                    currentPage.value = page;
                    void loadRuns();
                  },
                }}
                locale={{
                  emptyText: total.value === 0
                    ? '暂无运行记录'
                    : '无匹配条件的 Run',
                }}
              />
            </div>
          </div>
        </div>
      );
    };
  },
});
