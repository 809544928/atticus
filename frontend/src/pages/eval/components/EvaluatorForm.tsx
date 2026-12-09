import {
  CaretRightOutlined,
  InfoCircleOutlined,
  PlusOutlined,
} from '@ant-design/icons-vue';
import {
  Alert,
  Button,
  Col,
  Form,
  Input,
  InputNumber,
  Row,
  Select,
  Tag,
  Tooltip,
  message,
} from 'ant-design-vue';
import { computed, defineComponent, onMounted, ref, watch, type PropType } from 'vue';

import ExpandableTextarea from './ExpandableTextarea';
import {
  buildEmployeeMailSelectOptions,
  clearEmployeeCache,
  employeeNameByMail,
  fetchEmployeesCached,
  filterEmployeeSelectOption,
  type EmployeeOption,
} from '@/utils/employee-cache';

export interface FieldDescriptor {
  name: string;
  value_type?: string;
  doc?: string;
}

export interface JsonPathSelectorValue {
  kind: 'jsonpath';
  path: string;
}

export interface AgentSelectorValue {
  kind: 'agent';
  /** Free-form natural-language extraction prompt the LLM follows. */
  instruction: string;
  /** Optional model override; falls back to selector_config.default_model. */
  model?: string;
}

/** A selector that may apply to one side of a paired spec. */
export type LeafSelectorValue = JsonPathSelectorValue | AgentSelectorValue;

export interface PairedSelectorsValue {
  kind: 'paired';
  input: LeafSelectorValue;
  output: LeafSelectorValue;
}

export interface UnifiedAgentSelectorValue {
  kind: 'unified_agent';
  instruction: string;
  model?: string;
}

/** Top-level selector spec — paired (per-side) or unified (agent makes
 * both sides in one call). Mirrors the backend ``SelectorSpec`` union. */
export type SelectorSpecValue = PairedSelectorsValue | UnifiedAgentSelectorValue;

export interface EvaluatorFormValues {
  evaluator_id: string;
  name: string;
  kind: string;
  target: string;
  criterion: string;
  selectors: SelectorSpecValue;
  rule?: string;
  prompt?: {
    model: string;
    temperature: number;
    system: string;
    user_template: string;
    output_schema: string;
  };
  review_queue?: string;
  review_members?: string[];
  score_schema: {
    name: string;
    data_type: string;
    categories?: string[];
    min_value?: number;
    max_value?: number;
  };
}

const RULE_TEMPLATE = `def evaluate(input, output, context):
    """
    必须定义此函数，参数说明：
      input   — 输入选择器提取的内容
      output  — 输出选择器提取的内容
      context — 上下文信息 (run_id, sample_id, record_id, metadata, tags)

    返回值：dict，至少包含 value 字段
      value     — 评分值，须符合评分格式 (boolean/numeric/categorical/text)
      reasoning — (可选) 判定理由
    """
    # TODO: 在这里编写评估逻辑

    return {"value": True, "reasoning": "判定理由"}`;

const CRITERION_HINTS: Record<string, { placeholder: string; help: string }> = {
  rule: {
    placeholder: '描述此规则的判定标准（仅作说明，实际逻辑由下方规则表达式决定）',
    help: '此文本仅用于说明，不参与规则执行',
  },
  llm_judge: {
    placeholder: '描述评估标准，此内容将作为 {{criterion}} 变量注入到 User Template 中',
    help: '将被插入到 User Template 中的 {{criterion}} 占位符',
  },
  human: {
    placeholder: '描述评估标准，审核员将看到此内容作为打分依据',
    help: '此标准会展示给审核员，指导他们如何打分',
  },
};

export function makeEmptyEvaluator(
  index: number,
  defaultTarget = 'trace',
): EvaluatorFormValues {
  return {
    evaluator_id: `eval_${Date.now()}_${index}`,
    name: '',
    kind: 'rule',
    target: defaultTarget,
    criterion: '',
    selectors: {
      kind: 'paired',
      input: { kind: 'jsonpath', path: '$.input' },
      output: { kind: 'jsonpath', path: '$.output' },
    },
    score_schema: { name: '', data_type: 'boolean' },
  };
}

