import {
  DeleteOutlined,
  DownOutlined,
  EditOutlined,
  ExclamationCircleOutlined,
  HistoryOutlined,
  LinkOutlined,
  PlayCircleOutlined,
  PlusOutlined,
  SearchOutlined,
} from '@ant-design/icons-vue';
import {
  Button,
  Descriptions,
  Divider,
  Input,
  message,
  Modal,
  Pagination,
  Popover,
  Select,
  Switch,
  Table,
  Tag,
  Tooltip,
} from 'ant-design-vue';
import type { CSSProperties } from 'vue';
import { defineComponent, onMounted, ref } from 'vue';
import { useRoute, useRouter } from 'vue-router';

import AgentConfigResource from '@/resources/agent-config';
import AlertAnalysisResource from '@/resources/alert-analysis';
import ChatResource from '@/resources/chat';
import InspectionResource from '@/resources/inspection';
import {
  employeeLabelByMail,
  fetchEmployeesCached,
} from '@/utils/employee-cache';
import { fetchCurrentUser } from '@/utils/user-cache';

import EditTaskModal from './EditTaskModal';
import {
  agentColor,
  cronToHuman,
  fmtTime,
  getNextCronTime,
  groupName as sharedGroupName,
  modelDisplayLabel as sharedModelDisplayLabel,
} from './shared';
import type { InspectionTask } from './shared';


/* ──────────────────── Styles ──────────────────── */

const v = (name: string) => `var(${name})`;

const S: Record<string, CSSProperties> = {
  page: {
    display: 'flex',
    flexDirection: 'column',
    height: 'calc(100vh - 64px)',
    backgroundColor: v('--color-sidebar'),
    overflow: 'hidden',
  },
  toolbar: {
    display: 'flex',
    alignItems: 'center',
    gap: '10px',
    padding: '12px 24px',
    borderBottom: `1px solid ${v('--color-border')}`,
    backgroundColor: v('--color-white'),
    flexShrink: '0',
    flexWrap: 'wrap',
  },
  label: {
    fontSize: v('--text-sm'),
    color: v('--color-gray'),
    fontWeight: '500',
    whiteSpace: 'nowrap',
  },
  body: {
    flex: '1',
    overflow: 'auto',
    padding: '16px 24px 32px',
  },
  tableWrap: {
    background: '#fff',
    borderRadius: '8px',
    boxShadow: '0 1px 3px rgba(0,0,0,0.04), 0 1px 2px rgba(0,0,0,0.06)',
    overflow: 'hidden',
  },
  footer: {
    padding: '10px 24px',
    borderTop: `1px solid ${v('--color-border')}`,
    display: 'flex',
    justifyContent: 'center',
    flexShrink: '0',
    backgroundColor: v('--color-white'),
  },
  moreItem: {
    display: 'flex',
    alignItems: 'center',
    gap: '8px',
    padding: '6px 16px',
    cursor: 'pointer',
    borderRadius: '4px',
    transition: 'background .15s',
    fontSize: '13px',
    lineHeight: '22px',
  },
  moreItemDisabled: {
    display: 'flex',
    alignItems: 'center',
    gap: '8px',
    padding: '6px 16px',
    cursor: 'not-allowed',
    borderRadius: '4px',
    fontSize: '13px',
    lineHeight: '22px',
    opacity: 0.4,
  },
  section: {
    marginTop: '20px',
  },
  sectionTitle: {
    fontSize: '13px',
    fontWeight: 600,
    color: 'rgba(0,0,0,0.85)',
    marginBottom: '8px',
  },
  codeBlock: {
    whiteSpace: 'pre-wrap',
    wordBreak: 'break-word',
    padding: '12px 16px',
    background: '#fafafa',
    border: '1px solid #f0f0f0',
    borderRadius: '6px',
    maxHeight: '360px',
    overflow: 'auto',
    fontSize: '13px',
    lineHeight: '1.7',
  },
  /** 详情抽屉：可操作成员全宽展示，多时滚动 */
  operatorBlock: {
    display: 'flex',
    flexWrap: 'wrap',
    alignContent: 'flex-start',
    gap: '8px',
    padding: '12px 16px',
    background: '#fafafa',
    border: '1px solid #f0f0f0',
    borderRadius: '6px',
    maxHeight: '220px',
    overflow: 'auto',
  },
  /* 下次执行：调度信息，稍突出 */
  nextRunText: {
    fontSize: '12px',
    fontWeight: '500',
    color: 'rgba(108, 92, 231, 0.88)',
    fontVariantNumeric: 'tabular-nums' as const,
  },
  nextRunMuted: {
    fontSize: '12px',
    color: 'rgba(0,0,0,0.25)',
  },
  /* 更新时间：次要元数据 */
  updatedAtText: {
    fontSize: '11px',
    color: 'rgba(0,0,0,0.35)',
    fontVariantNumeric: 'tabular-nums' as const,
  },
  /** Agent 列：限制在单元格内，避免长名称与相邻「模型」列重叠 */
  agentTag: {
    maxWidth: '100%',
    overflow: 'hidden',
    textOverflow: 'ellipsis',
    whiteSpace: 'nowrap',
    display: 'inline-block',
    verticalAlign: 'middle',
  },
};

