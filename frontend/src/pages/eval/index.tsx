import {
  CopyOutlined,
  EditOutlined,
  EyeOutlined,
  MoreOutlined,
  PlayCircleOutlined,
  PlusOutlined,
  SearchOutlined,
  TeamOutlined,
} from '@ant-design/icons-vue';
import {
  Button,
  Dropdown,
  Empty,
  Input,
  Menu,
  Modal,
  Select,
  Spin,
  Table,
  Tag,
  Tooltip,
  message,
} from 'ant-design-vue';
import { computed, defineComponent, onMounted, ref, watch } from 'vue';
import { useRouter } from 'vue-router';

import LifesaverResource from '@/resources/lifesaver';
import { userCanViewEvalCenter } from '@/utils/eval-center-permission';
import {
  buildEmployeeMailSelectOptions,
  buildEmployeeNameMailSelectOptions,
  employeeNameByMail,
  fetchEmployeesCached,
  filterEmployeeSelectOption,
  type EmployeeOption,
} from '@/utils/employee-cache';
import { fetchCurrentUser } from '@/utils/user-cache';

import { usePolling } from '@/hooks/use-polling';

import { guardEditWithActiveRun } from './components/active-run-guard';
import StatusChip from './components/StatusChip';
import {
  DatasourceDisplayInfo,
  formatDateTimeMinute,
  loadDatasourceDisplayMap,
  loadPersistedValue,
  matchDatasourceDisplay,
  savePersistedValue,
  SAMPLER_STRATEGY_LABELS,
} from './constants';
import {
  EXPERIMENT_CREATE_PATH,
  experimentCopyPath,
  experimentDetailPath,
  experimentEditPath,
  experimentRunDetailPath,
} from './routes';
import { styles } from './styles';

interface ExperimentItem {
  experiment_id: string;
  name: string;
  description: string;
  datasource: string;
  sampler_strategy: string | null;
  created_by: string | null;
  created_at: string;
  admins?: string[];
}

interface LastRunRow {
  run_id: string;
  status: string;
  current_phase: string | null;
  started_at: string | null;
  completed_at: string | null;
  error_message: string | null;
}

interface LastRunMetrics {
  agreements: Array<{
    method?: string;
    primary_evaluator_id?: string;
    calibrator_evaluator_id?: string;
    value?: number | null;
    threshold_operator?: string | null;
    threshold_value?: number | null;
    passed?: boolean | null;
  }>;
}

interface LastRunSummary {
  experiment_id: string;
  is_admin: boolean;
  last_run: LastRunRow | null;
  metrics: LastRunMetrics | null;
}

const PAGE_SIZE = 20;

const ACTIVE_RUN_STATUSES = new Set([
  'pending',
  'running',
  'waiting_review',
  'cancelling',
]);
type SortKey = 'created' | 'last_run';

const SORT_KEY_STORAGE = 'eval:experiment-list:sort';
const CREATED_BY_STORAGE = 'eval:experiment-list:created-by';
const KEYWORD_STORAGE = 'eval:experiment-list:keyword';
/** Persisted when the user explicitly clears the creator filter, so a
 * return visit stays empty instead of re-defaulting to self. */
const CREATED_BY_EMPTY = '__ALL__';