export default defineComponent({
  name: 'EvaluatorForm',
  props: {
    modelValue: {
      type: Object as PropType<EvaluatorFormValues>,
      required: true,
    },
    kindOptions: {
      type: Array as PropType<{ value: string; label: string }[]>,
      default: () => [],
    },
    modelOptions: {
      type: Array as PropType<{ value: string; label: string }[]>,
      default: () => [],
    },
    dataTypeOptions: {
      type: Array as PropType<{ value: string; label: string }[]>,
      default: () => [],
    },
    targetOptions: {
      type: Array as PropType<{ value: string; label: string; fields?: FieldDescriptor[] }[]>,
      default: () => [],
    },
    lockTarget: {
      type: Boolean,
      default: false,
    },
    readonly: {
      type: Boolean,
      default: false,
    },
    datasource: {
      type: String,
      default: '',
    },
    samplerQuery: {
      type: Object as PropType<Record<string, any>>,
      default: () => ({}),
    },
  },
  emits: ['update:modelValue', 'dryRun'],
  setup(props, { emit }) {
    /** Make sure every kind's slot exists in the local form, regardless
     * of which kind is currently active. The template uses
     * ``form.value.prompt!.system`` etc. — if any of these were
     * undefined the render would throw, and v-if can't help because
     * Vue's scheduler runs the render before the kind watcher
     * re-initialises fields. We strip the inactive ones at *emit* time
     * so the parent (and ultimately the backend) only sees fields
     * relevant to the current kind. */
    const defaultPaired = (): PairedSelectorsValue => ({
      kind: 'paired',
      input: { kind: 'jsonpath', path: '$.input' },
      output: { kind: 'jsonpath', path: '$.output' },
    });

    const defaultLeaf = (kind: 'jsonpath' | 'agent', side: 'input' | 'output'): LeafSelectorValue => {
      if (kind === 'agent') {
        return { kind: 'agent', instruction: '' };
      }
      return { kind: 'jsonpath', path: side === 'input' ? '$.input' : '$.output' };
    };

    const ensureKindFields = (target: EvaluatorFormValues) => {
      if (target.rule === undefined) target.rule = '';
      if (!target.prompt) {
        target.prompt = {
          model: '',
          temperature: 0,
          system: '',
          user_template: '',
          output_schema: '{}',
        };
      }
      if (!target.review_members) target.review_members = [];
      const sel = target.selectors as SelectorSpecValue | undefined;
      if (!sel || (sel.kind !== 'paired' && sel.kind !== 'unified_agent')) {
        target.selectors = defaultPaired();
        return;
      }
      if (sel.kind === 'paired') {
        if (!sel.input || (sel.input.kind !== 'jsonpath' && sel.input.kind !== 'agent')) {
          sel.input = defaultLeaf('jsonpath', 'input');
        }
        if (!sel.output || (sel.output.kind !== 'jsonpath' && sel.output.kind !== 'agent')) {
          sel.output = defaultLeaf('jsonpath', 'output');
        }
      } else if (sel.kind === 'unified_agent') {
        if (typeof sel.instruction !== 'string') sel.instruction = '';
      }
    };

    const form = ref<EvaluatorFormValues>({ ...props.modelValue });
    ensureKindFields(form.value);

    const categoryInput = ref('');
    const employeeOptions = ref<EmployeeOption[]>([]);
    const employeesLoading = ref(false);

    const loadEmployees = async () => {
      employeesLoading.value = true;
      try {
        clearEmployeeCache();
        employeeOptions.value = await fetchEmployeesCached();
      } catch { employeeOptions.value = []; }
      finally { employeesLoading.value = false; }
    };

    const normalizeReviewMembersToMail = () => {
      const members = form.value.review_members;
      if (!members?.length || !employeeOptions.value.length) return;
      const normalized = members.map((m) => {
        if (employeeOptions.value.some((e) => e.mail === m)) return m;
        const byId = employeeOptions.value.find((e) => e.id === m);
        return byId?.mail ?? m;
      });
      if (normalized.some((m, i) => m !== members[i])) {
        form.value.review_members = normalized;
        emitUpdate();
      }
    };

    onMounted(() => {
      if (props.modelValue.kind === 'human') {
        loadEmployees().then(() => normalizeReviewMembersToMail());
      }
    });

    watch(employeeOptions, () => normalizeReviewMembersToMail());

    watch(
      () => props.modelValue,
      (val) => {
        if (!val) return;
        form.value = { ...val };
        ensureKindFields(form.value);
      },
      { deep: true },
    );

    /** Kind switch: lazy-init the new kind's fields if absent, and load
     * the employee directory when entering ``human``. We never delete
     * fields here — render safety relies on every slot being present.
     * Inactive fields are pruned by ``emitUpdate`` so the parent /
     * backend only receive the kind's relevant data. */
    watch(() => form.value.kind, (kind, prevKind) => {
      if (kind === prevKind) return;
      ensureKindFields(form.value);
      if (kind === 'human') {
        loadEmployees().then(() => normalizeReviewMembersToMail());
      }
      emitUpdate();
    });

    const emitUpdate = () => {
      const out: EvaluatorFormValues = { ...form.value };
      // Strip slots not relevant to the active kind — keeps the
      // parent/spec_snapshot clean even though we keep them locally
      // for render safety.
      if (out.kind !== 'rule') delete out.rule;
      if (out.kind !== 'llm_judge') delete out.prompt;
      if (out.kind !== 'human') delete out.review_members;
      emit('update:modelValue', out);
    };

    const resolvedTargetOptions = computed(() => {
      if (props.targetOptions.length > 0) {
        return props.targetOptions;
      }
      const current = form.value.target;
      if (current) {
        return [{ value: current, label: current }];
      }
      return [];
    });

    const currentTargetFields = computed<FieldDescriptor[]>(() => {
      const t = form.value.target;
      const opt = props.targetOptions.find((o) => o.value === t);
      return opt?.fields ?? [];
    });

    const selectorHints = computed(() => {
      const fields = currentTargetFields.value;
      if (!fields.length) {
        return {
          input: '$.input  （如 $.input、$.input.query）',
          output: '$.output  （如 $.output、$.output.answer）',
        };
      }
      const sample = (idx: number) => {
        const f = fields[Math.min(idx, fields.length - 1)];
        return `$.${f.name}`;
      };
      return {
        input: `${sample(0)}  （可用字段见下方提示）`,
        output: `${sample(1)}  （可用字段见下方提示）`,
      };
    });

    const insertField = (which: 'input' | 'output', field: FieldDescriptor) => {
      const sel = form.value.selectors;
      if (sel.kind !== 'paired') return;
      const leaf = sel[which];
      if (leaf.kind !== 'jsonpath') return;
      leaf.path = `$.${field.name}`;
      emitUpdate();
    };

    /** Switch between paired (per-side selectors) and unified_agent
     * (one instruction → both sides). Sketch e=C: clearing on switch
     * gives the user a clean "I'm starting fresh" mental model rather
     * than auto-merging two unrelated drafts. */
    const switchTopLevelSelectorKind = (kind: 'paired' | 'unified_agent') => {
      if (form.value.selectors.kind === kind) return;
      if (kind === 'paired') {
        form.value.selectors = defaultPaired();
      } else {
        form.value.selectors = { kind: 'unified_agent', instruction: '' };
      }
      emitUpdate();
    };

    /** Switch one side between jsonpath and agent inside a PairedSelectors.
     * Same "clear on switch" policy as the top-level switch. */
    const switchLeafSelectorKind = (
      side: 'input' | 'output',
      kind: 'jsonpath' | 'agent',
    ) => {
      const sel = form.value.selectors;
      if (sel.kind !== 'paired') return;
      if (sel[side].kind === kind) return;
      sel[side] = defaultLeaf(kind, side);
      emitUpdate();
    };

    const criterionHint = computed(() =>
      CRITERION_HINTS[form.value.kind] || CRITERION_HINTS.rule,
    );

    const addCategory = () => {
      const val = categoryInput.value.trim();
      if (!val) return;
      if (!form.value.score_schema.categories) form.value.score_schema.categories = [];
      if (form.value.score_schema.categories.includes(val)) {
        message.warning('分类已存在');
        return;
      }
      form.value.score_schema.categories.push(val);
      categoryInput.value = '';
      emitUpdate();
    };

    const removeCategory = (cat: string) => {
      if (!form.value.score_schema.categories) return;
      form.value.score_schema.categories = form.value.score_schema.categories.filter(c => c !== cat);
      emitUpdate();
    };

    return () => (
      <Form model={form.value} layout="vertical" disabled={props.readonly} onFieldsChange={props.readonly ? undefined : emitUpdate}>
        {/* 基本信息 */}
        <Row gutter={24}>
          <Col span={12}>
            <Form.Item label="名称" required>
              <Input v-model:value={form.value.name} placeholder="评估器名称" onChange={emitUpdate} />
            </Form.Item>
          </Col>
          <Col span={6}>
            <Form.Item label="类型">
              <Select v-model:value={form.value.kind} options={props.kindOptions} onChange={emitUpdate} />
            </Form.Item>
          </Col>
          <Col span={6}>
            <Form.Item label="评估粒度">
              <Select
                v-model:value={form.value.target}
                options={resolvedTargetOptions.value}
                placeholder={resolvedTargetOptions.value.length ? '选择评估粒度' : '请先选择数据源'}
                onChange={emitUpdate}
                disabled={props.lockTarget || resolvedTargetOptions.value.length === 0}
              />
            </Form.Item>
          </Col>
        </Row>

        {/* 选择器 — 顶层 paired↔unified_agent 切换 */}
        <Form.Item
          v-slots={{
            label: () => (
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: '4px' }}>
                选择器模式
                <Tooltip title="paired：分别配置 input / output；unified：用一段指令让 LLM 同时定位 input 和 output。切换会清空已填内容。">
                  <InfoCircleOutlined style={{ color: '#8A8A8E', fontSize: '13px' }} />
                </Tooltip>
              </span>
            ),
          }}
        >
          <Select
            v-model:value={form.value.selectors.kind}
            options={[
              { value: 'paired', label: 'Paired（分别配置 input / output）' },
              { value: 'unified_agent', label: 'Unified Agent（一段指令定位两侧）' },
            ]}
            onChange={((v: any) => switchTopLevelSelectorKind(String(v) as 'paired' | 'unified_agent')) as any}
            style={{ width: '100%' }}
          />
        </Form.Item>

        {/* paired 子表单 */}
        {form.value.selectors.kind === 'paired' && (
          <Row gutter={24}>
            {(['input', 'output'] as const).map((side) => {
              const sel = form.value.selectors as PairedSelectorsValue;
              const leaf = sel[side];
              const labelText = side === 'input' ? '输入选择器' : '输出选择器';
              const tooltipText = side === 'input'
                ? '从数据记录中提取输入内容。jsonpath：写 JSONPath 表达式；agent：用自然语言指令让 LLM 抽取。'
                : '从数据记录中提取输出内容。jsonpath：写 JSONPath 表达式；agent：用自然语言指令让 LLM 抽取。';
              return (
                <Col key={side} span={12}>
                  <Form.Item
                    v-slots={{
                      label: () => (
                        <span style={{ display: 'inline-flex', alignItems: 'center', gap: '4px' }}>
                          {labelText}
                          <Tooltip title={tooltipText}>
                            <InfoCircleOutlined style={{ color: '#8A8A8E', fontSize: '13px' }} />
                          </Tooltip>
                        </span>
                      ),
                    }}
                  >
                    {/* Kind selector — jsonpath stays inline with the
                        path input (compact group); agent breaks onto a
                        full-width row below so the instruction can use
                        an expandable textarea (LLM instructions get
                        long, single-line was cramped). */}
                    {leaf.kind === 'jsonpath' && (
                      <Input.Group compact style={{ display: 'flex' }}>
                        <Select
                          v-model:value={leaf.kind}
                          options={[
                            { value: 'jsonpath', label: 'jsonpath' },
                            { value: 'agent', label: 'agent' },
                          ]}
                          onChange={((v: any) =>
                            switchLeafSelectorKind(side, String(v) as 'jsonpath' | 'agent')
                          ) as any}
                          style={{ width: '110px', flex: '0 0 auto' }}
                        />
                        <Input
                          v-model:value={leaf.path}
                          placeholder={selectorHints.value[side]}
                          onChange={emitUpdate}
                          style={{ flex: 1 }}
                        />
                      </Input.Group>
                    )}
                    {leaf.kind === 'agent' && (
                      <div style={{ display: 'flex', flexDirection: 'column', gap: '6px' }}>
                        <Select
                          v-model:value={leaf.kind}
                          options={[
                            { value: 'jsonpath', label: 'jsonpath' },
                            { value: 'agent', label: 'agent' },
                          ]}
                          onChange={((v: any) =>
                            switchLeafSelectorKind(side, String(v) as 'jsonpath' | 'agent')
                          ) as any}
                          style={{ width: '110px' }}
                        />
                        <ExpandableTextarea
                          value={leaf.instruction || ''}
                          onUpdate:value={(val: string) => { leaf.instruction = val; }}
                          rows={3}
                          placeholder="自然语言指令，例如：从 trace 中找到用户提交的工单链接"
                          onChange={emitUpdate}
                          expandTitle={`编辑 ${side === 'input' ? 'input' : 'output'} 指令`}
                          textareaStyle={{ fontFamily: 'var(--font-mono, monospace)' }}
                        />
                      </div>
                    )}
                    {leaf.kind === 'jsonpath' && currentTargetFields.value.length > 0 && (
                      <div style={{ marginTop: '6px', display: 'flex', flexWrap: 'wrap', gap: '4px', alignItems: 'center' }}>
                        <span style={{ color: '#8A8A8E', fontSize: '12px' }}>可用字段：</span>
                        {currentTargetFields.value.map((f) => (
                          <Tooltip key={f.name} title={f.doc || f.value_type || ''}>
                            <Tag
                              style={{ cursor: props.readonly ? 'default' : 'pointer', marginInlineEnd: 0 }}
                              onClick={() => !props.readonly && insertField(side, f)}
                            >
                              {f.name}
                            </Tag>
                          </Tooltip>
                        ))}
                      </div>
                    )}
                  </Form.Item>
                </Col>
              );
            })}
          </Row>
        )}

        {/* unified_agent 子表单 */}
        {form.value.selectors.kind === 'unified_agent' && (
          <Form.Item
            v-slots={{
              label: () => (
                <span style={{ display: 'inline-flex', alignItems: 'center', gap: '4px' }}>
                  指令
                  <Tooltip title="用一段自然语言告诉 LLM 如何同时给出 input 和 output；可在指令中提到工具，例如调用 langfuse 检索。">
                    <InfoCircleOutlined style={{ color: '#8A8A8E', fontSize: '13px' }} />
                  </Tooltip>
                </span>
              ),
            }}
          >
            <ExpandableTextarea
              value={(form.value.selectors as UnifiedAgentSelectorValue).instruction || ''}
              onUpdate:value={(val: string) => {
                (form.value.selectors as UnifiedAgentSelectorValue).instruction = val;
              }}
              rows={4}
              placeholder="例如：根据 trace 找到用户原始问题作为 input；找到客服最终回复作为 output"
              onChange={emitUpdate}
              expandTitle="编辑 unified agent 指令"
              textareaStyle={{ fontFamily: 'var(--font-mono, monospace)' }}
            />
          </Form.Item>
        )}

        {/* 评估标准 */}
        <Form.Item
          required
          v-slots={{
            label: () => (
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: '4px' }}>
                评估标准
                <Tooltip title={criterionHint.value.help}>
                  <InfoCircleOutlined style={{ color: '#8A8A8E', fontSize: '13px' }} />
                </Tooltip>
              </span>
            ),
          }}
        >
          <ExpandableTextarea
            value={form.value.criterion || ''}
            onUpdate:value={(val: string) => { form.value.criterion = val; }}
            rows={3}
            placeholder={criterionHint.value.placeholder}
            onChange={emitUpdate}
            expandTitle="编辑判断标准"
          />
        </Form.Item>

        {/* Kind 联动区域 - rule */}
        {form.value.kind === 'rule' && (
          <Form.Item
            v-slots={{
              label: () => (
                <span style={{ display: 'inline-flex', alignItems: 'center', gap: '4px', justifyContent: 'space-between', width: '100%' }}>
                  <span style={{ display: 'inline-flex', alignItems: 'center', gap: '4px' }}>
                    规则表达式
                    <Tooltip title="必须定义 evaluate(input, output, context) 函数，返回 dict，至少包含 value 字段。代码在沙箱中执行，可使用 Python 标准库。">
                      <InfoCircleOutlined style={{ color: '#8A8A8E', fontSize: '13px' }} />
                    </Tooltip>
                  </span>
                  <Button
                    type="link"
                    size="small"
                    style={{ padding: 0, fontSize: '12px', height: 'auto' }}
                    disabled={!!form.value.rule?.trim()}
                    onClick={() => {
                      form.value.rule = RULE_TEMPLATE;
                      emitUpdate();
                    }}
                  >
                    导入示例 →
                  </Button>
                </span>
              ),
            }}
          >
            <ExpandableTextarea
              value={form.value.rule || ''}
              onUpdate:value={(val: string) => { form.value.rule = val; }}
              rows={12}
              textareaStyle={{ fontFamily: 'var(--font-mono, monospace)', fontSize: '12px', lineHeight: '1.6' }}
              placeholder={RULE_TEMPLATE}
              onChange={emitUpdate}
              expandTitle="编辑规则代码"
            />
          </Form.Item>
        )}

        {/* Kind 联动区域 - llm_judge */}
        {form.value.kind === 'llm_judge' && (
          <div>
            <Row gutter={24}>
              <Col span={16}>
                <Form.Item label="模型">
                  <Select
                    v-model:value={(form.value.prompt ??= { model: '', temperature: 0, system: '', user_template: '', output_schema: '{}' }).model}
                    options={props.modelOptions}
                    placeholder="选择模型"
                    onChange={emitUpdate}
                  />
                </Form.Item>
              </Col>
              <Col span={8}>
                <Form.Item label="Temperature">
                  <InputNumber
                    v-model:value={form.value.prompt!.temperature}
                    min={0} max={2} step={0.1}
                    style={{ width: '100%' }}
                    onChange={emitUpdate}
                  />
                </Form.Item>
              </Col>
            </Row>
            <Form.Item label="System Prompt">
              <ExpandableTextarea
                value={form.value.prompt!.system || ''}
                onUpdate:value={(val: string) => { form.value.prompt!.system = val; }}
                rows={6}
                placeholder="系统提示词..."
                onChange={emitUpdate}
                expandTitle="编辑 System Prompt"
                textareaStyle={{ fontFamily: 'var(--font-mono, monospace)' }}
              />
            </Form.Item>
            <Form.Item
              v-slots={{
                label: () => (
                  <span style={{ display: 'inline-flex', alignItems: 'center', gap: '4px' }}>
                    User Template
                    <Tooltip title="支持变量插值: {{input}}、{{output}}、{{criterion}}">
                      <InfoCircleOutlined style={{ color: '#8A8A8E', fontSize: '13px' }} />
                    </Tooltip>
                  </span>
                ),
              }}
            >
              <ExpandableTextarea
                value={form.value.prompt!.user_template || ''}
                onUpdate:value={(val: string) => { form.value.prompt!.user_template = val; }}
                rows={8}
                placeholder={'请评估以下输出是否满足标准：{{criterion}}\n\n输入：{{input}}\n输出：{{output}}'}
                onChange={emitUpdate}
                expandTitle="编辑 User Template"
                textareaStyle={{ fontFamily: 'var(--font-mono, monospace)' }}
              />
            </Form.Item>
            <Form.Item label="Output Schema (JSON)">
              <ExpandableTextarea
                value={form.value.prompt!.output_schema || ''}
                onUpdate:value={(val: string) => { form.value.prompt!.output_schema = val; }}
                rows={3}
                textareaStyle={{ fontFamily: 'var(--font-mono, monospace)' }}
                placeholder='{"score": "string", "reasoning": "string"}'
                onChange={emitUpdate}
                expandTitle="编辑 Output Schema (JSON)"
              />
            </Form.Item>
          </div>
        )}

        {/* Kind 联动区域 - human */}
        {form.value.kind === 'human' && (
          <div>
            <Form.Item
              v-slots={{
                label: () => (
                  <span style={{ display: 'inline-flex', alignItems: 'center', gap: '4px' }}>
                    审核人员
                    <Tooltip title="指定该队列的审核人员，任务将均匀分配给所有成员">
                      <InfoCircleOutlined style={{ color: '#8A8A8E', fontSize: '13px' }} />
                    </Tooltip>
                  </span>
                ),
              }}
            >
              <Select
                class="eval-reviewer-select"
                v-model:value={form.value.review_members}
                mode="multiple"
                showSearch
                optionFilterProp="label"
                filterOption={filterEmployeeSelectOption}
                placeholder="搜索并选择审核人员"
                loading={employeesLoading.value}
                options={buildEmployeeMailSelectOptions(employeeOptions.value)}
                style={{ width: '100%' }}
                listHeight={320}
                tagRender={({ value, closable, onClose }: {
                  value: string | number;
                  closable: boolean;
                  onClose: (e?: MouseEvent) => void;
                }) => (
                  <Tag
                    closable={closable}
                    onMousedown={(e: MouseEvent) => e.preventDefault()}
                    onClose={onClose}
                    style={{ marginInlineEnd: '4px', marginBottom: '2px' }}
                  >
                    {employeeNameByMail(employeeOptions.value, String(value))}
                  </Tag>
                )}
                onChange={emitUpdate}
              />
              <style>{`
                .eval-reviewer-select.ant-select-multiple .ant-select-selector {
                  min-height: 32px;
                  height: auto !important;
                  padding: 2px 4px;
                }
                .eval-reviewer-select .ant-select-selection-overflow {
                  flex-wrap: wrap;
                  gap: 2px;
                }
              `}</style>
            </Form.Item>
            <Alert
              type="info"
              showIcon
              message="审核任务将均匀分配给上述全部审核人员，每位审核员获得等量的评审 case"
              style={{ marginBottom: '16px' }}
            />
          </div>
        )}

        {/* 评分格式 */}
        <div style={{ borderTop: '1px solid #EEEEF2', paddingTop: '16px', marginTop: '8px' }}>
          <div style={{ fontSize: '14px', fontWeight: '600', color: '#333', marginBottom: '12px' }}>评分输出格式</div>
          <Row gutter={24}>
            <Col span={12}>
              <Form.Item
                required
                v-slots={{
                  label: () => (
                    <span style={{ display: 'inline-flex', alignItems: 'center', gap: '4px' }}>
                      评分名称
                      <Tooltip title="评分维度的唯一标识，用于结果汇总和报表展示。如 evidence_grounded、fluency">
                        <InfoCircleOutlined style={{ color: '#8A8A8E', fontSize: '13px' }} />
                      </Tooltip>
                    </span>
                  ),
                }}
              >
                <Input v-model:value={form.value.score_schema.name} placeholder="如: evidence_grounded" onChange={emitUpdate} />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item label="数据类型">
                <Select v-model:value={form.value.score_schema.data_type} options={props.dataTypeOptions} onChange={emitUpdate} />
              </Form.Item>
            </Col>
          </Row>

          {form.value.score_schema.data_type === 'categorical' && (
            <Form.Item label="分类选项">
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: '8px', marginBottom: (form.value.score_schema.categories?.length ?? 0) > 0 ? '8px' : '0' }}>
                {(form.value.score_schema.categories ?? []).map(cat => (
                  <Tag key={cat} closable onClose={() => removeCategory(cat)}>{cat}</Tag>
                ))}
              </div>
              <Input.Group compact>
                <Input v-model:value={categoryInput.value} style={{ width: 'calc(100% - 80px)' }} placeholder="添加分类" onPressEnter={addCategory} />
                <Button onClick={addCategory} icon={<PlusOutlined />}>添加</Button>
              </Input.Group>
            </Form.Item>
          )}

          {form.value.score_schema.data_type === 'numeric' && (
            <Row gutter={24}>
              <Col span={12}>
                <Form.Item label="最小值">
                  <InputNumber v-model:value={form.value.score_schema.min_value} style={{ width: '100%' }} onChange={emitUpdate} />
                </Form.Item>
              </Col>
              <Col span={12}>
                <Form.Item label="最大值">
                  <InputNumber v-model:value={form.value.score_schema.max_value} style={{ width: '100%' }} onChange={emitUpdate} />
                </Form.Item>
              </Col>
            </Row>
          )}
        </div>

        {/* ── Dry-Run Button ─────────────────────────────────── */}
        {!props.readonly && (
          <div style={{ borderTop: '1px solid #EEEEF2', paddingTop: '16px', marginTop: '8px' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: '12px' }}>
              <Button
                size="small"
                icon={<CaretRightOutlined />}
                onClick={() => emit('dryRun', { ...form.value })}
                style={{ borderRadius: '6px', borderColor: '#6C5CE7', color: '#6C5CE7' }}
              >
                试跑
              </Button>
              <span style={{ fontSize: '12px', color: '#8c8c8c' }}>
                {props.datasource
                  ? '基于当前配置试跑一条真实数据，配了多少就展示多少'
                  : '请先选择数据源'}
              </span>
            </div>
          </div>
        )}
      </Form>
    );
  },
});
