import {
  CloseOutlined,
  CommentOutlined,
  DeleteOutlined,
  ExclamationCircleOutlined,
  LockOutlined,
  LoadingOutlined,
  PauseCircleOutlined,
  PlusOutlined,
  ReloadOutlined,
  SafetyCertificateOutlined,
  SendOutlined,
  StopOutlined,
  UserDeleteOutlined,
} from '@ant-design/icons-vue';
import {
  Button,
  Col,
  DatePicker,
  Drawer,
  Empty,
  Form,
  Input,
  message,
  Modal,
  Row,
  Select,
  Space,
  Spin,
  Table,
  Tabs,
  Tag,
  Tooltip,
} from 'ant-design-vue';
import axios from 'axios';
import dayjs from 'dayjs';
import type { CSSProperties } from 'vue';
import { computed, defineComponent, nextTick, onMounted, onUnmounted, ref, watch } from 'vue';
import { useRoute } from 'vue-router';

import ChatResource from '@/resources/chat';
import { QualityRiskResource } from '@/resources/dashboard';
import { fetchCurrentUser } from '@/utils/user-cache';
import { fetchViewers } from '@/utils/viewers-cache';
import { fetchEmployeesCached } from '@/utils/employee-cache';

const S: Record<string, CSSProperties> = {
  page: {
    display: 'flex',
    flexDirection: 'column',
    height: 'calc(100vh - 64px)',
    backgroundColor: '#f0f2f5',
    overflow: 'auto',
  },
  toolbar: {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    padding: '12px 24px',
    backgroundColor: '#fff',
    borderBottom: '1px solid #f0f0f0',
    flexShrink: 0,
  },
  toolbarLeft: {
    display: 'flex',
    alignItems: 'center',
    gap: '16px',
  },
  title: {
    fontSize: '18px',
    fontWeight: 600,
    margin: 0,
  },
  content: {
    flex: 1,
    padding: '16px 24px',
    overflow: 'auto',
  },
  msgUser: {
    alignSelf: 'flex-end',
    maxWidth: '85%',
    padding: '12px 16px',
    borderRadius: '14px',
    backgroundColor: 'rgba(108, 92, 231, 0.1)',
    fontSize: '14px',
    lineHeight: '1.6',
    border: '1px solid rgba(108, 92, 231, 0.2)',
    whiteSpace: 'pre-wrap' as const,
  },
  msgBot: {
    alignSelf: 'flex-start',
    maxWidth: '85%',
    padding: '12px 16px',
    borderRadius: '14px',
    backgroundColor: 'rgba(248, 250, 252, 0.95)',
    fontSize: '14px',
    lineHeight: '1.6',
    border: '1px solid rgba(148, 163, 184, 0.15)',
    boxShadow: '0 1px 2px rgba(0,0,0,0.03)',
    whiteSpace: 'pre-wrap' as const,
  },
  chatBody: {
    display: 'flex',
    flexDirection: 'column',
    gap: '12px',
    padding: '16px',
    overflowY: 'auto' as const,
    flex: 1,
  },
  chatInput: {
    display: 'flex',
    gap: '8px',
    padding: '12px 16px',
    borderTop: '1px solid #f0f0f0',
    backgroundColor: '#fff',
  },
};

const ACTION_TYPE_OPTIONS = [
  { value: 'disable_inspection', label: '巡检任务禁用', icon: <PauseCircleOutlined /> },
  { value: 'disable_agent', label: 'Agent 禁用', icon: <StopOutlined /> },
  { value: 'freeze_user', label: '用户冻结', icon: <UserDeleteOutlined /> },
];

const ACTION_TYPE_LABELS: Record<string, string> = {
  disable_inspection: '巡检任务禁用',
  disable_agent: 'Agent 禁用',
  freeze_user: '用户冻结',
};

const OP_LABELS: Record<string, { label: string; color: string }> = {
  create: { label: '创建', color: 'red' },
  revoke: { label: '解除', color: 'green' },
};

interface DiscussMessage {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  timestamp: Date;
  traceId?: string;
  isStreaming?: boolean;
  isReportContext?: boolean;
}