export default defineComponent({
  name: 'ExperimentListPage',
  setup() {
    const router = useRouter();
    const canView = ref(false);
    const permissionLoaded = ref(false);
    const loading = ref(false);
    const datasourceMap = ref<DatasourceDisplayInfo[]>([]);
    const items = ref<ExperimentItem[]>([]);
    const total = ref(0);
    const currentPage = ref(1);
    const searchKeyword = ref(loadPersistedValue(KEYWORD_STORAGE) ?? '');
    const filterCreatedBy = ref<string | undefined>(undefined);
    let searchTimer: ReturnType<typeof setTimeout> | undefined;

    // last-runs lookup keyed by experiment_id; populated lazily after the
    // main list loads so the table doesn't block on the batch endpoint.
    const lastRunByExp = ref<Record<string, LastRunSummary>>({});
    const sortKey = ref<SortKey>(
      loadPersistedValue(SORT_KEY_STORAGE) === 'last_run' ? 'last_run' : 'created',
    );
    watch(sortKey, (v) => savePersistedValue(SORT_KEY_STORAGE, v));

    const fetchLastRuns = async (experimentIds: string[]) => {
      if (!experimentIds.length) return;
      try {
        const res = await LifesaverResource.batchLastRuns({ experiment_ids: experimentIds });
        const list = (res?.data?.body?.items ?? []) as LastRunSummary[];
        const next = { ...lastRunByExp.value };
        for (const it of list) {
          next[it.experiment_id] = it;
        }
        lastRunByExp.value = next;
      } catch {
        // Silent — the column degrades to "—". Spec §6.1 does not promise
        // last-runs availability blocks the list.
      }
    };

    const fetchList = async (page = currentPage.value) => {
      loading.value = true;
      try {
        const params: Record<string, any> = { page, page_size: PAGE_SIZE };
        if (searchKeyword.value.trim()) params.keyword = searchKeyword.value.trim();
        if (filterCreatedBy.value) params.created_by = filterCreatedBy.value;
        const res = await LifesaverResource.listExperiments({ params });
        const body = res?.data?.body ?? {};
        const list: ExperimentItem[] = body.items ?? [];
        items.value = list.sort(
          (a, b) => new Date(b.created_at).getTime() - new Date(a.created_at).getTime(),
        );
        total.value = body.total ?? 0;
        currentPage.value = page;
        // Decorate the page with last-run snapshots in the background.
        void fetchLastRuns(list.map(x => x.experiment_id));
      } catch {
        message.error('加载实验列表失败');
      } finally {
        loading.value = false;
      }
    };

    // Poll last-runs every 5s while at least one visible row has an
    // active run (spec §6.1). Tab-hidden auto-pauses; visible rows
    // entering terminal state stops the loop.
    usePolling<unknown>({
      fetcher: async () => {
        await fetchLastRuns(items.value.map(x => x.experiment_id));
      },
      shouldPoll: () => {
        return items.value.some((it) => {
          const lr = lastRunByExp.value[it.experiment_id]?.last_run;
          return !!lr && ACTIVE_RUN_STATUSES.has(lr.status);
        });
      },
      interval: 5000,
    });

    // Suppresses the ``filterCreatedBy`` watcher during initial resolution
    // so it doesn't fire an extra fetch before the single initial one.
    let initializingCreatedBy = true;

    onMounted(async () => {
      canView.value = await userCanViewEvalCenter();
      permissionLoaded.value = true;
      if (!canView.value) return;
      loadDatasourceDisplayMap().then(map => { datasourceMap.value = map; });
      fetchEmployeesCached().then(opts => { employees.value = opts; }).catch(() => {});
      // persisted email → restore; "__ALL__" → keep empty; none → default self.
      const persisted = loadPersistedValue(CREATED_BY_STORAGE);
      if (persisted === CREATED_BY_EMPTY) {
        filterCreatedBy.value = undefined;
      } else if (persisted) {
        filterCreatedBy.value = persisted;
      } else {
        try {
          const user = await fetchCurrentUser();
          if (user?.mail) {
            filterCreatedBy.value = user.mail;
            savePersistedValue(CREATED_BY_STORAGE, user.mail);
          }
        } catch { /* ignore — fall back to unfiltered list */ }
      }
      initializingCreatedBy = false;
      fetchList(1);
    });

    watch(searchKeyword, (v) => {
      savePersistedValue(KEYWORD_STORAGE, v);
      if (!canView.value) return;
      if (searchTimer) clearTimeout(searchTimer);
      searchTimer = setTimeout(() => {
        currentPage.value = 1;
        fetchList(1);
      }, 300);
    });

    watch(filterCreatedBy, (v) => {
      savePersistedValue(CREATED_BY_STORAGE, v || CREATED_BY_EMPTY);
      if (initializingCreatedBy || !canView.value) return;
      currentPage.value = 1;
      fetchList(1);
    });

    const goCreate = () => router.push(EXPERIMENT_CREATE_PATH);
    const goDetail = (id: string) => router.push(experimentDetailPath(id));
    const copyExperiment = (id: string) => {
      router.push(experimentCopyPath(id));
    };
    const runningIds = ref<Set<string>>(new Set());
    const startRun = (experimentId: string) => {
      Modal.confirm({
        title: '确认执行',
        content: '将为该实验创建一次新的评测运行，是否继续？',
        okText: '执行',
        cancelText: '取消',
        onOk: async () => {
          runningIds.value.add(experimentId);
          try {
            await LifesaverResource.createRun({ experimentId });
            message.success('运行已创建，Pipeline 将自动执行');
            // Pull the freshly-created pending run into the table; the
            // ``usePolling`` hook will then keep it up to date.
            void fetchLastRuns([experimentId]);
          } catch {
          } finally {
            runningIds.value.delete(experimentId);
          }
        },
      });
    };

    const canManageAdmins = (record: ExperimentItem) => {
      const summary = lastRunByExp.value[record.experiment_id];
      return !!summary?.is_admin;
    };

    /* ── Admins modal ── */
    const employees = ref<EmployeeOption[]>([]);
    const employeesLoading = ref(false);
    const ensureEmployeesLoaded = async () => {
      if (employees.value.length > 0) return;
      employeesLoading.value = true;
      try { employees.value = await fetchEmployeesCached(); } catch { /* ignore */ }
      finally { employeesLoading.value = false; }
    };
    const employeeSelectOpts = computed(() => buildEmployeeMailSelectOptions(employees.value));

    const creatorFilterOpts = computed(() => buildEmployeeNameMailSelectOptions(employees.value));

    const adminsModalVisible = ref(false);
    const adminsModalTarget = ref<ExperimentItem | null>(null);
    const adminsModalList = ref<string[]>([]);
    const adminsModalSaving = ref(false);

    const openAdminsModal = (e: Event, record: ExperimentItem) => {
      e.stopPropagation();
      adminsModalTarget.value = record;
      adminsModalList.value = [...(record.admins ?? [])];
      adminsModalVisible.value = true;
      ensureEmployeesLoaded();
    };

    const saveAdmins = async () => {
      const record = adminsModalTarget.value;
      if (!record) return;
      adminsModalSaving.value = true;
      try {
        await LifesaverResource.updateExperimentAdmins({
          experimentId: record.experiment_id,
          admins: adminsModalList.value,
        });
        message.success('管理员已更新');
        adminsModalVisible.value = false;
        record.admins = [...adminsModalList.value];
      } catch {
        message.error('更新管理员失败');
      } finally {
        adminsModalSaving.value = false;
      }
    };

    /** Apply the user-chosen sort. Filtering chips were removed per the
     * follow-up feedback — the table just shows what the API returns. */
    const displayItems = computed(() => {
      let rows = items.value;
      if (sortKey.value === 'last_run') {
        rows = [...rows].sort((a, b) => {
          const ta = lastRunByExp.value[a.experiment_id]?.last_run?.started_at;
          const tb = lastRunByExp.value[b.experiment_id]?.last_run?.started_at;
          // Rows with no run sort to the bottom.
          if (!ta && !tb) return 0;
          if (!ta) return 1;
          if (!tb) return -1;
          return new Date(tb).getTime() - new Date(ta).getTime();
        });
      }
      return rows;
    });

    const renderLastRunCell = (record: ExperimentItem) => {
      const summary = lastRunByExp.value[record.experiment_id];
      if (!summary || !summary.last_run) {
        return <span style={{ color: 'var(--color-gray)', fontSize: 'var(--text-sm)' }}>— 未运行</span>;
      }
      const lr = summary.last_run;
      const phase = lr.current_phase ? ` · ${lr.current_phase}` : '';
      const adminAgreement = summary.is_admin && summary.metrics?.agreements?.[0];
      const failedHint = lr.error_message ? lr.error_message : '';
      return (
        <span
          class="eval-list-lastrun"
          onClick={(e: Event) => {
            e.stopPropagation();
            // Admin can drill in; viewers see the chip but no link.
            if (summary.is_admin && lr.run_id) {
              router.push(experimentRunDetailPath(record.experiment_id, lr.run_id));
            }
          }}
          style={{
            cursor: summary.is_admin && lr.run_id ? 'pointer' : 'default',
            display: 'inline-flex',
            flexDirection: 'column',
            gap: '4px',
            lineHeight: '1.4',
          }}
        >
          <span style={{ display: 'inline-flex', gap: '6px', alignItems: 'center' }}>
            <StatusChip status={lr.status} suffix={phase} />
            {adminAgreement && adminAgreement.value != null && (
              <StatusChip kind={adminAgreement.passed ? 'success' : 'error'}>
                κ={Number(adminAgreement.value).toFixed(2)} {adminAgreement.passed ? '✓' : '✗'}
              </StatusChip>
            )}
          </span>
          <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-gray)' }}>
            {lr.started_at && formatDateTimeMinute(lr.started_at)}
            {failedHint && (
              <Tooltip title={failedHint}>
                <span style={{ marginLeft: '4px', color: 'var(--color-error)' }}> ⓘ</span>
              </Tooltip>
            )}
          </span>
        </span>
      );
    };

    const columns = computed(() => [
      {
        title: '实验名称',
        dataIndex: 'name',
        key: 'name',
        width: 240,
        fixed: 'left' as const,
        ellipsis: true,
        customRender: ({ record }: { record: ExperimentItem }) => (
          <a onClick={() => goDetail(record.experiment_id)} style={{ fontWeight: 500 }}>
            {record.name}
          </a>
        ),
      },
      {
        title: '实验 ID',
        dataIndex: 'experiment_id',
        key: 'experiment_id',
        width: 148,
        ellipsis: true,
        customRender: ({ text }: { text: string }) => (
          <span style={{ fontFamily: 'var(--font-mono)', fontSize: 'var(--text-xs)', color: 'var(--color-gray)' }}>{text}</span>
        ),
      },
      {
        title: '数据源',
        dataIndex: 'datasource',
        key: 'datasource',
        width: 110,
        customRender: ({ text }: { text: string }) => {
          if (!text) return '—';
          const m = matchDatasourceDisplay(text, datasourceMap.value);
          return <Tag color={m?.color || 'default'} style={{ margin: 0 }}>{m?.label || text}</Tag>;
        },
      },
      {
        title: '采样策略',
        key: 'sampler_strategy',
        width: 100,
        customRender: ({ record }: { record: ExperimentItem }) => {
          const s = record.sampler_strategy;
          if (!s) return '—';
          const label = SAMPLER_STRATEGY_LABELS[s] || s;
          return <Tag style={{ margin: 0 }}>{label}</Tag>;
        },
      },
      {
        title: '最近 Run',
        key: 'last_run',
        width: 220,
        customRender: ({ record }: { record: ExperimentItem }) => renderLastRunCell(record),
      },
      {
        title: '创建人',
        dataIndex: 'created_by',
        key: 'created_by',
        width: 180,
        customRender: ({ text }: { text: string | null }) => {
          if (!text) return '—';
          const name = employeeNameByMail(employees.value, text);
          const showName = name !== text;
          return (
            <div class="leading-tight py-0.5">
              {showName && <div class="text-sm font-medium text-gray-800">{name}</div>}
              <div class={showName ? 'text-xs text-gray-400' : 'text-sm text-gray-700'}>{text}</div>
            </div>
          );
        },
      },
      {
        title: '创建时间',
        dataIndex: 'created_at',
        key: 'created_at',
        width: 158,
        customRender: ({ text }: { text: string }) => formatDateTimeMinute(text),
      },
      {
        title: '操作',
        key: 'actions',
        width: 180,
        fixed: 'right' as const,
        customRender: ({ record }: { record: ExperimentItem }) => {
          const summary = lastRunByExp.value[record.experiment_id];
          const isAdmin = !!summary?.is_admin;
          const handleMenuClick = ({ key }: { key: string }) => {
            if (key === 'detail') goDetail(record.experiment_id);
            else if (key === 'copy') copyExperiment(record.experiment_id);
            else if (key === 'edit' && isAdmin) {
              guardEditWithActiveRun(record.experiment_id, router, () => {
                router.push(experimentEditPath(record.experiment_id));
              });
            }
          };
          // Copy is open to anyone; edit/start-run/manage-admins remain
          // admin-only. Edit lives in the more menu so the operations
          // bar stays compact for the common cases.
          const menuItems = [
            { key: 'detail', icon: () => <EyeOutlined />, label: '详情' },
            ...(isAdmin
              ? [{ key: 'edit', icon: () => <EditOutlined />, label: '编辑' }]
              : []),
            { key: 'copy', icon: () => <CopyOutlined />, label: '复制' },
          ];
          return (
            <span
              class="eval-list-actions"
              style={{ display: 'inline-flex', alignItems: 'center', gap: '2px', whiteSpace: 'nowrap' }}
              onClick={(e: Event) => e.stopPropagation()}
            >
              {isAdmin && (
                <Button
                  type="link"
                  size="small"
                  style={{ padding: '0 4px', height: 'auto' }}
                  loading={runningIds.value.has(record.experiment_id)}
                  onClick={() => startRun(record.experiment_id)}
                >
                  <span style={{ display: 'inline-flex', alignItems: 'center', gap: '4px' }}>
                    <PlayCircleOutlined />
                    执行
                  </span>
                </Button>
              )}
              {isAdmin && canManageAdmins(record) && (
                <Tooltip title="管理员">
                  <Button
                    type="link"
                    size="small"
                    style={{ padding: '0 4px', height: 'auto' }}
                    onClick={(e: Event) => openAdminsModal(e, record)}
                  >
                    <TeamOutlined />
                  </Button>
                </Tooltip>
              )}
              <Dropdown
                trigger={['click']}
                v-slots={{
                  overlay: () => <Menu items={menuItems} onClick={handleMenuClick} />,
                }}
              >
                <Button type="link" size="small" style={{ padding: '0 4px', height: 'auto' }}>
                  <MoreOutlined style={{ fontSize: '16px' }} />
                </Button>
              </Dropdown>
            </span>
          );
        },
      },
    ]);

    return () => {
      if (!permissionLoaded.value) {
        return (
          <div style={{ ...styles.container, display: 'flex', alignItems: 'center', justifyContent: 'center', minHeight: '320px' }}>
            <Spin size="large" />
          </div>
        );
      }
      if (!canView.value) {
        return (
          <div style={styles.container}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', paddingTop: '120px' }}>
              <Empty description="暂无权限查看评测中心，请联系管理员配置 eval_center_viewers" />
            </div>
          </div>
        );
      }

      return (
        <div style={styles.container}>
          <div style={styles.header}>
            <div style={styles.headerTitle}>实验列表</div>
            <div style={styles.headerActions}>
              <Button type="primary" icon={<PlusOutlined />} onClick={goCreate}>
                新建实验
              </Button>
            </div>
          </div>

          <div class="eval-list-table" style={styles.tableCard}>
            <div style={styles.filterBar}>
              <Input
                v-model:value={searchKeyword.value}
                placeholder="搜索名称或实验 ID..."
                prefix={<SearchOutlined />}
                allowClear
                style={{ width: '280px' }}
              />
              <Select
                v-model:value={filterCreatedBy.value}
                showSearch
                allowClear
                placeholder="按创建人筛选"
                optionFilterProp="label"
                filterOption={filterEmployeeSelectOption}
                options={creatorFilterOpts.value}
                style={{ width: '240px' }}
              />
              <div style={{ display: 'flex', gap: '6px', alignItems: 'center', marginLeft: 'auto' }}>
                <span style={{ fontSize: 'var(--text-sm)', color: 'var(--color-gray)' }}>排序：</span>
                <Select
                  v-model:value={sortKey.value}
                  size="small"
                  style={{ width: '140px' }}
                  options={[
                    { value: 'created', label: '创建时间' },
                    { value: 'last_run', label: '最近 Run 时间' },
                  ]}
                />
              </div>
            </div>
            <Table
              columns={columns.value}
              dataSource={displayItems.value}
              rowKey="experiment_id"
              loading={loading.value}
              scroll={{ x: 1200 }}
              pagination={{
                current: currentPage.value,
                pageSize: PAGE_SIZE,
                total: total.value,
                showSizeChanger: false,
                showTotal: (n: number) => `共 ${n} 条`,
                onChange: (page: number) => fetchList(page),
              }}
              locale={{ emptyText: '暂无实验，点击右上角创建' }}
            />
            <style>{`
              .eval-list-table .eval-list-actions,
              .eval-list-table .eval-list-actions .ant-btn {
                white-space: nowrap;
              }
              .eval-list-table .ant-table-cell:has(.eval-list-actions) {
                white-space: nowrap;
              }
            `}</style>
          </div>

          {/* ── Admins Modal ── */}
          <Modal
            open={adminsModalVisible.value}
            title="管理实验管理员"
            onCancel={() => { adminsModalVisible.value = false; }}
            confirmLoading={adminsModalSaving.value}
            onOk={saveAdmins}
            okText="保存"
            cancelText="取消"
            width={480}
          >
            <div style={{ marginBottom: '12px', fontSize: '13px', color: 'rgba(0,0,0,0.45)' }}>
              管理员可管理该实验的人审任务（分配、催审、跳过）
            </div>
            <Select
              v-model:value={adminsModalList.value}
              mode="multiple"
              placeholder="搜索并选择成员"
              allowClear
              showSearch
              optionFilterProp="label"
              filterOption={filterEmployeeSelectOption}
              loading={employeesLoading.value}
              options={employeeSelectOpts.value}
              maxTagCount={5}
              maxTagPlaceholder={(omitted: any) => `+${omitted.length}`}
              style={{ width: '100%' }}
              v-slots={{
                tagRender: ({ label, value, closable, onClose }: { label: string; value: string; closable: boolean; onClose: () => void }) => {
                  const name = employeeNameByMail(employees.value, value);
                  return (
                    <Tag closable={closable} onClose={onClose} style={{ marginRight: '4px' }}>
                      <Tooltip title={label}>{name}</Tooltip>
                    </Tag>
                  );
                },
              }}
            />
          </Modal>
        </div>
      );
    };
  },
});
