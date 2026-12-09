/**
 * 巡检任务详情页 `/inspection/tasks/:id`。
 *
 * 支持"就地编辑"：点击 Hero 上的编辑按钮后，页面不再弹出 Modal，
 * 而是切换到宽版双列编辑布局；保存/取消后回到只读态。
 *
 * 只读态：淡灰背景 + 白色卡片 + 柔光阴影 + 分区留白，最大宽度 1440px。
 * 编辑态：双列布局——
 *   - 左列：基本信息 → 调度策略 → 巡检指令（textarea 用 flex-grow 撑满剩余高度，
 *     以此自动对齐右列的总高度，避免调度策略未配置时出现大片留白）
 *   - 右列：通知与输出 → 可操作成员
 *   - 底部全宽：系统信息
 */
import {
  ArrowLeftOutlined,
  CheckOutlined,
  ClockCircleOutlined,
  CloseOutlined,
  EditOutlined,
  HistoryOutlined,
  LinkOutlined,
  ShareAltOutlined,
  TeamOutlined,
  ThunderboltOutlined,
  ToolOutlined,
} from '@ant-design/icons-vue';
import {
  Button,
  Col,
  Form,
  Input,
  InputNumber,
  message,
  Modal,
  Result,
  Row,
  Select,
  Spin,
  Switch,
  Tag,
  Tooltip,
} from 'ant-design-vue';
import type { CSSProperties } from 'vue';
import { computed, defineComponent, onMounted, ref } from 'vue';
import { useRoute, useRouter } from 'vue-router';

import AgentConfigResource from '@/resources/agent-config';
import AlertAnalysisResource from '@/resources/alert-analysis';
import ChatResource from '@/resources/chat';
import InspectionResource from '@/resources/inspection';
import {
  buildEmployeeMailSelectOptions,
  employeeLabelByMail,
  fetchEmployeesCached,
  filterEmployeeSelectOption,
} from '@/utils/employee-cache';
import { fetchCurrentUser } from '@/utils/user-cache';

import {
  agentColor,
  CRON_PRESETS,
  cronToHuman,
  fmtTime,
  getNextCronTime,
  groupName,
  isOnTheHourCron,
  modelDisplayLabel,
  personName,
} from './shared';
import type { InspectionTask } from './shared';

const v = (name: string) => `var(${name})`;

interface FormState {
  instruction: string;
  agentName: string;
  model: string;
  notifyGroup: string;
  notifyPersons: string[];
  notifyWebhooks: string[];
  cron: string;
  enabled: boolean;
  feishuOutputWikiLink: string;
  operators: string[];
  autoAdoptionEnabled: boolean;
  burstEnabled: boolean;
  burstIntervalMinutes: number;
}

const S: Record<string, CSSProperties> = {
  page: {
    backgroundColor: v('--color-sidebar'),
    minHeight: 'calc(100vh - 64px)',
  },
  content: {
    maxWidth: '1440px',
    margin: '0 auto',
    padding: '24px 32px 48px',
  },
  breadcrumb: {
    display: 'flex',
    alignItems: 'center',
    marginBottom: '12px',
  },
  hero: {
    background: v('--color-white'),
    borderRadius: v('--radius-lg'),
    padding: '20px 24px',
    boxShadow: v('--shadow-soft'),
    marginBottom: '12px',
    display: 'flex',
    alignItems: 'flex-start',
    justifyContent: 'space-between',
    gap: '24px',
  },
  heroTitle: {
    fontSize: v('--text-2xl'),
    fontWeight: 700,
    color: v('--color-black'),
    letterSpacing: '-0.3px',
    margin: 0,
    lineHeight: 1.3,
    wordBreak: 'break-all',
  },
  metaRow: {
    display: 'flex',
    flexWrap: 'wrap',
    alignItems: 'center',
    gap: '6px 18px',
    marginTop: '14px',
    fontSize: v('--text-xs'),
    color: v('--color-gray'),
  },
  metaItem: {
    display: 'inline-flex',
    alignItems: 'center',
    gap: '6px',
  },
  metaLabel: {
    color: '#BBBBC0',
    textTransform: 'uppercase' as const,
    letterSpacing: '0.04em',
    fontSize: '10px',
  },
  metaValue: {
    color: v('--color-black'),
    fontSize: v('--text-xs'),
  },
  card: {
    background: v('--color-white'),
    borderRadius: v('--radius-lg'),
    padding: '20px 24px',
    boxShadow: v('--shadow-soft'),
  },
  cardTitle: {
    fontSize: v('--text-base'),
    fontWeight: 600,
    color: v('--color-black'),
    margin: '0 0 14px',
    display: 'flex',
    alignItems: 'center',
    gap: '6px',
  },
  mainGrid: {
    display: 'grid',
    gridTemplateColumns: 'minmax(0, 1fr) 460px',
    alignItems: 'stretch',
    gap: '12px',
    marginBottom: '12px',
  },
  subCol: {
    display: 'flex',
    flexDirection: 'column' as const,
    gap: '12px',
    minWidth: 0,
    height: '100%',
  },
  dLabel: {
    fontSize: v('--text-xs'),
    color: v('--color-gray'),
    marginBottom: '4px',
    lineHeight: '1.4',
  },
  dVal: {
    fontSize: v('--text-sm'),
    color: v('--color-black'),
    lineHeight: '1.6',
    wordBreak: 'break-all',
  },
  dMuted: {
    fontSize: v('--text-sm'),
    color: v('--color-gray'),
    lineHeight: '1.6',
  },
  instructionBox: {
    whiteSpace: 'pre-wrap' as const,
    wordBreak: 'break-word' as const,
    padding: '14px 16px',
    background: '#FAFAFC',
    borderRadius: v('--radius-md'),
    border: '1px solid #EEEEF2',
    fontSize: v('--text-sm'),
    lineHeight: 1.75,
    color: v('--color-black'),
    fontFamily: v('--font-mono'),
    maxHeight: '360px',
    overflow: 'auto',
  },
  scheduleCard: {
    flex: 1,
    borderRadius: v('--radius-md'),
    padding: '14px 16px',
    border: '1px solid',
    display: 'flex',
    flexDirection: 'column' as const,
    gap: '4px',
  },
  centerFullHeight: {
    display: 'flex',
    justifyContent: 'center',
    alignItems: 'center',
    minHeight: 'calc(100vh - 64px)',
  },
  // 编辑态调度子卡片
  scheduleEditItem: {
    border: '1px solid #f0f0f0',
    borderRadius: '8px',
    padding: '14px 16px',
    marginBottom: '12px',
    background: '#fff',
    transition: 'all .25s ease',
  },
  // 编辑态"巡检指令"卡片：作为左列最后一张卡片，flex-grow 撑满剩余高度
  instructionCardEdit: {
    background: v('--color-white'),
    borderRadius: v('--radius-lg'),
    padding: '20px 24px',
    boxShadow: v('--shadow-soft'),
    flex: 1,
    display: 'flex',
    flexDirection: 'column' as const,
    minHeight: 0,
  },
  // 编辑态巡检指令 textarea：撑满卡片内剩余空间
  instructionTextareaEdit: {
    flex: 1,
    resize: 'none' as const,
    minHeight: '260px',
  },
};