export default defineComponent({
  name: 'RiskControlPage',
  setup() {
    const route = useRoute();

    const canView = ref(false);
    const permissionLoaded = ref(false);

    async function fetchPermission() {
      try {
        const [user, viewers] = await Promise.all([
          fetchCurrentUser(),
          fetchViewers(),
        ]);
        const employeeNumber = user?.employeeNumber ?? '';
        canView.value =
          !!employeeNumber && viewers.risk_control.some((id: string) => (id || '').trim() === employeeNumber);
      } catch {
        canView.value = false;
      } finally {
        permissionLoaded.value = true;
      }
    }

    const activeTab = ref('active');
    const loading = ref(false);

    const activeRestrictions = ref<Record<string, any[]>>({});
    const activeTotal = ref(0);
    const activeSearch = ref('');
    const activeTypeFilter = ref('all');

    const logActions = ref<any[]>([]);
    const logTotal = ref(0);
    const logPage = ref(1);
    const logPageSize = ref(20);

    const agentConcurrency = ref<any[]>([]);

    const createModalVisible = ref(false);
    const createForm = ref({
      action_type: 'disable_inspection' as string,
      target_ids: [] as string[],
      target_names_map: {} as Record<string, string>,
      reason: '',
      duration_preset: '24h' as string,
      time_range: null as [any, any] | null,
    });
    const creating = ref(false);

    const targetOptions = ref<any[]>([]);
    const targetSearchLoading = ref(false);
    let targetSearchTimer: ReturnType<typeof setTimeout> | null = null;


    const revokeModalVisible = ref(false);
    const revokeActionType = ref('');
    const revokeTargetId = ref('');
    const revokeTargetName = ref('');
    const revokeReason = ref('');
    const revoking = ref(false);

    // ──── Discuss drawer state ────
    const discussOpen = ref(false);
    const discussTicketId = ref('');
    const discussMessages = ref<DiscussMessage[]>([]);
    const discussSessionId = ref<string | null>(null);
    const discussLoading = ref(false);
    const discussSendLoading = ref(false);
    const discussInputValue = ref('');
    const discussPendingTraceId = ref<string | null>(null);
    const discussPollTimer = ref<ReturnType<typeof setInterval> | null>(null);
    const discussBodyRef = ref<HTMLElement | null>(null);
    const POLL_INTERVAL = 2000;

    // ──── Actions CRUD ────

    async function fetchActiveRestrictions() {
      loading.value = true;
      try {
        const { data } = await axios.get('/atticus/quality-risk/actions/active');
        const body = data?.body || {};
        activeRestrictions.value = body;
        let count = 0;
        for (const items of Object.values(body)) {
          count += (items as any[]).length;
        }
        activeTotal.value = count;
      } catch (e) {
        console.error('Failed to fetch active restrictions', e);
      } finally {
        loading.value = false;
      }
    }

    async function fetchLogActions() {
      loading.value = true;
      try {
        const params: any = {
          skip: (logPage.value - 1) * logPageSize.value,
          limit: logPageSize.value,
        };
        const { data } = await axios.get('/atticus/quality-risk/actions', { params });
        const body = data?.body || {};
        logActions.value = body.actions || [];
        logTotal.value = body.total || 0;
      } catch (e) {
        console.error('Failed to fetch action log', e);
      } finally {
        loading.value = false;
      }
    }

    async function fetchAgentConcurrency() {
      loading.value = true;
      try {
        const { data } = await axios.get('/atticus/ops/agent-concurrency');
        agentConcurrency.value = data?.body?.agents || [];
      } catch (e) {
        console.error('Failed to fetch agent concurrency', e);
      } finally {
        loading.value = false;
      }
    }

    function fetchCurrentTab() {
      if (activeTab.value === 'active') fetchActiveRestrictions();
      else if (activeTab.value === 'history') fetchLogActions();
      else if (activeTab.value === 'agent-concurrency') fetchAgentConcurrency();
    }

    async function searchTargets(keyword: string) {
      const type = createForm.value.action_type;
      if (type === 'freeze_user') {
        targetSearchLoading.value = true;
        try {
          const employees = await fetchEmployeesCached();
          const kw = (keyword || '').trim().toLowerCase();
          const filtered = kw
            ? employees.filter(e => (e.name || '').toLowerCase().includes(kw) || (e.mail || '').toLowerCase().includes(kw) || (e.id || '').toLowerCase().includes(kw))
            : employees;
          targetOptions.value = filtered.slice(0, 30).map(e => ({
            id: e.mail || e.id,
            // name: 用于后端存储的 target_name，只保留姓名
            name: e.name || (e.mail || e.id),
            // label: 前端下拉展示，带上邮箱方便区分
            label: e.name ? `${e.name} (${e.mail || e.id})` : (e.mail || e.id),
          }));
        } catch { targetOptions.value = []; }
        finally { targetSearchLoading.value = false; }
        return;
      }
      const endpoint = type === 'disable_inspection'
        ? '/atticus/quality-risk/targets/inspections'
        : '/atticus/quality-risk/targets/agents';
      targetSearchLoading.value = true;
      try {
        const { data } = await axios.get(endpoint, { params: { keyword, limit: 10 } });
        targetOptions.value = data?.body?.items || [];
      } catch { targetOptions.value = []; }
      finally { targetSearchLoading.value = false; }
    }

    function handleTargetSearch(val: string) {
      if (targetSearchTimer) clearTimeout(targetSearchTimer);
      targetSearchTimer = setTimeout(() => searchTargets(val), 300);
    }

    function handleTargetsChange(selectedIds: string[]) {
      createForm.value.target_ids = selectedIds;
      const namesMap: Record<string, string> = {};
      for (const id of selectedIds) {
        const opt = targetOptions.value.find((o: any) => o.id === id);
        if (opt) namesMap[id] = opt.name || id;
      }
      createForm.value.target_names_map = namesMap;
    }

    async function handleCreate() {
      if (!createForm.value.target_ids.length) {
        message.error('请选择目标');
        return;
      }
      const isPermanent = createForm.value.duration_preset === 'permanent';
      if (!isPermanent && !createForm.value.time_range) {
        message.error('请选择管控时间段');
        return;
      }
      creating.value = true;
      try {
        const payload: any = {
          action_type: createForm.value.action_type,
          target_ids: createForm.value.target_ids,
          target_names: createForm.value.target_ids.map(
            id => createForm.value.target_names_map[id] || id,
          ),
          reason: createForm.value.reason,
          permanent: isPermanent,
        };
        if (!isPermanent && createForm.value.time_range) {
          const [s, e] = createForm.value.time_range;
          payload.start_time = dayjs.isDayjs(s) ? s.toISOString() : s;
          payload.end_time = dayjs.isDayjs(e) ? e.toISOString() : e;
        }

        const { data } = await axios.post('/atticus/quality-risk/actions', payload);
        if (data?.status?.code === 0) {
          message.success('管控措施已创建');
          createModalVisible.value = false;
          resetCreateForm();
          fetchCurrentTab();
        } else {
          message.error(data?.status?.detail || '创建失败');
        }
      } catch (e: any) {
        message.error(e?.message || '创建失败');
      } finally {
        creating.value = false;
      }
    }

    async function handleRevoke() {
      if (!revokeActionType.value || !revokeTargetId.value) return;
      revoking.value = true;
      try {
        const { data } = await axios.post('/atticus/quality-risk/actions/revoke', {
          action_type: revokeActionType.value,
          target_id: revokeTargetId.value,
          reason: revokeReason.value,
        });
        if (data?.status?.code === 0) {
          message.success('已解除管控');
          revokeModalVisible.value = false;
          revokeReason.value = '';
          fetchCurrentTab();
        } else {
          message.error(data?.status?.detail || '解除失败');
        }
      } catch (e: any) {
        message.error(e?.message || '解除失败');
      } finally {
        revoking.value = false;
      }
    }

    function resetCreateForm() {
      createForm.value = {
        action_type: 'disable_inspection',
        target_ids: [],
        target_names_map: {},
        reason: '',
        duration_preset: '24h',
        time_range: [dayjs(), dayjs().add(24, 'hour')],
      };
      targetOptions.value = [];
    }

    function openRevokeModal(actionType: string, targetId: string, targetName: string) {
      revokeActionType.value = actionType;
      revokeTargetId.value = targetId;
      revokeTargetName.value = targetName;
      revokeReason.value = '';
      revokeModalVisible.value = true;
    }

    // ──── Discuss drawer logic ────

    function scrollToBottom(force = false) {
      nextTick(() => {
        const el = discussBodyRef.value;
        if (!el) return;
        if (force || el.scrollHeight - el.scrollTop - el.clientHeight < 100) {
          el.scrollTop = el.scrollHeight;
        }
      });
    }

    function stopPolling() {
      if (discussPollTimer.value) {
        clearInterval(discussPollTimer.value);
        discussPollTimer.value = null;
      }
    }

    async function openDiscuss(ticketId: string) {
      discussTicketId.value = ticketId;
      discussMessages.value = [];
      discussSessionId.value = null;
      discussPendingTraceId.value = null;
      stopPolling();
      discussOpen.value = true;
      discussLoading.value = true;

      try {
        const res = await ChatResource.getQualityRiskDiscussHistory({ params: { ticketId } });
        const body = res?.data?.body;
        const raw: any[] = body?.messages || [];

        const msgs: DiscussMessage[] = raw.map((m: any) => ({
          id: m.traceId || m.id || `${Math.random()}`,
          role: m.role === 'user' ? 'user' as const : 'assistant' as const,
          content: m.content || '',
          timestamp: m.timestamp ? new Date(m.timestamp) : new Date(),
          traceId: m.traceId,
          isReportContext: m.isReportContext,
          isStreaming: m.role === 'assistant' && !m.content,
        }));

        discussMessages.value = msgs;
        discussSessionId.value = body?.sessionId || null;

        const lastAssistant = [...msgs].reverse().find(m => m.role === 'assistant' && m.isStreaming);
        if (lastAssistant?.traceId) {
          discussPendingTraceId.value = lastAssistant.traceId;
          startPolling(lastAssistant.traceId);
        }

        scrollToBottom(true);
      } catch (e) {
        console.error('Failed to load discuss history', e);
      } finally {
        discussLoading.value = false;
      }
    }

    function startPolling(traceId: string) {
      stopPolling();
      discussPollTimer.value = setInterval(async () => {
        try {
          const res = await ChatResource.getPendingTrace({ params: { traceId } });
          const body = res?.data?.body;
          if (!body) return;

          const answer = body.answer || '';
          const isComplete = !!answer;

          const msgs = [...discussMessages.value];
          const idx = msgs.findIndex(m => m.traceId === traceId && m.role === 'assistant');
          if (idx >= 0) {
            msgs[idx] = {
              ...msgs[idx],
              content: answer,
              isStreaming: !isComplete,
            };
            discussMessages.value = msgs;
          }

          if (isComplete) {
            discussPendingTraceId.value = null;
            stopPolling();
          }
          scrollToBottom();
        } catch {
          // keep polling on transient errors
        }
      }, POLL_INTERVAL);
    }

    async function sendDiscussMessage() {
      const query = discussInputValue.value.trim();
      if (!query || !discussTicketId.value) return;
      if (discussSendLoading.value || discussPendingTraceId.value) return;

      discussSendLoading.value = true;
      discussInputValue.value = '';

      try {
        const sessionIdToSend = discussSessionId.value || undefined;
        const payload: Record<string, any> = {
          question: query,
          ticketId: discussTicketId.value,
          source: 'quality_risk_discuss',
          sessionId: sessionIdToSend,
          agentName: 'default',
        };
        const sendRes = await ChatResource.sendMessage(payload);
        const body = sendRes?.data?.body;
        if (!body?.traceId || !body?.sessionId) throw new Error('Invalid response');

        discussMessages.value = [
          ...discussMessages.value,
          {
            id: `${body.traceId}-user`,
            role: 'user',
            content: query,
            timestamp: new Date(),
            traceId: body.traceId,
          },
          {
            id: `${body.traceId}-assistant`,
            role: 'assistant',
            content: '',
            timestamp: new Date(),
            traceId: body.traceId,
            isStreaming: true,
          },
        ];
        discussSessionId.value = body.sessionId;
        discussPendingTraceId.value = body.traceId;
        startPolling(body.traceId);
        scrollToBottom(true);
      } catch (e: any) {
        const status = e?.response?.data?.status;
        const msg = status?.code === 10003 ? '请等待当前对话完成后再发送' : '发送失败，请重试';
        message.error(msg);
        discussInputValue.value = query;
      } finally {
        discussSendLoading.value = false;
      }
    }

    // ──── Lifecycle ────

    watch(() => createForm.value.action_type, () => {
      createForm.value.target_ids = [];
      createForm.value.target_names_map = {};
      targetOptions.value = [];
      searchTargets('');
    });

    watch(() => createModalVisible.value, (visible) => {
      if (visible) {
        searchTargets('');
        if (!createForm.value.time_range) {
          createForm.value.time_range = [dayjs(), dayjs().add(24, 'hour')];
        }
      }
    });

    watch([activeTab], () => fetchCurrentTab());
    watch([logPage, logPageSize], ([, newSize], [, oldSize]) => {
      if (newSize !== oldSize) logPage.value = 1;
      if (activeTab.value === 'history') fetchLogActions();
    });

    onMounted(async () => {
      await fetchPermission();
      if (!canView.value) return;
      fetchCurrentTab();
      const urlTab = route.query.tab as string | undefined;
      const urlTicketId = route.query.ticketId as string | undefined;
      if (urlTab === 'discuss' && urlTicketId) {
        openDiscuss(urlTicketId);
      }
    });

    onUnmounted(() => stopPolling());

    const filteredActiveItems = computed(() => {
      const all: any[] = [];
      for (const [atype, items] of Object.entries(activeRestrictions.value)) {
        for (const item of items as any[]) {
          all.push({ ...item, action_type: atype });
        }
      }
      let filtered = all;
      if (activeTypeFilter.value !== 'all') {
        filtered = filtered.filter(i => i.action_type === activeTypeFilter.value);
      }
      const kw = (activeSearch.value || '').trim().toLowerCase();
      if (kw) {
        filtered = filtered.filter(i =>
          (i.target_name || '').toLowerCase().includes(kw)
          || (i.target_id || '').toLowerCase().includes(kw),
        );
      }
      return filtered;
    });

    const activeTypeCounts = computed(() => {
      const counts: Record<string, number> = {};
      for (const [atype, items] of Object.entries(activeRestrictions.value)) {
        counts[atype] = (items as any[]).length;
      }
      return counts;
    });

    function renderLogTarget(t: any, actionType: string) {
      if (actionType === 'freeze_user') {
        return t.target_name || t.target_id || '';
      }
      const name = t.target_name || t.target_id || '';
      if (t.target_name && t.target_name !== t.target_id) return `${name} (${t.target_id})`;
      return name;
    }

    const logColumns = computed(() => [
      {
        title: '操作',
        dataIndex: 'op',
        key: 'op',
        width: 64,
        customRender: ({ text }: any) => {
          const info = OP_LABELS[text] || { label: text, color: '#666' };
          const dotColor = info.color === 'green' ? '#52c41a' : '#f5222d';
          return (
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: '6px', fontSize: '13px' }}>
              <span style={{ width: '6px', height: '6px', borderRadius: '50%', background: dotColor, flexShrink: 0 }} />
              {info.label}
            </span>
          );
        },
      },
      {
        title: '类型',
        dataIndex: 'action_type',
        key: 'action_type',
        width: 110,
        customRender: ({ text }: any) => {
          const colors: Record<string, string> = { disable_inspection: 'orange', disable_agent: 'red', freeze_user: 'volcano' };
          return <Tag color={colors[text] || 'default'}>{ACTION_TYPE_LABELS[text] || text}</Tag>;
        },
      },
      {
        title: '目标',
        key: 'targets',
        customRender: ({ record }: any) => {
          const targets: any[] = record.targets || [];
          if (!targets.length) {
            return <span>{record.target_name || record.target_id || '—'}</span>;
          }
          if (targets.length === 1) {
            return <span>{renderLogTarget(targets[0], record.action_type)}</span>;
          }
          return (
            <div style={{ lineHeight: '22px' }}>
              {targets.map((t: any, i: number) => (
                <div key={i}>{renderLogTarget(t, record.action_type)}</div>
              ))}
            </div>
          );
        },
      },
      {
        title: '操作人',
        dataIndex: 'operator_name',
        key: 'operator_name',
        width: 90,
      },
      {
        title: '原因',
        dataIndex: 'reason',
        key: 'reason',
        ellipsis: true,
      },
      {
        title: '生效时间',
        dataIndex: 'start_time',
        key: 'start_time',
        width: 150,
        customRender: ({ text }: any) => text ? new Date(text).toLocaleString('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }) : '—',
      },
      {
        title: '到期时间',
        dataIndex: 'expires_at',
        key: 'expires_at',
        width: 150,
        customRender: ({ text, record }: any) => {
          if (!text && record.permanent) return <Tag color="red">永久</Tag>;
          return text ? new Date(text).toLocaleString('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }) : '—';
        },
      },
      {
        title: '记录时间',
        dataIndex: 'created_at',
        key: 'created_at',
        width: 150,
        customRender: ({ text }: any) => text ? new Date(text).toLocaleString('zh-CN') : '—',
      },
    ]);

    return () => {
      if (!permissionLoaded.value) {
        return (
          <div style={S.page}>
            <div style={{ ...S.content, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
              <Spin />
            </div>
          </div>
        );
      }

      if (!canView.value) {
        return (
          <div style={S.page}>
            <div style={S.content}>
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', paddingTop: '120px' }}>
                <Empty description="暂无权限查看管控操作台，请联系管理员配置" />
              </div>
            </div>
          </div>
        );
      }

      return (
      <div style={S.page}>
        <div style={S.toolbar}>
          <div style={S.toolbarLeft}>
            <h2 style={S.title}>
              <SafetyCertificateOutlined style={{ marginRight: '8px' }} />
              管控操作台
            </h2>
          </div>
          <Space>
            <Tooltip title="刷新">
              <Button type="text" icon={<ReloadOutlined spin={loading.value} />} onClick={() => fetchCurrentTab()} />
            </Tooltip>
            <Button type="primary" icon={<PlusOutlined />} onClick={() => { createModalVisible.value = true; }}>
              新建管控
            </Button>
          </Space>
        </div>

        <div style={S.content}>
          <Tabs
            activeKey={activeTab.value}
            onChange={(key: string) => { activeTab.value = key; }}
          >
            <Tabs.TabPane key="active" tab={`生效中 (${activeTotal.value})`} />
            <Tabs.TabPane key="history" tab="操作日志" />
            <Tabs.TabPane key="agent-concurrency" tab="Agent 并发" />
          </Tabs>

          <Spin spinning={loading.value}>
            {activeTab.value === 'active' ? (
              <div>
                <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginBottom: '12px' }}>
                  <Select
                    value={activeTypeFilter.value}
                    onChange={(v: string) => { activeTypeFilter.value = v; }}
                    style={{ width: '160px' }}
                  >
                    <Select.Option value="all">全部类型 ({activeTotal.value})</Select.Option>
                    {ACTION_TYPE_OPTIONS.map(opt => (
                      <Select.Option key={opt.value} value={opt.value}>
                        {opt.label} ({activeTypeCounts.value[opt.value] || 0})
                      </Select.Option>
                    ))}
                  </Select>
                  <Input
                    placeholder="搜索目标名称或 ID"
                    allowClear
                    value={activeSearch.value}
                    onUpdate:value={(v: string) => { activeSearch.value = v; }}
                    style={{ width: '240px' }}
                  />
                </div>
                {filteredActiveItems.value.length === 0
                  ? <Empty description={activeTotal.value === 0 ? '当前无生效中的管控措施' : '无匹配结果'} />
                  : (
                    <Table
                      dataSource={filteredActiveItems.value}
                      rowKey={(r: any) => `${r.action_type}:${r.target_id}`}
                      pagination={false}
                      size="middle"
                      columns={[
                        {
                          title: '类型',
                          dataIndex: 'action_type',
                          key: 'action_type',
                          width: 130,
                          customRender: ({ text }: any) => {
                            const colors: Record<string, string> = { disable_inspection: 'orange', disable_agent: 'red', freeze_user: 'volcano' };
                            return <Tag color={colors[text] || 'default'}>{ACTION_TYPE_LABELS[text] || text}</Tag>;
                          },
                        },
                        {
                          title: '目标',
                          key: 'target',
                          customRender: ({ record }: any) => {
                            if (record.action_type === 'freeze_user') {
                              return <span>{record.target_name || record.target_id}</span>;
                            }
                            return (
                              <div>
                                <span style={{ fontWeight: 500 }}>{record.target_name || record.target_id}</span>
                                {record.target_name && record.target_name !== record.target_id && (
                                  <span style={{ fontSize: '12px', color: '#8c8c8c', marginLeft: '4px' }}>({record.target_id})</span>
                                )}
                              </div>
                            );
                          },
                        },
                        {
                          title: '生效时间',
                          dataIndex: 'start_time',
                          key: 'start_time',
                          width: 160,
                          customRender: ({ text }: any) => text ? new Date(text).toLocaleString('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }) : '—',
                        },
                        {
                          title: '到期时间',
                          dataIndex: 'expires_at',
                          key: 'expires_at',
                          width: 160,
                          customRender: ({ text }: any) => text ? new Date(text).toLocaleString('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }) : <Tag color="red">永久</Tag>,
                        },
                        {
                          title: '操作',
                          key: 'op',
                          width: 80,
                          customRender: ({ record }: any) => (
                            <Button
                              type="link"
                              danger
                              size="small"
                              onClick={() => openRevokeModal(record.action_type, record.target_id, record.target_name || record.target_id)}
                            >
                              解除
                            </Button>
                          ),
                        },
                      ]}
                    />
                  )
                }
              </div>
            ) : activeTab.value === 'agent-concurrency' ? (
              <Table
                dataSource={agentConcurrency.value}
                rowKey="agentName"
                size="middle"
                pagination={false}
                locale={{ emptyText: <Empty description="当前无 Agent 并发占用" /> }}
                columns={[
                  {
                    title: 'Agent',
                    dataIndex: 'agentName',
                    key: 'agentName',
                    customRender: ({ text }: any) => <span style={{ fontWeight: 500 }}>{text || 'unknown'}</span>,
                  },
                  {
                    title: '占用',
                    dataIndex: 'running',
                    key: 'running',
                    width: 120,
                    customRender: ({ text }: any) => <span>{Number(text || 0)}</span>,
                  },
                  {
                    title: '上限',
                    dataIndex: 'limit',
                    key: 'limit',
                    width: 120,
                    customRender: ({ text }: any) => <span>{Number(text || 0)}</span>,
                  },
                  {
                    title: '使用率',
                    key: 'usage',
                    width: 160,
                    customRender: ({ record }: any) => {
                      const running = Number(record.running || 0);
                      const limit = Number(record.limit || 0);
                      const percent = limit > 0 ? Math.round((running / limit) * 100) : 0;
                      const color = percent >= 100 ? '#f5222d' : percent >= 80 ? '#fa8c16' : '#52c41a';
                      return <span style={{ color, fontWeight: 500 }}>{percent}%</span>;
                    },
                  },
                ]}
                v-slots={{
                  expandedRowRender: ({ record }: any) => {
                    const traces: any[] = record.traces || [];
                    if (!traces.length) return <span style={{ color: '#8c8c8c' }}>无占用 trace</span>;
                    const traceStatusMap: Record<string, { label: string; color: string }> = {
                      running: { label: '运行中', color: 'green' },
                      pod_dead: { label: 'Pod 已下线', color: 'orange' },
                      meta_missing: { label: 'Meta 缺失', color: 'red' },
                    };
                    return (
                      <Table
                        dataSource={traces}
                        rowKey="traceId"
                        size="small"
                        pagination={false}
                        style={{ margin: '-4px 0' }}
                        columns={[
                          {
                            title: '状态',
                            dataIndex: 'status',
                            key: 'status',
                            width: 120,
                            customRender: ({ text }: any) => {
                              const cfg = traceStatusMap[text] || { label: text || '未知', color: 'default' };
                              return <Tag color={cfg.color}>{cfg.label}</Tag>;
                            },
                          },
                          {
                            title: 'Trace ID',
                            dataIndex: 'traceId',
                            key: 'traceId',
                            ellipsis: true,
                            customRender: ({ text }: any) => (
                              <Tooltip title={text}>
                                <span style={{ fontFamily: 'monospace', fontSize: '12px' }}>{text}</span>
                              </Tooltip>
                            ),
                          },
                          {
                            title: 'Source',
                            dataIndex: 'source',
                            key: 'source',
                            width: 160,
                            customRender: ({ text }: any) => <Tag>{text || '—'}</Tag>,
                          },
                          {
                            title: 'Pod',
                            dataIndex: 'podId',
                            key: 'podId',
                            width: 200,
                            ellipsis: true,
                            customRender: ({ text }: any) => (
                              <Tooltip title={text}>
                                <span style={{ fontFamily: 'monospace', fontSize: '12px' }}>{text || '—'}</span>
                              </Tooltip>
                            ),
                          },
                          {
                            title: '启动时间',
                            dataIndex: 'startedAt',
                            key: 'startedAt',
                            width: 180,
                            customRender: ({ text }: any) => {
                              if (!text) return '—';
                              const ts = Number(text);
                              return new Date(ts).toLocaleString('zh-CN', {
                                month: '2-digit', day: '2-digit',
                                hour: '2-digit', minute: '2-digit', second: '2-digit',
                              });
                            },
                          },
                          {
                            title: '运行时长',
                            key: 'duration',
                            width: 120,
                            customRender: ({ record: t }: any) => {
                              const ts = Number(t.startedAt || 0);
                              if (!ts) return '—';
                              const sec = Math.floor((Date.now() - ts) / 1000);
                              if (sec < 60) return `${sec}s`;
                              if (sec < 3600) return `${Math.floor(sec / 60)}m ${sec % 60}s`;
                              return `${Math.floor(sec / 3600)}h ${Math.floor((sec % 3600) / 60)}m`;
                            },
                          },
                        ]}
                      />
                    );
                  },
                }}
              />
            ) : (
              <Table
                columns={logColumns.value}
                dataSource={logActions.value}
                rowKey="action_id"
                size="middle"
                scroll={{ x: 1000 }}
                pagination={{
                  current: logPage.value,
                  pageSize: logPageSize.value,
                  total: logTotal.value,
                  showTotal: (t: number) => `共 ${t} 条`,
                  showSizeChanger: true,
                  pageSizeOptions: ['20', '50', '100'],
                  onChange: (p: number, ps: number) => {
                    logPage.value = p;
                    logPageSize.value = ps;
                  },
                }}
              />
            )}
          </Spin>
        </div>

        {/* Discuss Drawer */}
        <Drawer
          title={
            <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
              <CommentOutlined />
              <span>讨论报告</span>
              {discussTicketId.value && (
                <Tag color="blue" style={{ fontSize: '11px' }}>{discussTicketId.value}</Tag>
              )}
            </div>
          }
          open={discussOpen.value}
          onClose={() => { discussOpen.value = false; stopPolling(); }}
          width={640}
          bodyStyle={{ padding: 0, display: 'flex', flexDirection: 'column', height: '100%' }}
        >
          {discussLoading.value ? (
            <div style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', flex: 1 }}>
              <Spin tip="加载讨论记录..." />
            </div>
          ) : (
            <>
              <div ref={discussBodyRef} style={S.chatBody}>
                {discussMessages.value.length === 0 && (
                  <Empty description="暂无讨论记录，发送消息开始讨论" style={{ marginTop: '40px' }} />
                )}
                {discussMessages.value.map((msg) => (
                  <div
                    key={msg.id}
                    style={msg.role === 'user' ? S.msgUser : S.msgBot}
                  >
                    {msg.isReportContext && (
                      <div style={{ fontSize: '11px', color: '#8c8c8c', marginBottom: '4px' }}>
                        📋 报告原文
                      </div>
                    )}
                    {msg.isStreaming && !msg.content ? (
                      <div style={{ color: '#8c8c8c', display: 'flex', alignItems: 'center', gap: '8px' }}>
                        <LoadingOutlined spin />
                        <span>思考中...</span>
                      </div>
                    ) : (
                      msg.content
                    )}
                  </div>
                ))}
              </div>
              <div style={S.chatInput}>
                <Input.TextArea
                  value={discussInputValue.value}
                  onUpdate:value={(v: string) => { discussInputValue.value = v; }}
                  placeholder="输入问题，与 AI 讨论报告内容..."
                  autoSize={{ minRows: 1, maxRows: 4 }}
                  style={{ flex: 1 }}
                  onKeydown={(e: KeyboardEvent) => {
                    if (e.key === 'Enter' && !e.shiftKey) {
                      e.preventDefault();
                      sendDiscussMessage();
                    }
                  }}
                />
                <Button
                  type="primary"
                  icon={<SendOutlined />}
                  loading={discussSendLoading.value}
                  disabled={!discussInputValue.value.trim() || !!discussPendingTraceId.value}
                  onClick={() => sendDiscussMessage()}
                >
                  发送
                </Button>
              </div>
            </>
          )}
        </Drawer>

        {/* Create Modal */}
        <Modal
          title="新建管控措施"
          open={createModalVisible.value}
          onOk={handleCreate}
          onCancel={() => { createModalVisible.value = false; resetCreateForm(); }}
          confirmLoading={creating.value}
          okText="确认创建"
          cancelText="取消"
          width={620}
        >
          <Form layout="vertical" style={{ marginTop: '16px' }}>
            <Form.Item label="管控类型" required>
              <Select
                value={createForm.value.action_type}
                onChange={(v: string) => { createForm.value.action_type = v; }}
              >
                {ACTION_TYPE_OPTIONS.map(opt => (
                  <Select.Option key={opt.value} value={opt.value}>
                    <Space>{opt.icon}{opt.label}</Space>
                  </Select.Option>
                ))}
              </Select>
            </Form.Item>

            <Form.Item
              label={
                createForm.value.action_type === 'disable_inspection' ? '巡检任务'
                : createForm.value.action_type === 'disable_agent' ? 'Agent'
                : '用户'
              }
              required
            >
              <Select
                mode="multiple"
                value={createForm.value.target_ids}
                onChange={(v: string[]) => handleTargetsChange(v)}
                placeholder={
                  createForm.value.action_type === 'disable_inspection' ? '搜索并选择巡检任务'
                  : createForm.value.action_type === 'disable_agent' ? '搜索并选择 Agent'
                  : '搜索并选择用户'
                }
                showSearch
                filterOption={false}
                onSearch={handleTargetSearch}
                loading={targetSearchLoading.value}
                notFoundContent={targetSearchLoading.value ? <Spin size="small" /> : '无匹配结果'}
              >
                {targetOptions.value.map((opt: any) => (
                  <Select.Option key={opt.id} value={opt.id}>
                    {opt.label || opt.name || opt.id}
                    {opt.description ? ` - ${opt.description}` : ''}
                  </Select.Option>
                ))}
              </Select>
            </Form.Item>

            <Form.Item label="原因" extra={`${(createForm.value.reason || '').length}/200`}>
              <Input.TextArea
                value={createForm.value.reason}
                onUpdate:value={(v: string) => { createForm.value.reason = v.slice(0, 200); }}
                rows={2}
                maxlength={200}
                placeholder="描述管控原因"
                showCount
              />
            </Form.Item>

            <Form.Item label="管控时长">
              <Row gutter={8} align="middle">
                <Col flex="120px">
                  <Select
                    value={createForm.value.duration_preset}
                    onChange={(val: string) => {
                      createForm.value.duration_preset = val;
                      if (val === 'permanent') {
                        createForm.value.time_range = null;
                      } else {
                        const presetMap: Record<string, [number, string]> = {
                          '30m': [30, 'minute'], '1h': [1, 'hour'], '2h': [2, 'hour'],
                          '6h': [6, 'hour'], '12h': [12, 'hour'], '24h': [24, 'hour'],
                          '3d': [3, 'day'], '7d': [7, 'day'],
                        };
                        const p = presetMap[val];
                        if (p) createForm.value.time_range = [dayjs(), dayjs().add(p[0], p[1] as any)];
                      }
                    }}
                    style={{ width: '100%' }}
                  >
                    <Select.Option value="30m">30分钟</Select.Option>
                    <Select.Option value="1h">1小时</Select.Option>
                    <Select.Option value="2h">2小时</Select.Option>
                    <Select.Option value="6h">6小时</Select.Option>
                    <Select.Option value="12h">12小时</Select.Option>
                    <Select.Option value="24h">24小时</Select.Option>
                    <Select.Option value="3d">3天</Select.Option>
                    <Select.Option value="7d">7天</Select.Option>
                    <Select.Option value="permanent">永久</Select.Option>
                  </Select>
                </Col>
                {createForm.value.duration_preset !== 'permanent' && (
                  <Col flex="auto">
                    <DatePicker.RangePicker
                      showTime={{ format: 'HH:mm' }}
                      format="YYYY-MM-DD HH:mm"
                      value={createForm.value.time_range as any}
                      onChange={(dates: any) => { createForm.value.time_range = dates; }}
                      style={{ width: '100%' }}
                      placeholder={['开始时间', '结束时间'] as any}
                    />
                  </Col>
                )}
              </Row>
            </Form.Item>

          </Form>
        </Modal>

        {/* Revoke Modal */}
        <Modal
          title="解除管控"
          open={revokeModalVisible.value}
          onOk={handleRevoke}
          onCancel={() => { revokeModalVisible.value = false; }}
          confirmLoading={revoking.value}
          okText="确认解除"
          okButtonProps={{ danger: true }}
          cancelText="取消"
        >
          <div style={{ marginBottom: '12px' }}>
            <ExclamationCircleOutlined style={{ color: '#faad14', marginRight: '8px' }} />
            确认解除 <strong>{revokeTargetName.value}</strong> 的管控？相关人员将收到通知。
          </div>
          <Form.Item label="解除原因 (可选)">
            <Input.TextArea
              value={revokeReason.value}
              onUpdate:value={(v: string) => { revokeReason.value = v; }}
              rows={2}
              placeholder="描述解除原因"
            />
          </Form.Item>
        </Modal>
      </div>
    );
    };
  },
});
