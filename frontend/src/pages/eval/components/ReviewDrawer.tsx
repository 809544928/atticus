import {
  CheckCircleOutlined,
  LeftOutlined,
  RightOutlined,
} from '@ant-design/icons-vue';
import {
  Button,
  Drawer,
  Form,
  Input,
  Spin,
  Tag,
  message,
} from 'ant-design-vue';
import { computed, defineComponent, onBeforeUnmount, reactive, ref, watch, type PropType } from 'vue';

import LifesaverResource from '@/resources/lifesaver';

import RecordViewer from './RecordViewer';
import ScoreInput, { type ScoreSchema } from './ScoreInput';

export interface SampleRef {
  run_id: string;
  sample_id: string;
  assignee?: string;
  task_ids?: string[];
}

interface TaskItem {
  task_id: string;
  evaluator_id: string;
  status: string;
  blind_to: string[];
}

interface SelectedContent {
  role: string;
  value: any;
  path?: string;
}

interface EvaluatorConfig {
  evaluator_id: string;
  kind?: string;
  score_name?: string;
  score_data_type?: string;
  criterion?: string;
  score_schema?: ScoreSchema;
  selected_input?: SelectedContent | null;
  selected_output?: SelectedContent | null;
}

interface JudgmentItem {
  evaluator_id: string;
  evaluator_kind: string;
  score_name: string;
  value_bool: boolean | null;
  value_num: number | null;
  value_text: string | null;
  reasoning: string | null;
}

const ACTIVE_STATUSES = new Set(['open', 'assigned']);

/** Backend business status code for "task no longer in an active state". */
const STATUS_CONFLICT = 10009;