export default defineComponent({
  name: 'InspectionTaskDetailPage',
  setup() {
    const route = useRoute();
    const router = useRouter();

    const taskId = computed(() => route.params.id as string);

    const task = ref<InspectionTask | null>(null);
    const loading = ref(true);
    const error = ref<'404' | 'error' | null>(null);

    const currentUserMail = ref('');
    const canEditSystemAgent = ref(false);

    const agentOptions = ref<Array<{ label: string; value: string }>>([]);
    const groupOptions = ref<Array<{ id: string; name: string }>>([]);
    const groupsLoading = ref(false);
    const employeeOptions = ref<Array<{ id: string; name: string }>>([]);
    const employeesLoading = ref(false);
    const modelOptions = ref<Array<{ label: string; value: string }>>([]);
    const modelOptionsLoading = ref(false);

    // ── 编辑态 ──
    const editing = ref(false);
    const formData = ref<FormState>({
      instruction: '',
      agentName: 'default',
      model: '',
      notifyGroup: '',
      notifyPersons: [],
      notifyWebhooks: [],
      cron: '0 0 * * * ?',
      enabled: true,
      feishuOutputWikiLink: '',
      operators: [],
      autoAdoptionEnabled: true,
      burstEnabled: false,
      burstIntervalMinutes: 5,
    });
    const formLoading = ref(false);
    const cronInputMode = ref<'preset' | 'manual'>('preset');
    const burstDurationUnit = ref<'min' | 'hour'>('min');
    const burstDurationDisplay = ref<number | null>(30);
    const cronError = ref('');
    const jitterModalVisible = ref(false);
    const jitterModalCallback = ref<((dir?: string) => void) | null>(null);

    const canOperate = (t: InspectionTask) => {
      if (canEditSystemAgent.value) return true;
      if (!currentUserMail.value) return false;
      return (t.operators ?? []).includes(currentUserMail.value);
    };

    const fetchTask = async () => {
      try {
        const taskRes = await InspectionResource.getTask({ taskId: taskId.value });
        const body = taskRes?.data?.body ?? taskRes?.data;
        if (!body?.id) {
          error.value = '404';
          return;
        }
        task.value = {
          id: body.id,
          name: body.name ?? '',
          instruction: body.instruction ?? '',
          agentName: body.agentName ?? '',
          model: body.model ?? '',
          notifyGroup: body.notifyGroup ?? '',
          notifyPersons: Array.isArray(body.notifyPersons) ? body.notifyPersons : [],
          notifyWebhooks: Array.isArray(body.notifyWebhooks) ? body.notifyWebhooks : [],
          cron: body.cron ?? '',
          enabled: body.enabled ?? true,
          feishuOutputWikiLink: body.feishuOutputWikiLink ?? '',
          operators: Array.isArray(body.operators) ? body.operators : [],
          yjobJobId: body.yjobJobId,
          yjobJobUrl: body.yjobJobUrl,
          createdAt: body.createdAt,
          updatedAt: body.updatedAt,
          createdBy: body.createdBy,
          updatedBy: body.updatedBy,
          autoAdoptionEnabled: body.autoAdoptionEnabled ?? true,
          autoAdoptionMeta: body.autoAdoptionMeta ?? undefined,
          burstConfig: body.burstConfig ?? undefined,
          burstState: body.burstState ?? undefined,
        };
      } catch (e: any) {
        const status = e?.response?.status ?? e?.status;
        if (status === 404) {
          error.value = '404';
        } else {
          error.value = 'error';
          message.error('加载任务详情失败');
        }
      }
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

    const fetchAgentOptions = async () => {
      try {
        const res = await ChatResource.listAgents();
        const body = res?.data?.body ?? {};
        const raw = Array.isArray(body.data) ? body.data : [];
        agentOptions.value = raw.map((i: any) => ({
          label: String(i.label || i.agentName || ''),
          value: String(i.agentName || ''),
        }));
        if (agentOptions.value.length > 0 && !agentOptions.value.some((o) => o.value === 'default'))
          agentOptions.value.unshift({ label: 'default', value: 'default' });
      } catch { /* ignore */ }
    };

    const fetchUserAndPermission = async () => {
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
    };

    const loadData = async () => {
      loading.value = true;
      error.value = null;
      await Promise.all([
        fetchTask(),
        fetchGroups(),
        fetchEmployees(),
        fetchModelOptions(),
        fetchAgentOptions(),
        fetchUserAndPermission(),
      ]);
      loading.value = false;
    };

    onMounted(loadData);

    // ── 分享 / 历史 / 返回 ──
    const handleShare = async () => {
      const url = `${window.location.origin}/inspection/tasks/${taskId.value}`;
      try {
        await navigator.clipboard.writeText(url);
        message.success('链接已复制到剪贴板');
      } catch {
        const textArea = document.createElement('textarea');
        textArea.value = url;
        textArea.style.position = 'fixed';
        textArea.style.opacity = '0';
        document.body.appendChild(textArea);
        textArea.select();
        try {
          document.execCommand('copy');
          message.success('链接已复制到剪贴板');
        } catch {
          message.error('复制失败，请手动复制链接');
        }
        document.body.removeChild(textArea);
      }
    };

    const handleHistory = () => {
      router.push({ path: '/inspection/history', query: { taskId: taskId.value } });
    };

    const handleBack = () => {
      router.push('/inspection');
    };

    // ── 就地编辑 ──
    const resetFormFromTask = (t: InspectionTask) => {
      const bc = t.burstConfig;
      formData.value = {
        instruction: t.instruction,
        agentName: t.agentName || 'default',
        model: t.model ?? '',
        notifyGroup: t.notifyGroup,
        notifyPersons: t.notifyPersons ?? [],
        notifyWebhooks: t.notifyWebhooks ?? [],
        cron: t.cron || '0 0 * * * ?',
        enabled: t.enabled,
        feishuOutputWikiLink: t.feishuOutputWikiLink ?? '',
        operators: t.operators ?? [],
        autoAdoptionEnabled: t.autoAdoptionEnabled ?? true,
        burstEnabled: bc?.enabled ?? false,
        burstIntervalMinutes: bc?.intervalMinutes ?? 5,
      };
      cronInputMode.value = CRON_PRESETS.some((p) => p.value === (t.cron || '')) ? 'preset' : 'manual';
      cronError.value = '';
      const dur = bc?.durationMinutes ?? 30;
      if (dur >= 60 && dur % 60 === 0) {
        burstDurationUnit.value = 'hour';
        burstDurationDisplay.value = dur / 60;
      } else {
        burstDurationUnit.value = 'min';
        burstDurationDisplay.value = dur;
      }
    };

    const handleEdit = () => {
      if (!task.value) return;
      resetFormFromTask(task.value);
      editing.value = true;
    };

    const handleCancelEdit = () => {
      editing.value = false;
      cronError.value = '';
    };

    const goToSopHarness = () => {
      Modal.confirm({
        title: '即将跳转到指令优化助手',
        content: '将基于当前指令内容进行优化，或从零开始帮你编写一份高质量巡检指令。请确保已保存当前改动。',
        okText: '继续跳转',
        cancelText: '取消',
        onOk: () => {
          const agentName = formData.value.agentName || '';
          const instruction = formData.value.instruction || '';
          const query: Record<string, string> = {
            from: 'inspection',
            mode: 'inspection',
            taskId: taskId.value,
          };
          if (agentName) query.agentName = agentName;
          if (instruction) {
            try { sessionStorage.setItem('sop_harness_instruction', instruction); } catch { /* quota */ }
          }
          router.push({ path: '/sop-harness', query });
        },
      });
    };

    const doSubmit = async (cronJitterDirection?: string) => {
      if (!task.value) return;
      const fd = formData.value;
      const notifyGroup = (fd.notifyGroup ?? '').trim();
      const notifyPersons = fd.notifyPersons ?? [];
      const notifyWebhooks = (fd.notifyWebhooks ?? []).map((u) => u.trim()).filter(Boolean);
      const cron = (fd.cron ?? '').trim() || '0 0 * * * ?';
      const feishuOutputWikiLink = (fd.feishuOutputWikiLink ?? '').trim();
      const modelTrim = (fd.model ?? '').trim();
      const burstConfig = fd.burstEnabled
        ? {
            enabled: true,
            intervalMinutes: fd.burstIntervalMinutes ?? 5,
            durationMinutes: burstDurationUnit.value === 'hour'
              ? (burstDurationDisplay.value ?? 1) * 60
              : (burstDurationDisplay.value ?? 30),
          }
        : { enabled: false };

      formLoading.value = true;
      try {
        await InspectionResource.updateTask({
          taskId: task.value.id,
          instruction: (fd.instruction ?? '').trim(),
          agentName: fd.agentName,
          model: modelTrim,
          notifyGroup, notifyPersons, notifyWebhooks, cron, enabled: fd.enabled,
          feishuOutputWikiLink: feishuOutputWikiLink || '',
          operators: fd.operators,
          autoAdoptionEnabled: fd.autoAdoptionEnabled,
          burstConfig,
          ...(cronJitterDirection ? { cronJitterDirection } : {}),
        });
        message.success('更新成功');
        editing.value = false;
        await fetchTask();
      } catch (e: any) {
        const errorMsg = e?.response?.data?.status?.detail ?? e?.data?.status?.detail ?? e?.message ?? '操作失败';
        message.error(errorMsg);
      } finally {
        formLoading.value = false;
      }
    };

    const showJitterModal = (onChoice: (dir?: string) => void) => {
      jitterModalCallback.value = onChoice;
      jitterModalVisible.value = true;
    };

    const pickJitter = (dir?: string) => {
      jitterModalVisible.value = false;
      jitterModalCallback.value?.(dir);
      jitterModalCallback.value = null;
    };

    const submitForm = async () => {
      const fd = formData.value;
      const cron = (fd.cron ?? '').trim() || '0 0 * * * ?';

      if (!(fd.instruction ?? '').trim()) { message.warning('请输入巡检指令'); return; }
      if (!fd.agentName) { message.warning('请选择 Agent'); return; }
      if (fd.enabled) {
        const cronStr = (fd.cron ?? '').trim();
        if (!cronStr) { message.warning('请选择或填写执行频次'); return; }
        if (!getNextCronTime(cronStr)) {
          cronError.value = '无法解析该 Cron 表达式，请检查格式';
          return;
        }
      }
      if (fd.burstEnabled) {
        if (fd.burstIntervalMinutes == null || fd.burstIntervalMinutes <= 0) {
          message.warning('请填写持续触发的执行间隔'); return;
        }
        if (burstDurationDisplay.value == null || burstDurationDisplay.value <= 0) {
          message.warning('请填写持续触发的持续时长'); return;
        }
      }

      if (fd.enabled && isOnTheHourCron(cron)) {
        showJitterModal((dir) => doSubmit(dir));
        return;
      }
      await doSubmit();
    };

    const filterOption = (input: string, opt: unknown) => {
      const o = opt as { label?: string; value?: string } | undefined;
      const kw = input.trim().toLowerCase();
      if (!kw) return true;
      return (o?.label ?? '').toLowerCase().includes(kw) || (o?.value ?? '').toLowerCase().includes(kw);
    };
    const groupSelectOptions = () => groupOptions.value.map((g) => ({ label: g.name, value: g.id }));
    const employeeSelectOptions = () => employeeOptions.value.map((e) => ({ label: e.name || e.id, value: e.id }));
    const employeeMailSelectOptions = () => buildEmployeeMailSelectOptions(employeeOptions.value);

    // ────────────────────────────────
    // Renderers
    // ────────────────────────────────
    const renderHero = (t: InspectionTask) => {
      const canEdit = canOperate(t);
      return (
        <div style={S.hero}>
          <div style={{ flex: 1, minWidth: 0 }}>
            <h2 style={S.heroTitle}>{t.name || '未命名任务'}</h2>
            <div style={S.metaRow}>
              <span style={S.metaItem}>
                <span style={S.metaLabel}>状态</span>
                <span style={{
                  display: 'inline-flex', alignItems: 'center', gap: '4px',
                  fontSize: v('--text-xs'), color: v('--color-black'),
                }}>
                  <span style={{
                    width: '6px', height: '6px', borderRadius: '50%',
                    background: t.enabled ? '#34C759' : '#BBBBC0',
                  }} />
                  {t.enabled ? '已启用' : '已暂停'}
                </span>
              </span>
              {t.createdBy && (
                <span style={S.metaItem}>
                  <span style={S.metaLabel}>创建人</span>
                  <span style={S.metaValue}>{t.createdBy}</span>
                </span>
              )}
              {t.createdAt && (
                <span style={S.metaItem}>
                  <span style={S.metaLabel}>创建于</span>
                  <span style={S.metaValue}>{fmtTime(t.createdAt)}</span>
                </span>
              )}
              {editing.value && (
                <span style={{
                  ...S.metaItem, padding: '2px 8px',
                  background: '#E6F4FF', color: '#1677FF',
                  borderRadius: '10px', fontSize: '11px', fontWeight: 500,
                }}>
                  编辑中
                </span>
              )}
            </div>
          </div>
          <div style={{ display: 'flex', gap: '8px', flexShrink: 0, alignItems: 'center' }}>
            {editing.value ? (
              <>
                <Button icon={<CloseOutlined />} onClick={handleCancelEdit} disabled={formLoading.value}>取消</Button>
                <Button
                  type="primary"
                  icon={<CheckOutlined />}
                  loading={formLoading.value}
                  onClick={submitForm}
                >保存</Button>
              </>
            ) : (
              <>
                {canEdit && (
                  <Button icon={<EditOutlined />} onClick={handleEdit}>编辑</Button>
                )}
                <Button icon={<HistoryOutlined />} onClick={handleHistory}>历史</Button>
                <Button icon={<ShareAltOutlined />} onClick={handleShare}>分享</Button>
              </>
            )}
          </div>
        </div>
      );
    };

    // 只读渲染
    const renderReadonly = (t: InspectionTask) => {
      const nextRun = t.enabled ? getNextCronTime(t.cron) : null;
      const cronDesc = t.enabled ? cronToHuman(t.cron) : '';
      const modelLabel = t.model ? modelDisplayLabel(modelOptions.value, t.model) : '默认';

      return (
        <>
          <div style={S.mainGrid}>
            {/* ═══ 第 1 行 · 左：基本信息 + 调度策略 ═══ */}
            <div style={S.subCol}>
              {/* 基本信息 */}
              <div style={S.card}>
                <h3 style={S.cardTitle}>基本信息</h3>
                <div style={{
                  display: 'grid',
                  gridTemplateColumns: 'repeat(2, minmax(0, 1fr))',
                  gap: '14px 20px',
                }}>
                  <div>
                    <div style={S.dLabel}>任务名</div>
                    <div style={S.dVal}>{t.name || '—'}</div>
                  </div>
                  <div>
                    <div style={S.dLabel}>Agent</div>
                    <div style={S.dVal}>
                      {t.agentName
                        ? <Tag color={agentColor(t.agentName)} style={{ margin: 0, fontSize: '11px' }}>{t.agentName}</Tag>
                        : '—'}
                    </div>
                  </div>
                  <div>
                    <div style={S.dLabel}>指定模型</div>
                    <div style={t.model ? S.dVal : S.dMuted}>{modelLabel}</div>
                  </div>
                  <div>
                    <div style={S.dLabel}>自动反馈</div>
                    <div style={S.dVal}>
                      <span style={{ display: 'inline-flex', alignItems: 'center', gap: '6px' }}>
                        <span style={{
                          width: '6px', height: '6px', borderRadius: '50%',
                          background: t.autoAdoptionEnabled === false ? '#faad14' : '#34C759',
                        }} />
                        {t.autoAdoptionEnabled === false ? '已暂停' : '已开启'}
                      </span>
                    </div>
                  </div>
                </div>
              </div>

              {/* 调度策略 */}
              <div style={S.card}>
                <h3 style={S.cardTitle}>调度策略</h3>
                <div style={{ display: 'flex', gap: '12px' }}>
                  <div style={{
                    ...S.scheduleCard,
                    borderColor: t.enabled ? '#d6e4ff' : '#EEEEF2',
                    background: t.enabled ? '#F5F7FF' : '#FAFAFC',
                  }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                      <ClockCircleOutlined style={{
                        fontSize: '14px',
                        color: t.enabled ? v('--color-primary') : v('--color-gray'),
                      }} />
                      <span style={{
                        fontSize: v('--text-sm'), fontWeight: 600,
                        color: t.enabled ? v('--color-primary') : v('--color-gray'),
                      }}>定时巡检</span>
                    </div>
                    {t.enabled ? (
                      <>
                        <Tooltip title={t.cron}>
                          <div style={{ fontSize: v('--text-sm'), color: v('--color-black'), fontWeight: 500 }}>
                            {cronDesc}
                          </div>
                        </Tooltip>
                        {nextRun && (
                          <div style={{ fontSize: v('--text-xs'), color: v('--color-gray') }}>
                            下次执行 · {nextRun.toLocaleString('zh-CN')}
                          </div>
                        )}
                      </>
                    ) : (
                      <div style={{ fontSize: v('--text-sm'), color: v('--color-gray') }}>未启用</div>
                    )}
                  </div>

                  <div style={{
                    ...S.scheduleCard,
                    borderColor: t.burstConfig?.enabled ? (t.burstState?.active ? '#ffe7ba' : '#fff1b8') : '#EEEEF2',
                    background: t.burstConfig?.enabled ? (t.burstState?.active ? '#FFF7E6' : '#FFFBE6') : '#FAFAFC',
                  }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                      <ThunderboltOutlined style={{
                        fontSize: '14px',
                        color: t.burstConfig?.enabled ? '#fa8c16' : v('--color-gray'),
                      }} />
                      <span style={{
                        fontSize: v('--text-sm'), fontWeight: 600,
                        color: t.burstConfig?.enabled ? '#fa8c16' : v('--color-gray'),
                      }}>持续触发</span>
                    </div>
                    {t.burstConfig?.enabled ? (
                      <>
                        <div style={{ fontSize: v('--text-sm'), color: v('--color-black'), fontWeight: 500 }}>
                          每 {t.burstConfig.intervalMinutes} 分钟 · 持续 {
                            (t.burstConfig.durationMinutes ?? 0) >= 60 && (t.burstConfig.durationMinutes ?? 0) % 60 === 0
                              ? `${(t.burstConfig.durationMinutes ?? 0) / 60} 小时`
                              : `${t.burstConfig.durationMinutes} 分钟`
                          }
                        </div>
                        {t.burstState?.active ? (
                          <div style={{ fontSize: v('--text-xs'), color: '#fa8c16' }}>
                            进行中 · 已执行 {t.burstState.executedCount} 次
                            {t.burstState.expiresAt && ` · 到期 ${fmtTime(t.burstState.expiresAt)}`}
                          </div>
                        ) : (
                          <div style={{ fontSize: v('--text-xs'), color: v('--color-gray') }}>待外部触发</div>
                        )}
                      </>
                    ) : (
                      <div style={{ fontSize: v('--text-sm'), color: v('--color-gray') }}>未启用</div>
                    )}
                  </div>
                </div>
              </div>

            </div>

            {/* ═══ 第 1 行 · 右：通知与输出（自动拉伸到 subCol 高度） ═══ */}
            <div style={S.card}>
              <h3 style={S.cardTitle}>通知与输出</h3>
              <div style={{ marginBottom: '12px' }}>
                <div style={S.dLabel}>通知组</div>
                <div style={t.notifyGroup ? S.dVal : S.dMuted}>
                  {t.notifyGroup ? groupName(groupOptions.value, groupsLoading.value, t.notifyGroup) : '—'}
                </div>
              </div>
              <div style={{ marginBottom: '12px' }}>
                <div style={S.dLabel}>通知人</div>
                {(t.notifyPersons ?? []).length === 0
                  ? <div style={S.dMuted}>—</div>
                  : <div style={{ display: 'flex', flexWrap: 'wrap', gap: '4px' }}>
                      {(t.notifyPersons ?? []).map((id) => (
                        <Tag key={id} style={{ margin: 0, fontSize: '11px' }}>
                          {personName(employeeOptions.value, id)}
                        </Tag>
                      ))}
                    </div>
                }
              </div>
              <div style={{ marginBottom: '12px' }}>
                <div style={S.dLabel}>企微机器人 Webhook</div>
                {(t.notifyWebhooks ?? []).length === 0
                  ? <div style={S.dMuted}>—</div>
                  : <div style={{ display: 'flex', flexDirection: 'column', gap: '4px' }}>
                      {(t.notifyWebhooks ?? []).map((url, idx) => (
                        <Tooltip key={idx} title={url}>
                          <Tag style={{
                            margin: 0, fontSize: '11px', maxWidth: '100%',
                            overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
                          }}>{url}</Tag>
                        </Tooltip>
                      ))}
                    </div>
                }
              </div>
              <div>
                <div style={S.dLabel}>飞书报告目录</div>
                {t.feishuOutputWikiLink
                  ? <a
                      href={t.feishuOutputWikiLink}
                      target="_blank"
                      rel="noopener noreferrer"
                      style={{ fontSize: v('--text-sm'), wordBreak: 'break-all' }}
                    >
                      {t.feishuOutputWikiLink} <LinkOutlined style={{ fontSize: '11px' }} />
                    </a>
                  : <div style={S.dMuted}>—</div>
                }
              </div>
            </div>

            {/* ═══ 第 2 行 · 左：巡检指令 ═══ */}
            <div style={S.card}>
              <h3 style={S.cardTitle}>巡检指令</h3>
              <div style={S.instructionBox}>{t.instruction || '（空）'}</div>
            </div>

            {/* ═══ 第 2 行 · 右：可操作成员 ═══ */}
            <div style={S.card}>
              <h3 style={S.cardTitle}>
                <TeamOutlined style={{ fontSize: '14px', color: v('--color-gray') }} />
                可操作成员
              </h3>
              {(t.operators ?? []).length === 0
                ? <div style={S.dMuted}>—</div>
                : <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px' }}>
                    {(t.operators ?? []).map((mail) => (
                      <Tag key={mail} style={{ margin: 0, fontSize: '11px', padding: '2px 8px' }}>
                        {employeeLabelByMail(employeeOptions.value, mail)}
                      </Tag>
                    ))}
                  </div>
              }
              <div style={{ marginTop: '12px', paddingTop: '12px', borderTop: `1px solid ${v('--color-border')}` }}>
                <div style={S.dLabel}>说明</div>
                <div style={{ ...S.dMuted, fontSize: v('--text-xs') }}>
                  列表中的成员可以编辑、操作此任务。系统管理员默认拥有全部权限。
                </div>
              </div>
            </div>
          </div>

          {/* 系统信息（跨两列） */}
          <div style={S.card}>
            <h3 style={S.cardTitle}>系统信息</h3>
            <div style={{
              display: 'grid',
              gridTemplateColumns: 'repeat(4, minmax(0, 1fr))',
              gap: '16px',
            }}>
              <div>
                <div style={S.dLabel}>巡检 Job</div>
                <div style={S.dVal}>
                  {t.yjobJobUrl ? (
                    <a href={t.yjobJobUrl} target="_blank" rel="noopener noreferrer" style={{ fontSize: v('--text-sm') }}>
                      Job #{t.yjobJobId} <LinkOutlined style={{ fontSize: '11px' }} />
                    </a>
                  ) : t.yjobJobId != null ? `Job #${t.yjobJobId}` : '—'}
                </div>
              </div>
              <div>
                <div style={S.dLabel}>最近更新人</div>
                <div style={S.dVal}>{t.updatedBy || '—'}</div>
              </div>
              <div>
                <div style={S.dLabel}>创建时间</div>
                <div style={{ ...S.dVal, fontVariantNumeric: 'tabular-nums' }}>{fmtTime(t.createdAt)}</div>
              </div>
              <div>
                <div style={S.dLabel}>更新时间</div>
                <div style={{ ...S.dVal, fontVariantNumeric: 'tabular-nums' }}>{fmtTime(t.updatedAt)}</div>
              </div>
            </div>
          </div>
        </>
      );
    };

    // 编辑渲染
    const renderEditing = () => {
      const fd = formData.value;
      return (
        <>
          <div style={S.mainGrid}>
            {/* ═══ 左列：基本信息 + 调度策略 ═══ */}
            <div style={S.subCol}>
            {/* 基本信息 */}
            <div style={S.card}>
              <h3 style={S.cardTitle}>基本信息</h3>
              <Form layout="vertical">
                <Row gutter={16}>
                  <Col span={12}>
                    <Form.Item label="任务名" style={{ marginBottom: '12px' }}>
                      <Input
                        value={task.value?.name ?? ''}
                        disabled
                        style={{ color: 'rgba(0,0,0,0.85)', backgroundColor: '#fff', cursor: 'default' }}
                      />
                    </Form.Item>
                  </Col>
                  <Col span={12}>
                    <Form.Item label="Agent" required style={{ marginBottom: '12px' }}>
                      <Select
                        v-model:value={fd.agentName}
                        options={agentOptions.value}
                        placeholder="选择 Agent"
                        showSearch
                        optionFilterProp="label"
                        filterOption={filterOption}
                      />
                    </Form.Item>
                  </Col>
                </Row>
                <Row gutter={16}>
                  <Col span={12}>
                    <Form.Item label="指定模型" style={{ marginBottom: '4px' }}>
                      <Select
                        v-model:value={fd.model}
                        options={modelOptions.value}
                        placeholder="默认（服务端配置）"
                        allowClear
                        loading={modelOptionsLoading.value}
                        showSearch
                        optionFilterProp="label"
                        filterOption={filterOption}
                      />
                      <div style={{ fontSize: '11px', color: 'rgba(0,0,0,0.35)', marginTop: '2px' }}>
                        选填，不选则使用服务端默认模型
                      </div>
                    </Form.Item>
                  </Col>
                  <Col span={12}>
                    <Form.Item label="自动反馈" style={{ marginBottom: '4px' }}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                        <Switch
                          checked={fd.autoAdoptionEnabled}
                          onChange={(val: any) => { fd.autoAdoptionEnabled = !!val; }}
                          size="small"
                        />
                        <span style={{ fontSize: '12px', color: fd.autoAdoptionEnabled ? 'rgba(0,0,0,0.65)' : 'rgba(0,0,0,0.35)' }}>
                          {fd.autoAdoptionEnabled ? '已开启' : '已关闭'}
                        </span>
                      </div>
                      <div style={{ fontSize: '11px', color: 'rgba(0,0,0,0.35)', marginTop: '2px' }}>
                        连续执行劣化时将自动关闭
                      </div>
                    </Form.Item>
                  </Col>
                </Row>
              </Form>
            </div>

            {/* 调度策略 */}
            <div style={S.card}>
              <h3 style={S.cardTitle}>调度策略</h3>

              {/* 定时巡检 */}
              <div style={{
                ...S.scheduleEditItem,
                borderLeft: fd.enabled ? '3px solid #1677ff' : '3px solid #d9d9d9',
              }}>
                <div style={{
                  display: 'flex', alignItems: 'center', justifyContent: 'space-between',
                  marginBottom: fd.enabled ? '14px' : '0',
                }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                    <div style={{
                      width: '32px', height: '32px', borderRadius: '8px',
                      display: 'flex', alignItems: 'center', justifyContent: 'center',
                      background: fd.enabled ? 'rgba(22,119,255,0.08)' : 'rgba(0,0,0,0.04)',
                    }}>
                      <ClockCircleOutlined style={{
                        fontSize: '16px',
                        color: fd.enabled ? '#1677ff' : 'rgba(0,0,0,0.25)',
                      }} />
                    </div>
                    <div>
                      <div style={{ fontSize: '13px', fontWeight: 600, color: 'rgba(0,0,0,0.85)', lineHeight: '1.4' }}>定时巡检</div>
                      <div style={{ fontSize: '11px', color: 'rgba(0,0,0,0.4)', lineHeight: '1.4' }}>按 Cron 表达式周期性自动执行</div>
                    </div>
                  </div>
                  <Switch
                    checked={fd.enabled}
                    onChange={(val: any) => { fd.enabled = !!val; }}
                    size="small"
                  />
                </div>
                {fd.enabled && (
                  <div style={{ borderTop: '1px solid #f5f5f5', paddingTop: '12px' }}>
                    <div style={{
                      display: 'flex', alignItems: 'center', justifyContent: 'space-between',
                      marginBottom: '6px', fontSize: '12px', color: 'rgba(0,0,0,0.55)', fontWeight: 500,
                    }}>
                      <span>执行频次<span style={{ color: '#ff4d4f', marginLeft: '4px' }}>*</span></span>
                      <a
                        style={{ fontSize: '12px', fontWeight: 400 }}
                        onClick={(e: Event) => {
                          e.preventDefault();
                          cronInputMode.value = cronInputMode.value === 'preset' ? 'manual' : 'preset';
                        }}
                      >{cronInputMode.value === 'preset' ? '自定义 Cron' : '选择预设'}</a>
                    </div>
                    {cronInputMode.value === 'preset' ? (
                      <Select
                        value={fd.cron}
                        onChange={(val: any) => { fd.cron = val; }}
                        placeholder="选择执行频次"
                        showSearch
                        optionFilterProp="label"
                        style={{ width: '100%' }}
                      >
                        {CRON_PRESETS.map((p) => (
                          <Select.Option key={p.value} value={p.value} label={p.label}>
                            <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                              <span>{p.label}</span>
                              <span style={{ color: 'rgba(0,0,0,0.35)', fontSize: '12px' }}>{p.value}</span>
                            </div>
                          </Select.Option>
                        ))}
                      </Select>
                    ) : (
                      <Input
                        v-model:value={fd.cron}
                        placeholder="秒 分 时 日 月 周 [年]，如 0 0 9 ? * MON-FRI"
                        status={cronError.value ? 'error' : undefined}
                        onBlur={() => {
                          const val = (fd.cron ?? '').trim();
                          cronError.value = (val && !getNextCronTime(val)) ? '无法解析该 Cron 表达式，请检查格式' : '';
                        }}
                        onFocus={() => { cronError.value = ''; }}
                      />
                    )}
                    {cronError.value
                      ? <div style={{ marginTop: '4px', fontSize: '11px', color: '#ff4d4f', lineHeight: '1.6' }}>{cronError.value}</div>
                      : (() => {
                          const desc = cronToHuman(fd.cron);
                          const next = getNextCronTime(fd.cron);
                          const hasDesc = desc && desc !== fd.cron && desc !== '—';
                          if (!hasDesc && !next) return null;
                          return (
                            <div style={{ marginTop: '4px', fontSize: '11px', color: 'rgba(0,0,0,0.45)', lineHeight: '1.6' }}>
                              {hasDesc && <span>{desc}</span>}
                              {hasDesc && next && <span style={{ margin: '0 4px' }}>·</span>}
                              {next && <span>下次执行：{next.toLocaleString('zh-CN')}</span>}
                            </div>
                          );
                        })()
                    }
                  </div>
                )}
              </div>

              {/* 持续触发 */}
              <div style={{
                ...S.scheduleEditItem,
                borderLeft: fd.burstEnabled ? '3px solid #fa8c16' : '3px solid #d9d9d9',
                marginBottom: 0,
              }}>
                <div style={{
                  display: 'flex', alignItems: 'center', justifyContent: 'space-between',
                  marginBottom: fd.burstEnabled ? '14px' : '0',
                }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                    <div style={{
                      width: '32px', height: '32px', borderRadius: '8px',
                      display: 'flex', alignItems: 'center', justifyContent: 'center',
                      background: fd.burstEnabled ? 'rgba(250,140,22,0.08)' : 'rgba(0,0,0,0.04)',
                    }}>
                      <ThunderboltOutlined style={{
                        fontSize: '16px',
                        color: fd.burstEnabled ? '#fa8c16' : 'rgba(0,0,0,0.25)',
                      }} />
                    </div>
                    <div>
                      <div style={{ fontSize: '13px', fontWeight: 600, color: 'rgba(0,0,0,0.85)', lineHeight: '1.4' }}>持续触发</div>
                      <div style={{ fontSize: '11px', color: 'rgba(0,0,0,0.4)', lineHeight: '1.4' }}>外部事件触发后按固定间隔密集执行</div>
                    </div>
                  </div>
                  <Switch
                    checked={fd.burstEnabled}
                    onChange={(val: any) => { fd.burstEnabled = !!val; }}
                    size="small"
                  />
                </div>
                {fd.burstEnabled && (
                  <div style={{ borderTop: '1px solid #f5f5f5', paddingTop: '12px' }}>
                    <Row gutter={12}>
                      <Col span={12}>
                        <div style={{ fontSize: '12px', color: 'rgba(0,0,0,0.55)', marginBottom: '6px', fontWeight: 500 }}>执行间隔</div>
                        <InputNumber
                          value={fd.burstIntervalMinutes ?? undefined}
                          onChange={(val: any) => { fd.burstIntervalMinutes = val; }}
                          min={1}
                          max={1440}
                          style={{ width: '100%' }}
                          addonAfter="分钟"
                          placeholder="5"
                        />
                      </Col>
                      <Col span={12}>
                        <div style={{ fontSize: '12px', color: 'rgba(0,0,0,0.55)', marginBottom: '6px', fontWeight: 500 }}>持续时长</div>
                        <InputNumber
                          value={burstDurationDisplay.value ?? undefined}
                          onChange={(val: any) => { burstDurationDisplay.value = val; }}
                          min={1}
                          style={{ width: '100%' }}
                          addonAfter={
                            <Select
                              value={burstDurationUnit.value}
                              onChange={(val: any) => {
                                const oldUnit = burstDurationUnit.value;
                                burstDurationUnit.value = val;
                                const cur = burstDurationDisplay.value ?? 30;
                                if (oldUnit === 'min' && val === 'hour') {
                                  burstDurationDisplay.value = Math.max(1, Math.round(cur / 60));
                                } else if (oldUnit === 'hour' && val === 'min') {
                                  burstDurationDisplay.value = cur * 60;
                                }
                              }}
                              style={{ width: '76px' }}
                              bordered={false}
                            >
                              <Select.Option value="min">分钟</Select.Option>
                              <Select.Option value="hour">小时</Select.Option>
                            </Select>
                          }
                          placeholder="30"
                        />
                      </Col>
                    </Row>
                  </div>
                )}
              </div>
            </div>

            {/* 巡检指令（左列底部，flex 撑满剩余高度以对齐右列） */}
            <div style={S.instructionCardEdit}>
              <div style={{
                display: 'flex', alignItems: 'center', justifyContent: 'space-between',
                marginBottom: '12px',
              }}>
                <h3 style={{ ...S.cardTitle, margin: 0 }}>
                  巡检指令<span style={{ color: '#ff4d4f', marginLeft: '4px' }}>*</span>
                </h3>
                <Button
                  type="link"
                  size="small"
                  icon={<ToolOutlined />}
                  onClick={goToSopHarness}
                  style={{ padding: '0 4px', fontSize: '12px', height: 'auto' }}
                >指令优化</Button>
              </div>
              <Input.TextArea
                v-model:value={fd.instruction}
                placeholder="请输入巡检指令"
                autoSize={false}
                showCount
                style={S.instructionTextareaEdit}
              />
            </div>
          </div>

          {/* ═══ 右列：通知与输出 + 可操作成员 ═══ */}
          <div style={S.subCol}>
            <div style={S.card}>
              <h3 style={S.cardTitle}>通知与输出</h3>
              <Form layout="vertical">
                <Form.Item label="通知组" style={{ marginBottom: '12px' }}>
                  <Select
                    v-model:value={fd.notifyGroup}
                    placeholder="选填"
                    allowClear
                    showSearch
                    optionFilterProp="label"
                    filterOption={filterOption}
                    loading={groupsLoading.value}
                    options={groupSelectOptions()}
                  />
                </Form.Item>
                <Form.Item label="通知人" style={{ marginBottom: '12px' }}>
                  <Select
                    v-model:value={fd.notifyPersons}
                    mode="multiple"
                    placeholder="选填，可多选"
                    allowClear
                    showSearch
                    optionFilterProp="label"
                    filterOption={filterOption}
                    loading={employeesLoading.value}
                    options={employeeSelectOptions()}
                    maxTagCount={3}
                    maxTagPlaceholder={(omitted: any) => `+${omitted.length}`}
                  />
                </Form.Item>
                <Form.Item label="企微机器人 Webhook" style={{ marginBottom: '12px' }}>
                  <Select
                    v-model:value={fd.notifyWebhooks}
                    mode="tags"
                    placeholder="粘贴 webhook URL 后回车"
                    allowClear
                    tokenSeparators={['\n', ' ']}
                    open={false}
                    maxTagCount={3}
                    maxTagPlaceholder={(omitted: any) => `+${omitted.length}`}
                  />
                  <div style={{ fontSize: '11px', color: 'rgba(0,0,0,0.35)', marginTop: '2px' }}>
                    粘贴企微机器人 webhook URL 后按回车添加，支持多个
                  </div>
                </Form.Item>
                <Form.Item label="飞书报告目录" style={{ marginBottom: 0 }}>
                  <Input
                    v-model:value={fd.feishuOutputWikiLink}
                    placeholder="选填，填写飞书 wiki 目录链接"
                    allowClear
                  />
                  <div style={{ fontSize: '11px', color: 'rgba(0,0,0,0.35)', marginTop: '2px' }}>
                    巡检完成后将在此目录下生成报告文档
                  </div>
                </Form.Item>
              </Form>
            </div>

            <div style={S.card}>
              <h3 style={S.cardTitle}>
                <TeamOutlined style={{ fontSize: '14px', color: v('--color-gray') }} />
                可操作成员
              </h3>
              <Select
                v-model:value={fd.operators}
                mode="multiple"
                placeholder="搜索并选择成员"
                allowClear
                showSearch
                optionFilterProp="label"
                filterOption={filterEmployeeSelectOption}
                loading={employeesLoading.value}
                options={employeeMailSelectOptions()}
                maxTagCount={5}
                maxTagPlaceholder={(omitted: any) => `+${omitted.length}`}
                style={{ width: '100%' }}
              />
              <div style={{ fontSize: '11px', color: 'rgba(0,0,0,0.35)', marginTop: '6px' }}>
                只有列表中的成员可以编辑、操作此任务
              </div>
            </div>
          </div>
        </div>

      </>
      );
    };

    return () => {
      if (loading.value) {
        return (
          <div style={S.centerFullHeight}>
            <Spin size="large" />
          </div>
        );
      }

      if (error.value === '404') {
        return (
          <div style={S.centerFullHeight}>
            <Result
              status="404"
              title="任务不存在"
              subTitle="该巡检任务不存在或已被删除"
              v-slots={{
                extra: () => (
                  <Button type="primary" onClick={handleBack}>返回列表</Button>
                ),
              }}
            />
          </div>
        );
      }

      if (error.value === 'error') {
        return (
          <div style={S.centerFullHeight}>
            <Result
              status="error"
              title="加载失败"
              subTitle="加载任务详情时出现错误，请重试"
              v-slots={{
                extra: () => (
                  <Button type="primary" onClick={loadData}>重试</Button>
                ),
              }}
            />
          </div>
        );
      }

      if (!task.value) return null;

      const t = task.value;

      return (
        <div style={S.page}>
          <div style={S.content}>
            <div style={S.breadcrumb}>
              <Button
                type="text"
                icon={<ArrowLeftOutlined />}
                onClick={handleBack}
                style={{ paddingLeft: 0, color: v('--color-gray') }}
              >返回巡检列表</Button>
            </div>

            {renderHero(t)}

            {editing.value ? renderEditing() : renderReadonly(t)}
          </div>

          {/* ── Cron Jitter Modal ── */}
          <Modal
            open={jitterModalVisible.value}
            onCancel={() => { jitterModalVisible.value = false; jitterModalCallback.value = null; }}
            footer={null}
            width={420}
            centered
            closable={true}
            maskClosable={false}
            keyboard={false}
            bodyStyle={{ padding: 0 }}
            destroyOnClose
          >
            <div style={{ padding: '28px 28px 20px' }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: '12px', marginBottom: '16px' }}>
                <div style={{
                  width: '40px', height: '40px', borderRadius: '10px', flexShrink: 0,
                  display: 'flex', alignItems: 'center', justifyContent: 'center',
                  background: 'linear-gradient(135deg, #e0e7ff 0%, #dbeafe 100%)',
                }}>
                  <ClockCircleOutlined style={{ fontSize: '18px', color: '#4f46e5' }} />
                </div>
                <div>
                  <div style={{ fontSize: '15px', fontWeight: 600, color: 'rgba(0,0,0,0.88)', lineHeight: '1.4' }}>
                    建议打散执行时间
                  </div>
                  <div style={{ fontSize: '12px', color: 'rgba(0,0,0,0.45)', lineHeight: '1.4', marginTop: '2px' }}>
                    避免整点尖峰，随机偏移 1~10 分钟
                  </div>
                </div>
              </div>

              <div style={{
                fontSize: '13px', color: 'rgba(0,0,0,0.55)', lineHeight: '1.7',
                padding: '10px 14px', background: '#f8fafc', borderRadius: '8px', marginBottom: '20px',
              }}>
                当前为整点执行，多个任务同时触发会产生大量并发 LLM 请求，可能导致排队或限流。
                建议选择一个方向随机打散。
              </div>

              <div style={{ display: 'flex', gap: '10px', marginBottom: '20px' }}>
                {(['before', 'after'] as const).map((dir) => {
                  const isBefore = dir === 'before';
                  return (
                    <div
                      key={dir}
                      style={{
                        flex: 1, padding: '14px 12px', borderRadius: '10px', cursor: 'pointer',
                        border: '1.5px solid #e5e7eb', transition: 'all .2s ease',
                        textAlign: 'center', userSelect: 'none',
                      }}
                      onMouseenter={(e: any) => {
                        e.currentTarget.style.borderColor = '#818cf8';
                        e.currentTarget.style.background = '#f5f3ff';
                        e.currentTarget.style.transform = 'translateY(-1px)';
                        e.currentTarget.style.boxShadow = '0 2px 8px rgba(99,102,241,0.12)';
                      }}
                      onMouseleave={(e: any) => {
                        e.currentTarget.style.borderColor = '#e5e7eb';
                        e.currentTarget.style.background = 'transparent';
                        e.currentTarget.style.transform = 'none';
                        e.currentTarget.style.boxShadow = 'none';
                      }}
                      onClick={() => pickJitter(dir)}
                    >
                      <div style={{ fontSize: '14px', fontWeight: 600, color: 'rgba(0,0,0,0.85)' }}>
                        {isBefore ? '⏪ 提前' : '⏩ 延后'}
                      </div>
                    </div>
                  );
                })}
              </div>

              <div style={{ textAlign: 'center', paddingTop: '4px', borderTop: '1px solid #f3f4f6' }}>
                <a
                  style={{ fontSize: '12px', color: 'rgba(0,0,0,0.2)', transition: 'color .15s' }}
                  onMouseenter={(e: any) => { e.currentTarget.style.color = 'rgba(0,0,0,0.35)'; }}
                  onMouseleave={(e: any) => { e.currentTarget.style.color = 'rgba(0,0,0,0.2)'; }}
                  onClick={() => pickJitter(undefined)}
                >坚持保持整点</a>
              </div>
            </div>
          </Modal>
        </div>
      );
    };
  },
});
