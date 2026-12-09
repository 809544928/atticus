import { DatePicker, InputNumber, Select } from 'ant-design-vue';
import dayjs, { Dayjs } from 'dayjs';
import { defineComponent, onMounted, PropType, ref, Teleport, watch } from 'vue';

import AlertAnalysisResource from '@/resources/alert-analysis';
import ChatResource from '@/resources/chat';
import {
  buildEmployeeMailSelectOptions,
  employeeNameByMail,
  fetchEmployeesCached,
  filterEmployeeSelectOption,
} from '@/utils/employee-cache';
import type { EmployeeOption } from '@/utils/employee-cache';

import { PRIORITY_LIST } from '../types';
import type { Priority, TicketDetailItem } from '../types';

/**
 * 工单建单/编辑弹窗：title / description / priority 色块选择 / SOP 链接 / 通知组 + 通知人。
 * 复用同一表单：
 * - mode='create'（默认）：所有字段重置为默认值
 * - mode='edit'：从 initialTicket 预填，标题/按钮文案切换为「编辑工单 / 保存」
 *
 * 通知组与通知人对齐「编辑巡检任务」：通知组取 alert-admin 告警组，通知人取员工邮箱（多选）。
 */
export default defineComponent({
  name: 'CreateTicketModal',
  props: {
    open: { type: Boolean, default: false },
    submitting: { type: Boolean, default: false },
    mode: { type: String as PropType<'create' | 'edit'>, default: 'create' },
    initialTicket: { type: Object as PropType<TicketDetailItem | null>, default: null },
    /** 新建模式下用于填充 owner / notifyPersons 默认值 */
    currentUser: {
      type: Object as PropType<{ mail: string; name?: string } | null>,
      default: null,
    },
  },
  emits: ['close', 'submit'],
  setup(props, { emit }) {
    const title = ref('');
    const description = ref('');
    const priority = ref<Priority>('P3');
    // 发生时间：mode='point' 时取 occurredAt 单点；mode='range' 时取 occurredRange[0..1]
    const occurredMode = ref<'point' | 'range'>('point');
    const occurredAt = ref<Dayjs | null>(null);
    const occurredRange = ref<[Dayjs, Dayjs] | null>(null);
    const sopLink = ref('');
    const notifyGroup = ref<string | undefined>(undefined);
    const notifyPersons = ref<string[]>([]);
    const ownerEmail = ref<string | undefined>(undefined);
    const agentName = ref<string | undefined>(undefined);
    // 验证策略：间隔分钟 / 需连续通过次数 / 最大验证次数（默认均为 1，可调）
    const verifyIntervalMin = ref<number | undefined>(1);
    const verifyConsecutive = ref<number | undefined>(1);
    const verifyMaxRuns = ref<number | undefined>(1);

    // Agent / 通知组 / 通知人选项（与巡检任务编辑同源），共享 loading
    const agentOptions = ref<Array<{ label: string; value: string }>>([]);
    const groupOptions = ref<Array<{ label: string; value: string }>>([]);
    const employeeMailOptions = ref<Array<{ label: string; value: string }>>([]);
    /** raw employees 用于 submit 时反查 ownerEmail → ownerName */
    const employeesRaw = ref<EmployeeOption[]>([]);
    const optionsLoading = ref(false);

    const filterOption = (input: string, opt: unknown) => {
      const o = opt as { label?: string; value?: string } | undefined;
      const kw = input.trim().toLowerCase();
      if (!kw) return true;
      return `${o?.label ?? ''} ${o?.value ?? ''}`.toLowerCase().includes(kw);
    };

    const fetchGroups = async () => {
      if (groupOptions.value.length) return;
      try {
        const res = await AlertAnalysisResource.listGroups({ hideLoading: true });
        const body = res?.data?.body ?? res?.data ?? {};
        const data: Array<{ id: string; name: string }> = Array.isArray(body.data) ? body.data : [];
        groupOptions.value = data.map((g) => ({ label: g.name, value: g.id }));
      } catch {
        groupOptions.value = [];
      }
    };

    const fetchAgents = async () => {
      if (agentOptions.value.length) return;
      try {
        const res = await ChatResource.listAgents({ hideLoading: true });
        const body = res?.data?.body ?? {};
        const raw: Array<{ label?: string; agentName?: string }> = Array.isArray(body.data) ? body.data : [];
        agentOptions.value = raw.map((i) => ({
          label: String(i.label || i.agentName || ''),
          value: String(i.agentName || ''),
        }));
        if (agentOptions.value.length && !agentOptions.value.some((o) => o.value === 'default')) {
          agentOptions.value.unshift({ label: 'default', value: 'default' });
        }
      } catch {
        agentOptions.value = [];
      }
    };

    const fetchEmployees = async () => {
      if (employeeMailOptions.value.length) return;
      try {
        const raw = await fetchEmployeesCached();
        employeesRaw.value = raw;
        employeeMailOptions.value = buildEmployeeMailSelectOptions(raw);
      } catch {
        employeesRaw.value = [];
        employeeMailOptions.value = [];
      }
    };

    const reset = () => {
      title.value = '';
      description.value = '';
      priority.value = 'P3';
      occurredMode.value = 'point';
      occurredAt.value = null;
      occurredRange.value = null;
      sopLink.value = '';
      notifyGroup.value = undefined;
      notifyPersons.value = [];
      ownerEmail.value = undefined;
      agentName.value = undefined;
      verifyIntervalMin.value = 1;
      verifyConsecutive.value = 1;
      verifyMaxRuns.value = 1;
    };

    /** 新建模式默认值：负责人 + 通知人都预填当前登录用户 */
    const applyCreateDefaults = () => {
      const mail = props.currentUser?.mail || '';
      if (!mail) return;
      ownerEmail.value = mail;
      notifyPersons.value = [mail];
    };

    const prefillFrom = (t: TicketDetailItem | null) => {
      reset();
      if (!t) return;
      title.value = t.title || '';
      description.value = t.description || '';
      priority.value = (t.priority as Priority) || 'P3';
      // 发生时间：有 occurredEndAt 视为时间范围；否则时间点
      if (t.occurredAt && t.occurredEndAt) {
        occurredMode.value = 'range';
        occurredRange.value = [dayjs(t.occurredAt), dayjs(t.occurredEndAt)];
      } else if (t.occurredAt) {
        occurredMode.value = 'point';
        occurredAt.value = dayjs(t.occurredAt);
      }
      sopLink.value = t.sop || '';
      notifyGroup.value = t.notifyGroup || undefined;
      notifyPersons.value = Array.isArray(t.notifyPersons) ? [...t.notifyPersons] : [];
      ownerEmail.value = t.ownerEmail || undefined;
      agentName.value = t.agentName || undefined;
      const vp = t.verifyPlan || {};
      verifyIntervalMin.value = typeof vp.interval_min === 'number' ? vp.interval_min : 1;
      verifyConsecutive.value = typeof vp.consecutive === 'number' ? vp.consecutive : 1;
      verifyMaxRuns.value = typeof vp.max_runs === 'number' ? vp.max_runs : 1;
    };

    const loadOptions = async () => {
      optionsLoading.value = true;
      try {
        await Promise.all([fetchAgents(), fetchGroups(), fetchEmployees()]);
      } finally {
        optionsLoading.value = false;
      }
    };
    onMounted(() => {
      if (props.open) loadOptions();
    });
    watch(
      () => props.open,
      (v) => {
        if (!v) return;
        if (props.mode === 'edit') {
          prefillFrom(props.initialTicket);
        } else {
          reset();
          applyCreateDefaults();
        }
        loadOptions();
      },
    );

    const submit = () => {
      if (!title.value.trim() || !description.value.trim()) return;
      const link = sopLink.value.trim();
      // 发生时间：时间点 → occurredAt；时间范围 → occurredAt(=起) + occurredEndAt(=止)
      let occurredAtISO: string | undefined;
      let occurredEndAtISO: string | undefined;
      if (occurredMode.value === 'point' && occurredAt.value) {
        occurredAtISO = occurredAt.value.toISOString();
      } else if (occurredMode.value === 'range' && occurredRange.value && occurredRange.value[0] && occurredRange.value[1]) {
        occurredAtISO = occurredRange.value[0].toISOString();
        occurredEndAtISO = occurredRange.value[1].toISOString();
      }
      emit('submit', {
        title: title.value.trim(),
        description: description.value,
        priority: priority.value,
        occurredAt: occurredAtISO,
        occurredEndAt: occurredEndAtISO,
        sop: link,
        agentName: agentName.value || undefined,
        verifyIntervalMin: verifyIntervalMin.value ?? undefined,
        verifyConsecutive: verifyConsecutive.value ?? undefined,
        verifyMaxRuns: verifyMaxRuns.value ?? undefined,
        notifyGroup: notifyGroup.value || undefined,
        notifyPersons: notifyPersons.value,
        ownerEmail: ownerEmail.value || undefined,
        // 反查员工显示名，避免后端在编辑时拿不到员工列表只能用 email 兜底
        ownerName: ownerEmail.value
          ? employeeNameByMail(employeesRaw.value, ownerEmail.value)
          : undefined,
      });
    };

    const section = (title: string, hint: string, body: any, accent = 'primary') => (
      <div class={`fsec accent-${accent}`}>
        <div class="fsec-hd">
          <h4>{title}</h4>
          {hint ? <span class="hint">{hint}</span> : null}
        </div>
        <div class="fsec-bd">{body}</div>
      </div>
    );

    return () => (
      <Teleport to="body">
        <div class={`atk-ticket-scrim${props.open ? ' on' : ''}`} onClick={() => emit('close')} />
        <aside class={`atk-modal as-drawer${props.open ? ' on' : ''}`}>
          <header class="atk-create-hd">
            <h3>{props.mode === 'edit' ? '编辑工单' : '新建工单'}</h3>
          </header>

          <div class="form">
            {section(
              '基础信息',
              '工单的核心描述与优先级',
              <>
                <div class="fg">
                  <label>
                    工单标题 <span class="req">*</span>
                  </label>
                  <input
                    placeholder="一句话描述问题"
                    value={title.value}
                    onInput={(e: Event) => (title.value = (e.target as HTMLInputElement).value)}
                  />
                </div>
                <div class="fg">
                  <label>
                    问题描述 <span class="req">*</span>
                  </label>
                  <textarea
                    placeholder="补充现象、影响范围、已知线索…Atticus 将基于此自动分析"
                    value={description.value}
                    onInput={(e: Event) =>
                      (description.value = (e.target as HTMLTextAreaElement).value)
                    }
                  />
                  <div class="field-hint">请尽量提供完整背景，描述越具体分析效果越好</div>
                </div>
                <div class="fg">
                  <label>优先级</label>
                  <div class="prio-pick">
                    {PRIORITY_LIST.map((p) => (
                      <button
                        class={`${p.toLowerCase()}${
                          priority.value === p ? ' on ' + p.toLowerCase() : ''
                        }`}
                        onClick={() => (priority.value = p)}
                      >
                        {p}
                      </button>
                    ))}
                  </div>
                </div>
                <div class="fg">
                  <div class="ott-head">
                    <label>发生时间</label>
                    <div class="seg">
                      <button
                        class={occurredMode.value === 'point' ? 'on' : ''}
                        onClick={() => (occurredMode.value = 'point')}
                      >
                        时间点
                      </button>
                      <button
                        class={occurredMode.value === 'range' ? 'on' : ''}
                        onClick={() => (occurredMode.value = 'range')}
                      >
                        时间范围
                      </button>
                    </div>
                  </div>
                  {occurredMode.value === 'point' ? (
                    <DatePicker
                      class="ott-picker"
                      bordered={false}
                      style={{ width: '100%' }}
                      showTime={{ format: 'HH:mm' }}
                      format="YYYY-MM-DD HH:mm"
                      placeholder="选填，留空则为工单创建时间"
                      value={occurredAt.value}
                      onChange={(v: any) => (occurredAt.value = v || null)}
                      allowClear
                    />
                  ) : (
                    <DatePicker.RangePicker
                      class="ott-picker"
                      bordered={false}
                      style={{ width: '100%' }}
                      showTime={{ format: 'HH:mm' }}
                      format="YYYY-MM-DD HH:mm"
                      placeholder={['开始时间', '结束时间']}
                      value={occurredRange.value as any}
                      onChange={(v: any) => (occurredRange.value = (v as [Dayjs, Dayjs]) || null)}
                      allowClear
                    />
                  )}
                </div>
              </>,
              'primary',
            )}

            {section(
              '处理配置',
              '指定执行 Agent 与 SOP，留空将走全局默认',
              <>
                <div class="fg">
                  <label>SOP 链接</label>
                  <input
                    placeholder="粘贴 SOP 飞书 wiki 链接（可选）"
                    value={sopLink.value}
                    onInput={(e: Event) => (sopLink.value = (e.target as HTMLInputElement).value)}
                  />
                </div>
                <div class="fg">
                  <label>处理 Agent</label>
                  <Select
                    style={{ width: '100%' }}
                    value={agentName.value}
                    onChange={(v: any) => (agentName.value = v as string | undefined)}
                    placeholder="留空走全局默认"
                    allowClear
                    showSearch
                    optionFilterProp="label"
                    filterOption={filterOption}
                    loading={optionsLoading.value}
                    options={agentOptions.value}
                  />
                </div>
              </>,
              'analysis',
            )}

            {section(
              'POST CHECK 验证策略',
              '用于自动确认问题是否已闭环',
              <div class="fg">
                <div class="vplan">
                  {(
                    [
                      ['间隔(分钟)', verifyIntervalMin, '1'],
                      ['连续通过', verifyConsecutive, '3'],
                      ['最大次数', verifyMaxRuns, '12'],
                    ] as const
                  ).map(([cap, model, ph]) => (
                    <div class="vp-cell" key={cap}>
                      <div class="vp-cap">{cap}</div>
                      <InputNumber
                        style={{ width: '100%' }}
                        min={1}
                        precision={0}
                        placeholder={ph}
                        value={model.value}
                        onChange={(v: any) =>
                          (model.value = typeof v === 'number' ? v : undefined)
                        }
                      />
                    </div>
                  ))}
                </div>
              </div>,
              'verify',
            )}

            {section(
              '负责人与通知',
              '负责人新建时默认为你；工单状态变化时会通知到通知组/通知人',
              <>
                <div class="fg">
                  <label>负责人</label>
                  <Select
                    style={{ width: '100%' }}
                    value={ownerEmail.value}
                    onChange={(v: any) => (ownerEmail.value = (v as string) || undefined)}
                    placeholder={props.mode === 'edit' ? '' : '选填，默认为当前登录人'}
                    allowClear
                    showSearch
                    optionFilterProp="label"
                    filterOption={filterEmployeeSelectOption}
                    loading={optionsLoading.value}
                    options={employeeMailOptions.value}
                  />
                </div>
                <div class="fg">
                  <label>通知组</label>
                  <Select
                    style={{ width: '100%' }}
                    value={notifyGroup.value}
                    onChange={(v: any) => (notifyGroup.value = v as string | undefined)}
                    placeholder="选填"
                    allowClear
                    showSearch
                    optionFilterProp="label"
                    filterOption={filterOption}
                    loading={optionsLoading.value}
                    options={groupOptions.value}
                  />
                </div>
                <div class="fg">
                  <label>通知人</label>
                  <Select
                    style={{ width: '100%' }}
                    value={notifyPersons.value}
                    onChange={(v: any) => (notifyPersons.value = (v as string[]) || [])}
                    mode="multiple"
                    placeholder="选填，可多选"
                    allowClear
                    showSearch
                    optionFilterProp="label"
                    filterOption={filterEmployeeSelectOption}
                    loading={optionsLoading.value}
                    options={employeeMailOptions.value}
                    maxTagCount={3}
                    maxTagPlaceholder={(omitted: any) => `+${omitted.length}`}
                  />
                </div>
              </>,
              'notify',
            )}
          </div>
          <footer>
            <button class="btn btn-ghost" onClick={() => emit('close')}>
              取消
            </button>
            <button
              class="btn btn-primary"
              disabled={props.submitting || !title.value.trim() || !description.value.trim()}
              onClick={submit}
            >
              {props.mode === 'edit' ? '保存' : '创建工单'}
            </button>
          </footer>
        </aside>
      </Teleport>
    );
  },
});