// Cron helpers、InspectionTask 类型、AGENT_COLORS/agentColor/fmtTime/isOnTheHourCron
// 已迁移到 ./shared.ts，此处从该文件 import。

/* ──────────────────── Helpers ──────────────────── */

const PAGE_SIZE = 10;

/* ──────────────────── Component ──────────────────── */

export default defineComponent({
  name: 'InspectionPage',
  setup() {
    const router = useRouter();

    // ── list state ──
    const tasks = ref<InspectionTask[]>([]);
    const total = ref(0);
    const page = ref(1);
    const loading = ref(false);

    // ── filters ──
    const nameKeyword = ref('');
    const agentNameFilter = ref<string | undefined>(undefined);
    const notifyGroupFilter = ref<string | undefined>(undefined);
    const enabledFilter = ref<boolean | undefined>(undefined);

    // ── form modal ──
    const formVisible = ref(false);
    const formMode = ref<'create' | 'edit'>('create');
    const editingTask = ref<InspectionTask | null>(null);

    // ── current user ──
    const currentUserMail = ref('');
    const canEditSystemAgent = ref(false);
    const canOperate = (task: InspectionTask) => {
      if (canEditSystemAgent.value) return true;
      if (!currentUserMail.value) return false;
      return (task.operators ?? []).includes(currentUserMail.value);
    };

    // ── misc ──
    const triggeringId = ref<string | null>(null);
    const moreOpenId = ref<string | null>(null);
    const agentOptions = ref<Array<{ label: string; value: string }>>([]);
    const groupOptions = ref<Array<{ id: string; name: string }>>([]);
    const groupsLoading = ref(false);
    const employeeOptions = ref<Array<{ id: string; name: string }>>([]);
    const employeesLoading = ref(false);
    const modelOptions = ref<Array<{ label: string; value: string }>>([]);
    const modelOptionsLoading = ref(false);
    // ── data fetching ──
    const fetchTasks = async (p = page.value) => {
      loading.value = true;
      try {
        const params: Record<string, any> = { page: p, pageSize: PAGE_SIZE, enabled: enabledFilter.value };
        if (nameKeyword.value.trim()) params.name = nameKeyword.value.trim();
        if (agentNameFilter.value != null && String(agentNameFilter.value).trim())
          params.agentName = String(agentNameFilter.value).trim();
        if (notifyGroupFilter.value != null && String(notifyGroupFilter.value).trim())
          params.notifyGroup = String(notifyGroupFilter.value).trim();
        const res = await InspectionResource.listTasks({ params });
        const body = res?.data?.body ?? res?.data ?? {};
        tasks.value = (body.data ?? []).map((t: any) => ({
          id: t.id, name: t.name, instruction: t.instruction,
          agentName: t.agentName ?? '', model: t.model ?? '',
          notifyGroup: t.notifyGroup ?? '',
          notifyPersons: t.notifyPersons ?? [],
          notifyWebhooks: t.notifyWebhooks ?? [],
          cron: t.cron ?? '', enabled: t.enabled ?? true,
          feishuOutputWikiLink: t.feishuOutputWikiLink ?? '',
          operators: Array.isArray(t.operators) ? t.operators : [],
          yjobJobId: t.yjobJobId, yjobJobUrl: t.yjobJobUrl,
          createdAt: t.createdAt, updatedAt: t.updatedAt,
          createdBy: t.createdBy, updatedBy: t.updatedBy,
          autoAdoptionEnabled: t.autoAdoptionEnabled ?? true,
          autoAdoptionMeta: t.autoAdoptionMeta ?? undefined,
          burstConfig: t.burstConfig ?? undefined,
          burstState: t.burstState ?? undefined,
        }));
        total.value = body.total ?? 0;
        page.value = p;
      } catch { message.error('加载任务列表失败'); } finally { loading.value = false; }
    };

    const fetchAgentOptions = async () => {
      try {
        const res = await ChatResource.listAgents();
        const body = res?.data?.body ?? {};
        const raw = Array.isArray(body.data) ? body.data : [];
        agentOptions.value = raw.map((i: any) => ({ label: String(i.label || i.agentName || ''), value: String(i.agentName || '') }));
        if (agentOptions.value.length > 0 && !agentOptions.value.some((o) => o.value === 'default'))
          agentOptions.value.unshift({ label: 'default', value: 'default' });
      } catch { /* ignore */ }
    };

    const fetchGroups = async () => {
      groupsLoading.value = true;
      try {
        const res = await AlertAnalysisResource.listGroups({ hideLoading: true });
        const body = res?.data?.body ?? res?.data ?? {};
        groupOptions.value = Array.isArray(body.data) ? body.data : [];
      } catch { groupOptions.value = []; } finally { groupsLoading.value = false; }
    };

    const fetchEmployees = async () => {
      employeesLoading.value = true;
      try {
        employeeOptions.value = await fetchEmployeesCached();
      } catch { employeeOptions.value = []; } finally { employeesLoading.value = false; }
    };

    const fetchModelOptions = async () => {
      modelOptionsLoading.value = true;
      try {
        const res = await InspectionResource.listModelOptions({ hideLoading: true });
        const body = res?.data?.body ?? res?.data ?? {};
        const raw = Array.isArray(body.data) ? body.data : [];
        modelOptions.value = raw.map((i: any) => {
          const m = String(i.model || '');
          return { label: m, value: m };
        }).filter((o: { value: string }) => o.value);
      } catch { modelOptions.value = []; } finally { modelOptionsLoading.value = false; }
    };

    const modelDisplayLabel = (key?: string) => sharedModelDisplayLabel(modelOptions.value, key);

    // ── helpers ──
    const groupName = (id?: string) => sharedGroupName(groupOptions.value, groupsLoading.value, id);

    const groupSelectOptions = () => groupOptions.value.map((g) => ({ label: g.name, value: g.id }));

    const filterOption = (input: string, opt: unknown) => {
      const o = opt as { label?: string; value?: string } | undefined;
      const kw = input.trim().toLowerCase();
      if (!kw) return true;
      return (o?.label ?? '').toLowerCase().includes(kw) || (o?.value ?? '').toLowerCase().includes(kw);
    };

    // ── actions ──
    const openCreate = () => {
      formMode.value = 'create';
      editingTask.value = null;
      formVisible.value = true;
    };

    const openEdit = (task: InspectionTask) => {
      formMode.value = 'edit';
      editingTask.value = task;
      formVisible.value = true;
    };

    const handleDelete = (task: InspectionTask) => {
      Modal.confirm({
        title: '确认删除',
        icon: () => <ExclamationCircleOutlined />,
        content: `确定要删除「${task.name}」吗？此操作不可恢复。`,
        okText: '删除',
        okType: 'danger',
        cancelText: '取消',
        onOk: async () => {
          try {
            await InspectionResource.deleteTask({ taskId: task.id });
            message.success('已删除');
            fetchTasks();
          } catch (e: any) { message.error(e?.response?.data?.status?.detail ?? e?.data?.status?.detail ?? '删除失败'); }
        },
      });
    };

    const toggleEnabled = async (task: InspectionTask) => {
      try {
        if (task.enabled) {
          await InspectionResource.pauseTask({ taskId: task.id });
          message.success('已关闭');
        } else {
          await InspectionResource.resumeTask({ taskId: task.id });
          message.success('已开启');
        }
        fetchTasks();
      } catch (e: any) { message.error(e?.response?.data?.status?.detail ?? e?.data?.status?.detail ?? '操作失败'); }
    };

    const handleTrigger = async (task: InspectionTask) => {
      if (triggeringId.value) return;
      triggeringId.value = task.id;
      try {
        await InspectionResource.triggerTask({ taskId: task.id });
        message.success('已触发，请稍后在历史记录中查看');
      } catch (e: any) {
        message.error(e?.response?.data?.status?.detail ?? e?.data?.status?.detail ?? '触发失败');
      } finally { triggeringId.value = null; }
    };

    const handleTriggerConfirm = (task: InspectionTask, close: () => void) => {
      Modal.confirm({
        title: '确认试跑',
        icon: () => <PlayCircleOutlined />,
        content: `确定要立即执行一次「${task.name}」吗？执行结果可在历史记录中查看。`,
        okText: '确定',
        cancelText: '取消',
        onOk: () => {
          close();
          handleTrigger(task);
        },
      });
    };

    const openDetail = (task: InspectionTask) => {
      router.push(`/inspection/tasks/${task.id}`);
    };

    const openHistory = (task: InspectionTask) => {
      router.push({ path: '/inspection/history', query: { taskId: task.id } });
    };

    const route = useRoute();

    onMounted(async () => {
      // 旧通知链接 /inspection?taskId=xxx 或 /inspection?editTaskId=xxx
      // → 统一跳转到独立详情页（编辑改为在详情页就地进行）
      const taskIdFromUrl = (route.query.taskId as string | undefined)
        ?? (route.query.editTaskId as string | undefined);
      if (taskIdFromUrl?.trim()) {
        router.replace(`/inspection/tasks/${taskIdFromUrl.trim()}`);
        return;
      }

      fetchAgentOptions();
      try {
        const [user, editorsRes] = await Promise.all([
          fetchCurrentUser(),
          AgentConfigResource.systemEditors(),
        ]);
        currentUserMail.value = user?.mail ?? '';
        const employeeNumber = user?.employeeNumber ?? '';
        const editorsBody = editorsRes?.data?.body ?? editorsRes?.data;
        const editorIds: string[] = editorsBody?.userIds ?? editorsBody?.user_ids ?? [];
        canEditSystemAgent.value = !!employeeNumber && editorIds.some((id: string) => (id || '').trim() === employeeNumber);
      } catch { /* ignore */ }
      await Promise.all([fetchTasks(), fetchGroups(), fetchEmployees(), fetchModelOptions()]);
    });

    // ── columns ──
    const columns = [
      {
        title: '任务名',
        dataIndex: 'name',
        key: 'name',
        width: 200,
        ellipsis: true,
        customRender: ({ record }: { record: InspectionTask }) => (
          <a onClick={() => openDetail(record)}>{record.name || '—'}</a>
        ),
      },
      {
        title: 'Agent',
        dataIndex: 'agentName',
        key: 'agentName',
        width: 130,
        ellipsis: true,
        customRender: ({ text }: { text?: string }) =>
          text ? (
            <Tooltip title={text}>
              <Tag color={agentColor(text)} style={S.agentTag}>
                {text}
              </Tag>
            </Tooltip>
          ) : (
            '—'
          ),
      },
      {
        title: '模型',
        dataIndex: 'model',
        key: 'model',
        width: 100,
        ellipsis: true,
        customRender: ({ text }: { text?: string }) => (
          <Tooltip title={text ? modelDisplayLabel(text) : '默认'}>
            <span style={{ fontSize: '12px' }}>{text ? modelDisplayLabel(text) : '默认'}</span>
          </Tooltip>
        ),
      },
      {
        title: '通知组',
        dataIndex: 'notifyGroup',
        key: 'notifyGroup',
        width: 100,
        ellipsis: true,
        customRender: ({ record }: { record: InspectionTask }) => groupName(record.notifyGroup),
      },
      {
        title: '定时巡检',
        key: 'cronSchedule',
        width: 150,
        customRender: ({ record }: { record: InspectionTask }) => {
          const dot = (color: string): CSSProperties => ({
            display: 'inline-block', width: '6px', height: '6px', borderRadius: '50%', background: color, flexShrink: '0',
          });
          const dotColor = record.enabled ? '#52c41a' : 'rgba(0,0,0,0.15)';
          const textColor = record.enabled ? 'rgba(0,0,0,0.65)' : 'rgba(0,0,0,0.35)';
          return (
            <Tooltip title={record.cron}>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: '6px', fontSize: '12px', color: textColor }}>
                <span style={dot(dotColor)} />{cronToHuman(record.cron)}
              </span>
            </Tooltip>
          );
        },
      },
      {
        title: '下次执行',
        key: 'nextRun',
        width: 155,
        customRender: ({ record }: { record: InspectionTask }) => {
          if (!record.enabled) return <span style={S.nextRunMuted}>已关闭</span>;
          const next = getNextCronTime(record.cron);
          if (!next) return <span style={S.nextRunMuted}>—</span>;
          return <span style={S.nextRunText}>{next.toLocaleString('zh-CN')}</span>;
        },
      },
      {
        title: '更新时间',
        dataIndex: 'updatedAt',
        key: 'updatedAt',
        width: 145,
        customRender: ({ text }: { text: string }) => (
          <span style={S.updatedAtText}>{fmtTime(text)}</span>
        ),
      },
      {
        title: '操作',
        key: 'actions',
        width: 180,
        fixed: 'right' as const,
        customRender: ({ record }: { record: InspectionTask }) => {
          const close = () => { moreOpenId.value = null; };
          const editable = canOperate(record);
          const menuContent = (
            <div style={{ minWidth: '130px', padding: '4px 0' }}>
              <div
                style={editable ? S.moreItem : S.moreItemDisabled}
                onMouseenter={(e: any) => { if (editable) e.currentTarget.style.background = '#f5f5f5'; }}
                onMouseleave={(e: any) => { e.currentTarget.style.background = 'transparent'; }}
                onClick={() => { if (editable) handleTriggerConfirm(record, close); }}
              >
                <PlayCircleOutlined /> 试跑
              </div>
              <div
                style={S.moreItem}
                onMouseenter={(e: any) => { e.currentTarget.style.background = '#f5f5f5'; }}
                onMouseleave={(e: any) => { e.currentTarget.style.background = 'transparent'; }}
                onClick={() => { openHistory(record); close(); }}
              >
                <HistoryOutlined /> 历史记录
              </div>
              <div
                style={record.yjobJobUrl ? S.moreItem : S.moreItemDisabled}
                onMouseenter={(e: any) => { if (record.yjobJobUrl) e.currentTarget.style.background = '#f5f5f5'; }}
                onMouseleave={(e: any) => { e.currentTarget.style.background = 'transparent'; }}
                onClick={() => { if (record.yjobJobUrl) { window.open(record.yjobJobUrl, '_blank'); close(); } }}
              >
                <LinkOutlined /> Job 链接
              </div>
              {editable && (
                <>
                  <div style={{ height: '1px', background: '#f0f0f0', margin: '4px 0' }} />
                  <div
                    style={{ ...S.moreItem, color: '#ff4d4f' }}
                    onMouseenter={(e: any) => { e.currentTarget.style.background = '#fff1f0'; }}
                    onMouseleave={(e: any) => { e.currentTarget.style.background = 'transparent'; }}
                    onClick={() => { handleDelete(record); close(); }}
                  >
                    <DeleteOutlined /> 删除
                  </div>
                </>
              )}
            </div>
          );

          return (
            <span
              style={{ display: 'inline-flex', alignItems: 'center', gap: '2px' }}
              onClick={(e: Event) => e.stopPropagation()}
              onMousedown={(e: Event) => e.stopPropagation()}
            >
              {editable ? (
                <Button type="link" size="small" onClick={() => openEdit(record)}>
                  <EditOutlined /> 编辑
                </Button>
              ) : (
                <Button type="link" size="small" onClick={() => openDetail(record)}>
                  查看
                </Button>
              )}
              {editable && (
                <Tooltip title={record.enabled ? '关闭定时巡检' : '开启定时巡检'}>
                  <Switch
                    size="small"
                    checked={record.enabled}
                    onChange={() => toggleEnabled(record)}
                    style={{ marginLeft: '4px', marginRight: '4px' }}
                  />
                </Tooltip>
              )}
              <Popover
                trigger="click"
                placement="bottomRight"
                open={moreOpenId.value === record.id}
                onUpdate:open={(open: boolean) => { if (!open) moreOpenId.value = null; }}
                content={menuContent}
                getPopupContainer={() => document.body}
                overlayStyle={{ padding: 0 }}
              >
                <span
                  style={{ color: 'var(--ant-primary-color)', cursor: 'pointer', fontSize: '13px', whiteSpace: 'nowrap', userSelect: 'none', padding: '0 4px' }}
                  onClick={(e: Event) => { e.stopPropagation(); moreOpenId.value = moreOpenId.value === record.id ? null : record.id; }}
                >
                  更多 <DownOutlined style={{ fontSize: 10 }} />
                </span>
              </Popover>
            </span>
          );
        },
      },
    ];

    // ── render ──
    return () => (
      <div style={S.page}>
        {/* ── Toolbar ── */}
        <div style={S.toolbar}>
          <Input
            v-model:value={nameKeyword.value}
            placeholder="搜索任务名"
            allowClear
            prefix={<SearchOutlined style={{ color: 'rgba(0,0,0,0.25)' }} />}
            style={{ width: '220px' }}
            onPressEnter={() => fetchTasks(1)}
          />

          <Select
            v-model:value={agentNameFilter.value}
            placeholder="Agent"
            allowClear
            showSearch
            optionFilterProp="label"
            filterOption={filterOption}
            style={{ width: '150px' }}
            options={agentOptions.value}
            onChange={() => fetchTasks(1)}
          />

          <Select
            v-model:value={notifyGroupFilter.value}
            placeholder="通知组"
            allowClear
            showSearch
            optionFilterProp="label"
            filterOption={filterOption}
            style={{ width: '150px' }}
            loading={groupsLoading.value}
            options={groupSelectOptions()}
            onChange={() => fetchTasks(1)}
          />

          <Select
            v-model:value={enabledFilter.value}
            placeholder="状态"
            allowClear
            style={{ width: '100px' }}
            options={([
              { label: '全部', value: undefined },
              { label: '开启', value: true },
              { label: '关闭', value: false },
            ] as any)}
            onChange={() => fetchTasks(1)}
          />

          <Button
            type="primary"
            icon={<SearchOutlined />}
            onClick={() => fetchTasks(1)}
            loading={loading.value}
          >
            查询
          </Button>

          <div style={{ flex: '1' }} />

          <Button icon={<HistoryOutlined />} onClick={() => router.push('/inspection/history')}>历史记录</Button>
          <Button type="primary" icon={<PlusOutlined />} onClick={openCreate}>新建任务</Button>
        </div>

        {/* ── Table ── */}
        <div style={S.body}>
          <div style={S.tableWrap}>
            <Table
              rowKey="id"
              columns={columns}
              dataSource={tasks.value}
              loading={loading.value}
              pagination={false}
              size="middle"
              scroll={{ x: 1260 }}
            />
          </div>
        </div>

        {/* ── Pagination ── */}
        {total.value > PAGE_SIZE && (
          <div style={S.footer}>
            <Pagination
              current={page.value}
              total={total.value}
              pageSize={PAGE_SIZE}
              showSizeChanger={false}
              showTotal={(t: number) => `共 ${t} 条`}
              onChange={(p: number) => fetchTasks(p)}
            />
          </div>
        )}

        {/* ── Create / Edit Modal（抽为独立组件，详情页复用） ── */}
        <EditTaskModal
          open={formVisible.value}
          mode={formMode.value}
          task={editingTask.value}
          agentOptions={agentOptions.value}
          groupOptions={groupOptions.value}
          groupsLoading={groupsLoading.value}
          employeeOptions={employeeOptions.value}
          employeesLoading={employeesLoading.value}
          modelOptions={modelOptions.value}
          modelOptionsLoading={modelOptionsLoading.value}
          onUpdate:open={(v: boolean) => { formVisible.value = v; }}
          onSuccess={() => { fetchTasks(); }}
        />

      </div>
    );
  },
});