export default defineComponent({
  name: 'ReviewDrawer',
  props: {
    open: { type: Boolean, default: false },
    samples: { type: Array as PropType<SampleRef[]>, default: () => [] },
    currentIndex: { type: Number, default: 0 },
    readonly: { type: Boolean, default: false },
  },
  emits: ['update:open', 'update:currentIndex', 'submitted', 'request-next-page'],
  setup(props, { emit }) {
    const loading = ref(false);
    const submitting = ref(false);
    const activeEvaluatorId = ref('');
    const missingEvaluatorIds = ref<Set<string>>(new Set());

    const detail = reactive({
      runId: '',
      sampleId: '',
      taskIds: [] as string[],
      sampleData: {} as Record<string, any>,
      recordData: {} as Record<string, any>,
      context: {} as Record<string, any>,
      tasks: [] as TaskItem[],
      evaluators: [] as EvaluatorConfig[],
      existingJudgments: [] as JudgmentItem[],
    });

    const judgmentForms = reactive<Record<string, { value: any; reasoning: string }>>({});

    const activeEvaluator = computed(() =>
      detail.evaluators.find(e => e.evaluator_id === activeEvaluatorId.value) ?? null,
    );

    const resetDetail = (sample?: SampleRef) => {
      detail.runId = sample?.run_id ?? '';
      detail.sampleId = sample?.sample_id ?? '';
      detail.taskIds = sample?.task_ids ? [...sample.task_ids] : [];
      detail.sampleData = {};
      detail.recordData = {};
      detail.context = {};
      detail.tasks = [];
      detail.evaluators = [];
      detail.existingJudgments = [];
      activeEvaluatorId.value = '';
    };

    const clearJudgmentForms = () => {
      Object.keys(judgmentForms).forEach(k => delete judgmentForms[k]);
      missingEvaluatorIds.value = new Set();
    };

    const applyDetailBody = (sample: SampleRef, body: Record<string, any>) => {
      detail.runId = sample.run_id;
      detail.sampleId = sample.sample_id;
      detail.taskIds = [...(sample.task_ids ?? [])];
      detail.sampleData = body.sample_data ?? {};
      detail.recordData = body.record_data ?? {};
      detail.context = body.context ?? {};
      detail.tasks = body.tasks ?? [];
      detail.evaluators = body.evaluators ?? [];
      detail.existingJudgments = body.existing_judgments ?? [];

      for (const task of detail.tasks) {
        if (ACTIVE_STATUSES.has(task.status) && !judgmentForms[task.evaluator_id]) {
          judgmentForms[task.evaluator_id] = { value: null, reasoning: '' };
        }
      }

      if (detail.tasks.length > 0) {
        const pending = detail.tasks.find(t => ACTIVE_STATUSES.has(t.status));
        activeEvaluatorId.value = pending?.evaluator_id ?? detail.tasks[0].evaluator_id;
      }
    };

    const fetchDetail = async (pinnedSample?: SampleRef) => {
      const sample = pinnedSample ?? props.samples[props.currentIndex];
      if (!sample) return;

      clearJudgmentForms();
      resetDetail(sample);
      loading.value = true;
      try {
        const taskIds = sample.task_ids ?? [];
        const res = await LifesaverResource.getSampleDetail({
          runId: sample.run_id,
          sampleId: sample.sample_id,
          task_ids: taskIds,
        });
        const body = res?.data?.body;
        if (!body) {
          message.warning('暂无审核详情');
          return;
        }

        applyDetailBody({ ...sample, task_ids: taskIds }, body);
      } catch {
        message.error('加载审核详情失败');
      } finally {
        loading.value = false;
      }
    };

    watch(
      () => [props.open, props.currentIndex],
      () => {
        if (props.open && props.samples.length > 0) {
          fetchDetail();
        }
      },
      { immediate: true },
    );

    const close = () => emit('update:open', false);
    const goPrev = () => {
      if (props.currentIndex > 0) emit('update:currentIndex', props.currentIndex - 1);
    };
    const goNext = () => {
      if (props.currentIndex < props.samples.length - 1) emit('update:currentIndex', props.currentIndex + 1);
    };

    const onKeyDown = (e: KeyboardEvent) => {
      if (!props.open) return;
      const inInput = (e.target as HTMLElement)?.tagName === 'INPUT'
        || (e.target as HTMLElement)?.tagName === 'TEXTAREA';

      if (e.key === 'ArrowLeft' && !inInput) { e.preventDefault(); goPrev(); }
      if (e.key === 'ArrowRight' && !inInput) { e.preventDefault(); goNext(); }
      if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') { e.preventDefault(); handleSubmit(true); }
    };
    watch(() => props.open, (open) => {
      if (open) window.addEventListener('keydown', onKeyDown);
      else window.removeEventListener('keydown', onKeyDown);
    }, { immediate: true });
    onBeforeUnmount(() => window.removeEventListener('keydown', onKeyDown));

    const handleSubmit = async (andNext = false) => {
      if (!detail.runId || !detail.sampleId) return;
      // Block while detail is still loading — taskIds/runId could still
      // belong to the previous sample.
      if (loading.value || submitting.value) return;

      const pendingTasks = detail.tasks.filter(t => ACTIVE_STATUSES.has(t.status));
      if (pendingTasks.length === 0) {
        message.info('没有待评分的维度');
        return;
      }
      const judgments = pendingTasks.map(t => ({
        evaluator_id: t.evaluator_id,
        value: judgmentForms[t.evaluator_id]?.value ?? null,
        reasoning: judgmentForms[t.evaluator_id]?.reasoning || null,
      }));

      const missing = judgments.filter(j => j.value == null);
      if (missing.length > 0) {
        const ids = new Set(missing.map(j => j.evaluator_id));
        missingEvaluatorIds.value = ids;
        activeEvaluatorId.value = missing[0].evaluator_id;
        message.warning(`还有 ${missing.length} 个维度未评分，已标红`);
        return;
      }
      missingEvaluatorIds.value = new Set();

      const sampleRef: SampleRef = {
        run_id: detail.runId,
        sample_id: detail.sampleId,
        task_ids: [...detail.taskIds],
      };

      submitting.value = true;
      try {
        const res = await LifesaverResource.submitReview({
          runId: detail.runId,
          sampleId: detail.sampleId,
          judgments,
          task_ids: detail.taskIds,
          hideLoading: true,
        });
        const body = res?.data?.body;
        if (body) {
          clearJudgmentForms();
          applyDetailBody(sampleRef, body);
        } else {
          // 服务端返回 200 但 body 为空时，主动回退到详情拉取，
          // 避免表单仍以「未提交」状态展示导致重复提交。
          await fetchDetail(sampleRef);
        }
        emit('submitted');
        if (andNext) {
          if (props.currentIndex < props.samples.length - 1) {
            message.success('已提交，跳转下一条');
            emit('update:currentIndex', props.currentIndex + 1);
          } else {
            // Last sample on the current page — ask the parent to load
            // the next page and re-anchor the drawer cursor at index 0.
            // The parent decides whether a next page exists; if not, it
            // closes the drawer. Without this, the old code stranded
            // the drawer on the freshly-submitted (now stale) sample.
            emit('request-next-page');
          }
        } else {
          message.success('评分已提交');
        }
      } catch (err: any) {
        const code = err?.data?.status?.code;
        const detailMsg = err?.data?.status?.detail;
        if (code === STATUS_CONFLICT) {
          message.warning(detailMsg || '任务已被处理或过期，正在刷新');
          await fetchDetail(sampleRef);
          return;
        }
        message.error(detailMsg || '提交失败，请重试');
      } finally {
        submitting.value = false;
      }
    };

    const getExistingValue = (j: JudgmentItem) => {
      if (j.value_bool != null) return j.value_bool ? 'pass' : 'fail';
      if (j.value_num != null) return j.value_num;
      return j.value_text ?? '—';
    };

    const getEvaluatorConfig = (evaluatorId: string) =>
      detail.evaluators.find(e => e.evaluator_id === evaluatorId);

    const isTaskCompleted = (evaluatorId: string) =>
      detail.tasks.find(t => t.evaluator_id === evaluatorId)?.status === 'completed';

    return () => {
      const sample = props.samples[props.currentIndex];
      const hasPrev = props.currentIndex > 0;
      const hasNext = props.currentIndex < props.samples.length - 1;
      const activeTasks = detail.tasks.filter(t => ACTIVE_STATUSES.has(t.status));
      const completedTasks = detail.tasks.filter(t => t.status === 'completed');
      // "全部完成" only when there's nothing actionable left AND all reached
      // a terminal state with at least one actually completed.
      const allCompleted = activeTasks.length === 0
        && detail.tasks.length > 0
        && completedTasks.length > 0;
      const allTerminal = activeTasks.length === 0 && detail.tasks.length > 0;
      return (
        <Drawer
          open={props.open}
          onClose={close}
          width={1100}
          title={null}
          destroyOnClose
          bodyStyle={{ padding: 0, height: '100%', overflow: 'hidden' }}
          v-slots={{
            header: () => (
              <div class="flex items-center justify-between py-1">
                <div class="flex items-center gap-3">
                  <Button size="small" disabled={!hasPrev} onClick={goPrev} icon={<LeftOutlined />} />
                  <span class="text-sm text-gray-500 tabular-nums">
                    {props.currentIndex + 1} / {props.samples.length}
                  </span>
                  <Button size="small" disabled={!hasNext} onClick={goNext} icon={<RightOutlined />} />
                  <code class="text-xs text-gray-400 ml-2">{(detail.sampleId || sample?.sample_id)?.slice(0, 20)}...</code>
                </div>
                <div class="flex items-center gap-2">
                  {allCompleted && <Tag color="success"><CheckCircleOutlined class="mr-1" />全部完成</Tag>}
                  {!allCompleted && detail.tasks.length > 0 && (
                    <Tag color="processing">
                      {completedTasks.length}/{detail.tasks.length} 已完成
                    </Tag>
                  )}
                  <span class="text-xs text-gray-400 ml-1">← → 翻页 · ⌘↵ 提交并下一个</span>
                </div>
              </div>
            ),
          }}
        >
          {loading.value ? (
            <div class="flex items-center justify-center py-20">
              <Spin size="large" />
            </div>
          ) : detail.tasks.length === 0 ? (
            <div class="flex items-center justify-center py-20 text-gray-400 text-sm">
              暂无审核数据
            </div>
          ) : (
            <div class="flex h-full" style={{ minHeight: 0 }}>
              {/* ── Left: Record data ── */}
              <div
                class="overflow-auto p-5"
                style={{ width: '60%', borderRight: '1px solid #f0f0f0' }}
              >
                <RecordViewer
                  selectedInput={activeEvaluator.value?.selected_input ?? null}
                  selectedOutput={activeEvaluator.value?.selected_output ?? null}
                  recordData={detail.recordData}
                  context={detail.context}
                />
              </div>

              {/* ── Right: Score panel ── */}
              <div
                class="overflow-auto p-5 flex flex-col"
                style={{ width: '40%' }}
              >
                <div class="space-y-3 flex-1">
                  {detail.tasks.map((task, taskIdx) => {
                    const evConfig = getEvaluatorConfig(task.evaluator_id);
                    const completed = isTaskCompleted(task.evaluator_id);
                    const expired = task.status === 'expired';
                    const skipped = task.status === 'skipped';
                    const terminal = completed || expired || skipped;
                    const existing = detail.existingJudgments.find(
                      j => j.evaluator_id === task.evaluator_id && j.evaluator_kind === 'human',
                    );
                    const isActive = activeEvaluatorId.value === task.evaluator_id;
                    const isMissing = !terminal && missingEvaluatorIds.value.has(task.evaluator_id);

                    const borderColor = completed ? '#b7eb8f'
                      : isMissing ? '#ff4d4f'
                      : isActive ? '#91caff' : '#e8e8e8';
                    const bgColor = completed ? 'rgba(183,235,143,0.06)'
                      : isMissing ? 'rgba(255,77,79,0.03)'
                      : isActive ? 'rgba(145,202,255,0.04)' : '#fafafa';

                    return (
                      <div
                        key={task.task_id}
                        class="rounded-lg border cursor-pointer transition-all"
                        style={{
                          borderColor,
                          backgroundColor: bgColor,
                          boxShadow: isMissing ? '0 0 0 1px #ff4d4f'
                            : isActive && !completed ? '0 0 0 1px #91caff' : 'none',
                        }}
                        onClick={() => { activeEvaluatorId.value = task.evaluator_id; }}
                      >
                        {/* Card header */}
                        <div class="flex items-center gap-2 px-4 py-2.5" style={{
                          borderBottom: completed ? '1px solid #e6f7e0'
                            : isMissing ? '1px solid #ffe0e0'
                            : isActive ? '1px solid #e6f0ff' : '1px solid #f0f0f0',
                          backgroundColor: completed ? 'rgba(183,235,143,0.1)'
                            : isMissing ? 'rgba(255,77,79,0.06)'
                            : isActive ? 'rgba(145,202,255,0.08)' : 'rgba(0,0,0,0.01)',
                        }}>
                          <span class="w-5 h-5 rounded-full flex items-center justify-center text-xs font-medium shrink-0" style={{
                            backgroundColor: completed ? '#52c41a' : isMissing ? '#ff4d4f' : isActive ? '#1890ff' : '#d9d9d9',
                            color: '#fff',
                          }}>
                            {completed ? <CheckCircleOutlined style={{ fontSize: '12px' }} /> : taskIdx + 1}
                          </span>
                          <span class="font-medium text-sm text-gray-800 truncate">
                            {evConfig?.score_name || task.evaluator_id}
                          </span>
                          {completed && (
                            <span class="text-xs text-green-600 ml-auto shrink-0">已完成</span>
                          )}
                          {expired && (
                            <span class="text-xs text-red-500 ml-auto shrink-0">已过期</span>
                          )}
                          {skipped && (
                            <span class="text-xs text-gray-400 ml-auto shrink-0">已跳过</span>
                          )}
                        </div>

                        <div class="px-4 py-3">
                        {evConfig?.criterion && (
                          <div class="text-xs text-gray-500 mb-3 leading-relaxed rounded bg-white/80 border border-gray-100 px-2.5 py-1.5">
                            <span class="font-medium text-gray-600">审核标准：</span>
                            {evConfig.criterion}
                          </div>
                        )}

                        {completed && existing ? (
                          <div class="text-sm text-gray-700">
                            <span class="font-medium">评分: </span>
                            <Tag>{getExistingValue(existing)}</Tag>
                            {existing.reasoning && (
                              <div class="mt-1 text-xs text-gray-500">
                                理由: {existing.reasoning}
                              </div>
                            )}
                          </div>
                        ) : expired ? (
                          <div class="text-sm text-red-500">该任务已过期，无法再提交评分</div>
                        ) : skipped ? (
                          <div class="text-sm text-gray-400">该任务已跳过</div>
                        ) : !props.readonly ? (
                          <Form layout="vertical" class="mb-0">
                            <Form.Item label="评分" class="mb-2">
                              {(() => {
                                const schema = evConfig?.score_schema ?? {
                                  name: evConfig?.score_name || task.evaluator_id,
                                  data_type: evConfig?.score_data_type || 'boolean',
                                };
                                // Surface the value range so reviewers know
                                // exactly what the evaluator accepts —
                                // numeric needs the min/max, categorical
                                // needs the enum, boolean is self-evident
                                // from the dropdown so we hide the hint.
                                const dt = schema.data_type;
                                let hint: string | null = null;
                                if (dt === 'numeric') {
                                  const lo = schema.min_value ?? null;
                                  const hi = schema.max_value ?? null;
                                  if (lo !== null && hi !== null) hint = `取值范围：${lo} ~ ${hi}`;
                                  else if (lo !== null) hint = `最小值：${lo}`;
                                  else if (hi !== null) hint = `最大值：${hi}`;
                                  else hint = '取值范围：不限';
                                } else if (dt === 'categorical') {
                                  const cats = schema.categories ?? [];
                                  if (cats.length > 0) hint = `可选分类：${cats.join('、')}`;
                                }
                                return (
                                  <>
                                    {hint && (
                                      <div class="text-xs text-gray-500 mb-1.5">{hint}</div>
                                    )}
                                    <ScoreInput
                                      schema={schema}
                                      value={judgmentForms[task.evaluator_id]?.value}
                                      onUpdate:value={(v: any) => {
                                        if (!judgmentForms[task.evaluator_id]) {
                                          judgmentForms[task.evaluator_id] = { value: null, reasoning: '' };
                                        }
                                        judgmentForms[task.evaluator_id].value = v;
                                        missingEvaluatorIds.value.delete(task.evaluator_id);
                                      }}
                                    />
                                  </>
                                );
                              })()}
                            </Form.Item>
                            <Form.Item label="理由（可选）" class="mb-0">
                              <Input.TextArea
                                value={judgmentForms[task.evaluator_id]?.reasoning}
                                onChange={(e: any) => {
                                  if (!judgmentForms[task.evaluator_id]) {
                                    judgmentForms[task.evaluator_id] = { value: null, reasoning: '' };
                                  }
                                  judgmentForms[task.evaluator_id].reasoning = e.target?.value ?? '';
                                }}
                                rows={2}
                                placeholder="简要说明评分理由..."
                              />
                            </Form.Item>
                          </Form>
                        ) : (
                          <div class="text-sm text-gray-400">待评审</div>
                        )}
                        </div>
                      </div>
                    );
                  })}

                </div>

                {/* Submit buttons */}
                {!props.readonly && !allTerminal && (
                  <div class="pt-4 mt-3 border-t border-gray-200 flex flex-col gap-2 shrink-0">
                    <Button
                      type="primary"
                      block
                      loading={submitting.value}
                      disabled={loading.value}
                      onClick={() => handleSubmit(true)}
                    >
                      提交并下一个 <span class="text-xs opacity-60 ml-1">⌘↵</span>
                    </Button>
                    <Button
                      block
                      loading={submitting.value}
                      disabled={loading.value}
                      onClick={() => handleSubmit(false)}
                    >
                      仅提交
                    </Button>
                  </div>
                )}

                {allTerminal && (
                  <div class="pt-4 mt-3 border-t border-gray-200 shrink-0">
                    <div class="flex items-center justify-center gap-2 py-3 rounded-lg text-sm" style={{
                      backgroundColor: allCompleted ? 'rgba(82,196,26,0.06)' : 'rgba(0,0,0,0.03)',
                      color: allCompleted ? '#52c41a' : '#8c8c8c',
                    }}>
                      <CheckCircleOutlined />
                      <span>{allCompleted ? '该 Sample 的所有评分已完成' : '该 Sample 已无可评分维度'}</span>
                    </div>
                    {hasNext && (
                      <Button
                        type="primary"
                        block
                        class="mt-2"
                        onClick={goNext}
                      >
                        <RightOutlined class="mr-1" />下一个
                      </Button>
                    )}
                  </div>
                )}
              </div>
            </div>
          )}
        </Drawer>
      );
    };
  },
});
