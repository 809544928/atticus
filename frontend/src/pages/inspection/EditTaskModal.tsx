/**
 * 巡检任务编辑弹窗（可复用）。
 *
 * 从 `index.tsx` 抽出以便列表页与详情页都能就地编辑。
 * 组件自持表单状态、cron 校验、整点建议提示、SOP 指令优化跳转。
 *
 * 外部只需提供 options 数据（agents / groups / employees / models）和当前的
 * `mode` + `task`，并在 `success` 时刷新自身列表 / 详情。
 */
import {
  ClockCircleOutlined,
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
  Row,
  Select,
  Switch,
} from 'ant-design-vue';
import { defineComponent, ref, watch } from 'vue';
import type { PropType } from 'vue';
import { useRouter } from 'vue-router';

import InspectionResource from '@/resources/inspection';
import { buildEmployeeMailSelectOptions, filterEmployeeSelectOption } from '@/utils/employee-cache';

import {
  CRON_PRESETS,
  cronToHuman,
  getNextCronTime,
  isOnTheHourCron,
} from './shared';
import type { InspectionTask } from './shared';

interface FormState {
  name: string;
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

const defaultFormState = (agent: string): FormState => ({
  name: '',
  instruction: '',
  agentName: agent,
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

export default defineComponent({
  name: 'EditTaskModal',
  props: {
    open: { type: Boolean, required: true },
    mode: { type: String as PropType<'create' | 'edit'>, required: true },
    task: { type: Object as PropType<InspectionTask | null>, default: null },
    agentOptions: {
      type: Array as PropType<Array<{ label: string; value: string }>>,
      default: () => [],
    },
    groupOptions: {
      type: Array as PropType<Array<{ id: string; name: string }>>,
      default: () => [],
    },
    groupsLoading: { type: Boolean, default: false },
    employeeOptions: {
      type: Array as PropType<Array<{ id: string; name: string }>>,
      default: () => [],
    },
    employeesLoading: { type: Boolean, default: false },
    modelOptions: {
      type: Array as PropType<Array<{ label: string; value: string }>>,
      default: () => [],
    },
    modelOptionsLoading: { type: Boolean, default: false },
  },
  emits: ['update:open', 'success'],
  setup(props, { emit }) {
    const router = useRouter();

    const formData = ref<FormState>(defaultFormState('default'));
    const formLoading = ref(false);
    const editingId = ref<string | null>(null);
    const cronInputMode = ref<'preset' | 'manual'>('preset');
    const burstDurationUnit = ref<'min' | 'hour'>('min');
    const burstDurationDisplay = ref<number | null>(30);
    const cronError = ref('');

    const jitterModalVisible = ref(false);
    const jitterModalCallback = ref<((dir?: string) => void) | null>(null);

    // 每次打开 Modal 时基于 mode/task 重新初始化表单
    watch(
      () => props.open,
      (visible) => {
        if (!visible) return;
        if (props.mode === 'create') {
          formData.value = defaultFormState(props.agentOptions[0]?.value ?? 'default');
          cronInputMode.value = 'preset';
          burstDurationUnit.value = 'min';
          burstDurationDisplay.value = 30;
          cronError.value = '';
          editingId.value = null;
          return;
        }
        const t = props.task;
        if (!t) return;
        const bc = t.burstConfig;
        formData.value = {
          name: t.name,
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
        cronInputMode.value = CRON_PRESETS.some((p) => p.value === t.cron) ? 'preset' : 'manual';
        cronError.value = '';
        const dur = bc?.durationMinutes ?? 30;
        if (dur >= 60 && dur % 60 === 0) {
          burstDurationUnit.value = 'hour';
          burstDurationDisplay.value = dur / 60;
        } else {
          burstDurationUnit.value = 'min';
          burstDurationDisplay.value = dur;
        }
        editingId.value = t.id;
      },
      { immediate: true },
    );

    const close = () => emit('update:open', false);

    const filterOption = (input: string, opt: unknown) => {
      const o = opt as { label?: string; value?: string } | undefined;
      const kw = input.trim().toLowerCase();
      if (!kw) return true;
      return (o?.label ?? '').toLowerCase().includes(kw) || (o?.value ?? '').toLowerCase().includes(kw);
    };

    const groupSelectOptions = () => props.groupOptions.map((g) => ({ label: g.name, value: g.id }));
    const employeeSelectOptions = () => props.employeeOptions.map((e) => ({ label: e.name || e.id, value: e.id }));
    const employeeMailSelectOptions = () => buildEmployeeMailSelectOptions(props.employeeOptions);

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
          };
          if (agentName) query.agentName = agentName;
          if (props.mode === 'edit' && editingId.value) {
            query.taskId = editingId.value;
          }
          if (instruction) {
            try { sessionStorage.setItem('sop_harness_instruction', instruction); } catch { /* quota */ }
          }
          router.push({ path: '/sop-harness', query });
        },
      });
    };

    const doSubmitForm = async (cronJitterDirection?: string) => {
      const fd = formData.value;
      const name = (fd.name ?? '').trim();
      const notifyGroup = (fd.notifyGroup ?? '').trim();
      const notifyPersons = fd.notifyPersons ?? [];
      const notifyWebhooks = (fd.notifyWebhooks ?? []).map((u) => u.trim()).filter(Boolean);
      const cron = (fd.cron ?? '').trim() || '0 0 * * * ?';

      formLoading.value = true;
      try {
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
        if (props.mode === 'create') {
          await InspectionResource.createTask({
            name, instruction: (fd.instruction ?? '').trim(),
            agentName: fd.agentName,
            ...(modelTrim ? { model: modelTrim } : {}),
            notifyGroup, notifyPersons, notifyWebhooks, cron, enabled: fd.enabled,
            feishuOutputWikiLink: feishuOutputWikiLink || undefined,
            operators: fd.operators,
            burstConfig,
            ...(cronJitterDirection ? { cronJitterDirection } : {}),
          });
          message.success('创建成功');
        } else if (editingId.value) {
          await InspectionResource.updateTask({
            taskId: editingId.value,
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
        }
        emit('success');
        close();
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
      const name = (fd.name ?? '').trim();
      const cron = (fd.cron ?? '').trim() || '0 0 * * * ?';

      if (!name) { message.warning('请输入任务名'); return; }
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
          message.warning('请填写持续触发的执行间隔');
          return;
        }
        if (burstDurationDisplay.value == null || burstDurationDisplay.value <= 0) {
          message.warning('请填写持续触发的持续时长');
          return;
        }
      }

      if (fd.enabled && isOnTheHourCron(cron)) {
        showJitterModal((dir) => doSubmitForm(dir));
        return;
      }

      await doSubmitForm();
    };

    return () => (
      <>
        <Modal
          title={props.mode === 'create' ? '新建巡检任务' : '编辑巡检任务'}
          open={props.open}
          onCancel={close}
          confirmLoading={formLoading.value}
          width={720}
          destroyOnClose
        >
          {{
            default: () => (
              <Form layout="vertical" style={{ marginTop: '4px' }}>

                {/* ════════ 基本信息 ════════ */}
                <div style={{ background: '#fcfcfd', border: '1px solid #f0f0f0', borderRadius: '8px', padding: '16px 16px 4px', marginBottom: '16px' }}>
                  <div style={{ fontSize: '13px', fontWeight: 600, color: 'rgba(0,0,0,0.85)', marginBottom: '12px' }}>基本信息</div>
                  <Row gutter={16}>
                    <Col span={12}>
                      <Form.Item label="任务名" required style={{ marginBottom: '12px' }}>
                        <Input
                          v-model:value={formData.value.name}
                          placeholder="请输入任务名"
                          disabled={props.mode === 'edit'}
                          style={props.mode === 'edit' ? { color: 'rgba(0,0,0,0.85)', backgroundColor: '#fff', cursor: 'default' } : undefined}
                        />
                      </Form.Item>
                    </Col>
                    <Col span={12}>
                      <Form.Item label="Agent" required style={{ marginBottom: '12px' }}>
                        <Select
                          v-model:value={formData.value.agentName}
                          options={props.agentOptions}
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
                      <Form.Item label="指定模型" style={{ marginBottom: '12px' }}>
                        <Select
                          v-model:value={formData.value.model}
                          options={props.modelOptions}
                          placeholder="默认（服务端配置）"
                          allowClear
                          loading={props.modelOptionsLoading}
                          showSearch
                          optionFilterProp="label"
                          filterOption={filterOption}
                        />
                        <div style={{ fontSize: '11px', color: 'rgba(0,0,0,0.35)', marginTop: '2px' }}>选填，不选则使用服务端默认模型</div>
                      </Form.Item>
                    </Col>
                    <Col span={12}>
                      <Form.Item label="自动反馈" style={{ marginBottom: '12px' }}>
                        <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                          <Switch
                            checked={formData.value.autoAdoptionEnabled}
                            onChange={(v: any) => { formData.value.autoAdoptionEnabled = !!v; }}
                            size="small"
                          />
                          <span style={{ fontSize: '12px', color: formData.value.autoAdoptionEnabled ? 'rgba(0,0,0,0.65)' : 'rgba(0,0,0,0.35)' }}>
                            {formData.value.autoAdoptionEnabled ? '已开启' : '已关闭'}
                          </span>
                        </div>
                        <div style={{ fontSize: '11px', color: 'rgba(0,0,0,0.35)', marginTop: '2px' }}>连续执行劣化时将自动关闭</div>
                      </Form.Item>
                    </Col>
                  </Row>
                  <Form.Item
                    required
                    style={{ marginBottom: '12px' }}
                    v-slots={{
                      label: () => (
                        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', width: '100%' }}>
                          <span>巡检指令</span>
                          <Button
                            type="link"
                            size="small"
                            icon={<ToolOutlined />}
                            onClick={goToSopHarness}
                            style={{ padding: '0 4px', fontSize: '12px', height: 'auto' }}
                          >
                            指令优化
                          </Button>
                        </div>
                      ),
                    }}
                  >
                    <Input.TextArea
                      v-model:value={formData.value.instruction}
                      placeholder="请输入巡检指令"
                      rows={4}
                      showCount
                    />
                  </Form.Item>
                </div>

                {/* ════════ 通知与输出 ════════ */}
                <div style={{ background: '#fcfcfd', border: '1px solid #f0f0f0', borderRadius: '8px', padding: '16px 16px 4px', marginBottom: '16px' }}>
                  <div style={{ fontSize: '13px', fontWeight: 600, color: 'rgba(0,0,0,0.85)', marginBottom: '12px' }}>通知与输出</div>
                  <Row gutter={16}>
                    <Col span={12}>
                      <Form.Item label="通知组" style={{ marginBottom: '12px' }}>
                        <Select
                          v-model:value={formData.value.notifyGroup}
                          placeholder="选填"
                          allowClear
                          showSearch
                          optionFilterProp="label"
                          filterOption={filterOption}
                          loading={props.groupsLoading}
                          options={groupSelectOptions()}
                        />
                      </Form.Item>
                    </Col>
                    <Col span={12}>
                      <Form.Item label="通知人" style={{ marginBottom: '12px' }}>
                        <Select
                          v-model:value={formData.value.notifyPersons}
                          mode="multiple"
                          placeholder="选填，可多选"
                          allowClear
                          showSearch
                          optionFilterProp="label"
                          filterOption={filterOption}
                          loading={props.employeesLoading}
                          options={employeeSelectOptions()}
                          maxTagCount={3}
                          maxTagPlaceholder={(omitted: any) => `+${omitted.length}`}
                        />
                      </Form.Item>
                    </Col>
                  </Row>
                  <Form.Item label="企微机器人 Webhook" style={{ marginBottom: '12px' }}>
                    <Select
                      v-model:value={formData.value.notifyWebhooks}
                      mode="tags"
                      placeholder="选填，粘贴 webhook URL 后回车"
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
                  <Form.Item label="飞书报告目录" style={{ marginBottom: '12px' }}>
                    <Input
                      v-model:value={formData.value.feishuOutputWikiLink}
                      placeholder="选填，填写飞书 wiki 目录链接"
                      allowClear
                    />
                    <div style={{ fontSize: '11px', color: 'rgba(0,0,0,0.35)', marginTop: '2px' }}>巡检完成后将在此目录下生成报告文档</div>
                  </Form.Item>
                </div>

                {/* ════════ 可操作成员 ════════ */}
                <div style={{ background: '#fcfcfd', border: '1px solid #f0f0f0', borderRadius: '8px', padding: '16px 16px 4px', marginBottom: '16px' }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: '4px', fontSize: '13px', fontWeight: 600, color: 'rgba(0,0,0,0.85)', marginBottom: '12px' }}>
                    <TeamOutlined />可操作成员
                  </div>
                  <Form.Item style={{ marginBottom: '12px' }}>
                    <Select
                      v-model:value={formData.value.operators}
                      mode="multiple"
                      placeholder="搜索并选择成员"
                      allowClear
                      showSearch
                      optionFilterProp="label"
                      filterOption={filterEmployeeSelectOption}
                      loading={props.employeesLoading}
                      options={employeeMailSelectOptions()}
                      maxTagCount={5}
                      maxTagPlaceholder={(omitted: any) => `+${omitted.length}`}
                      style={{ width: '100%' }}
                    />
                    <div style={{ fontSize: '11px', color: 'rgba(0,0,0,0.35)', marginTop: '2px' }}>只有列表中的成员可以编辑、操作此任务</div>
                  </Form.Item>
                </div>

                {/* ════════ 调度策略 ════════ */}
                <div style={{ fontSize: '13px', fontWeight: 600, color: 'rgba(0,0,0,0.85)', marginBottom: '12px' }}>调度策略</div>

                {/* ── 定时巡检 ── */}
                <div style={{
                  border: '1px solid #f0f0f0',
                  borderLeft: formData.value.enabled ? '3px solid #1677ff' : '3px solid #d9d9d9',
                  borderRadius: '8px',
                  padding: '14px 16px',
                  marginBottom: '12px',
                  background: '#fff',
                  transition: 'all .25s ease',
                }}>
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: formData.value.enabled ? '14px' : '0' }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                      <div style={{
                        width: '32px', height: '32px', borderRadius: '8px', display: 'flex', alignItems: 'center', justifyContent: 'center',
                        background: formData.value.enabled ? 'rgba(22,119,255,0.08)' : 'rgba(0,0,0,0.04)',
                        transition: 'background .25s',
                      }}>
                        <ClockCircleOutlined style={{ fontSize: '16px', color: formData.value.enabled ? '#1677ff' : 'rgba(0,0,0,0.25)' }} />
                      </div>
                      <div>
                        <div style={{ fontSize: '13px', fontWeight: 600, color: 'rgba(0,0,0,0.85)', lineHeight: '1.4' }}>定时巡检</div>
                        <div style={{ fontSize: '11px', color: 'rgba(0,0,0,0.4)', lineHeight: '1.4' }}>按 Cron 表达式周期性自动执行</div>
                      </div>
                    </div>
                    <Switch
                      checked={formData.value.enabled}
                      onChange={(v: any) => { formData.value.enabled = !!v; }}
                      size="small"
                    />
                  </div>
                  {formData.value.enabled && (
                    <Form.Item
                      required
                      style={{ marginBottom: 0, borderTop: '1px solid #f5f5f5', paddingTop: '12px' }}
                    >
                      {{
                        label: () => (
                          <span style={{ display: 'inline-flex', alignItems: 'center', gap: '8px' }}>
                            执行频次
                            <a
                              style={{ fontSize: '12px', fontWeight: 400 }}
                              onClick={(e: Event) => {
                                e.preventDefault();
                                cronInputMode.value = cronInputMode.value === 'preset' ? 'manual' : 'preset';
                              }}
                            >
                              {cronInputMode.value === 'preset' ? '自定义 Cron' : '选择预设'}
                            </a>
                          </span>
                        ),
                        default: () => (
                          <div>
                            {cronInputMode.value === 'preset' ? (
                              <Select
                                value={formData.value.cron}
                                onChange={(val: any) => { formData.value.cron = val; }}
                                placeholder="选择执行频次"
                                showSearch
                                optionFilterProp="label"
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
                                v-model:value={formData.value.cron}
                                placeholder="秒 分 时 日 月 周 [年]，如 0 0 9 ? * MON-FRI"
                                status={cronError.value ? 'error' : undefined}
                                onBlur={() => {
                                  const v = (formData.value.cron ?? '').trim();
                                  cronError.value = (v && !getNextCronTime(v)) ? '无法解析该 Cron 表达式，请检查格式' : '';
                                }}
                                onFocus={() => { cronError.value = ''; }}
                              />
                            )}
                            {cronError.value
                              ? <div style={{ marginTop: '4px', fontSize: '11px', color: '#ff4d4f', lineHeight: '1.6' }}>{cronError.value}</div>
                              : (() => {
                                  const desc = cronToHuman(formData.value.cron);
                                  const next = getNextCronTime(formData.value.cron);
                                  const hasDesc = desc && desc !== formData.value.cron && desc !== '—';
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
                        ),
                      }}
                    </Form.Item>
                  )}
                </div>

                {/* ── 持续触发 ── */}
                <div style={{
                  border: '1px solid #f0f0f0',
                  borderLeft: formData.value.burstEnabled ? '3px solid #fa8c16' : '3px solid #d9d9d9',
                  borderRadius: '8px',
                  padding: '14px 16px',
                  marginBottom: '8px',
                  background: '#fff',
                  transition: 'all .25s ease',
                }}>
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: formData.value.burstEnabled ? '14px' : '0' }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                      <div style={{
                        width: '32px', height: '32px', borderRadius: '8px', display: 'flex', alignItems: 'center', justifyContent: 'center',
                        background: formData.value.burstEnabled ? 'rgba(250,140,22,0.08)' : 'rgba(0,0,0,0.04)',
                        transition: 'background .25s',
                      }}>
                        <ThunderboltOutlined style={{ fontSize: '16px', color: formData.value.burstEnabled ? '#fa8c16' : 'rgba(0,0,0,0.25)' }} />
                      </div>
                      <div>
                        <div style={{ fontSize: '13px', fontWeight: 600, color: 'rgba(0,0,0,0.85)', lineHeight: '1.4' }}>持续触发</div>
                        <div style={{ fontSize: '11px', color: 'rgba(0,0,0,0.4)', lineHeight: '1.4' }}>外部事件触发后，按固定间隔密集执行；触发期间定时巡检自动暂停</div>
                      </div>
                    </div>
                    <Switch
                      checked={formData.value.burstEnabled}
                      onChange={(val: any) => { formData.value.burstEnabled = !!val; }}
                      size="small"
                    />
                  </div>
                  {formData.value.burstEnabled && (
                    <div style={{ borderTop: '1px solid #f5f5f5', paddingTop: '12px' }}>
                      <Row gutter={16}>
                        <Col span={12}>
                          <div style={{ fontSize: '12px', color: 'rgba(0,0,0,0.55)', marginBottom: '6px', fontWeight: 500 }}>执行间隔</div>
                          <InputNumber
                            value={formData.value.burstIntervalMinutes ?? undefined}
                            onChange={(val: any) => { formData.value.burstIntervalMinutes = val; }}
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
              </Form>
            ),
            footer: () => (
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'flex-end' }}>
                <div style={{ display: 'flex', gap: '8px' }}>
                  <Button onClick={close}>取消</Button>
                  <Button type="primary" loading={formLoading.value} onClick={submitForm}>
                    {props.mode === 'create' ? '创建' : '保存'}
                  </Button>
                </div>
              </div>
            ),
          }}
        </Modal>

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
                width: '40px', height: '40px', borderRadius: '10px', flexShrink: '0',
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
              >
                坚持保持整点
              </a>
            </div>
          </div>
        </Modal>
      </>
    );
  },
});
