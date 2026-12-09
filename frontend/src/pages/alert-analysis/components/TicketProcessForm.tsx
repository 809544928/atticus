import { Button, Form, Select, Spin, Switch, message } from 'ant-design-vue';
import type { FormInstance } from 'ant-design-vue';
import { defineComponent, PropType, ref, watch } from 'vue';

import AlertAnalysisResource from '@/resources/alert-analysis';
import { styles } from '../styles';

import TicketRichTextEditor from './TicketRichTextEditor';
import type { TicketDetail, TicketFormData } from './type';


const defaultFormData: TicketFormData = {
  desc: '',
  tags: [],
  reason: '',
  reach: '',
  processing: '',
  handler: [],
  futurePlans: '',
  enableNotify: true,
};

export default defineComponent({
  name: 'TicketProcessForm',
  props: {
    ticketId: {
      type: String,
      default: null,
    },
    ticketDetail: {
      type: Object as PropType<TicketDetail | null>,
      default: null,
    },
    ticketDetailLoading: {
      type: Boolean,
      default: false,
    },
  },
  emits: ['submitSuccess', 'refreshTicketDetail'],
  setup(props, { emit, expose }) {
    const formData = ref<TicketFormData>({ ...defaultFormData });
    const formRef = ref<FormInstance>();
    const submitting = ref(false);
    const fileUrlMap = ref<Record<string, string>>({});
    const groupId = ref<string>('');

    const reasonTagOptions = ref<Array<{ label: string; value: string }>>([]);
    const reasonTagsLoading = ref(false);

    const employeeOptions = ref<Array<{ label: string; value: string }>>([]);
    const employeesLoading = ref(false);

    const fetchEmployees = async () => {
      employeesLoading.value = true;
      try {
        const res = await AlertAnalysisResource.listEmployees({
          hideLoading: true,
        });
        const body = res?.data?.body ?? res?.data ?? {};
        const list = Array.isArray(body.data) ? body.data : [];
        employeeOptions.value = list.map((e: { id: string; name: string; mail?: string }) => ({
          label: e.name,
          value: e.mail,
        }));
      } catch {
        employeeOptions.value = [];
      } finally {
        employeesLoading.value = false;
      }
    };

    const fetchReasonTags = async (gid: string) => {
      if (!gid) return;
      reasonTagsLoading.value = true;
      try {
        const {data: {body: {data}}} = await AlertAnalysisResource.getReasonTags({
          params: { groupIds: gid },
          hideLoading: true,
        });
        reasonTagOptions.value = data.map((tag: string) => ({
          label: tag,
          value: tag,
        }));
      } catch {
        reasonTagOptions.value = [];
      } finally {
        reasonTagsLoading.value = false;
      }
    };


    /** 恢复为详情接口数据：由父组件重新请求 getTicketDetail，watch(ticketDetail) 会写回表单 */
    const resetForm = () => {
      if (!props.ticketId) {
        return;
      }
      emit('refreshTicketDetail');
    };

    // 供父组件调用的方法
    const getFormData = () => {
      return { ...formData.value };
    };

    const updateFormData = (data: Partial<TicketFormData>) => {
      formData.value = {
        ...formData.value,
        ...data,
      };
    };

    const getReasonTagValues = () => {
      return reasonTagOptions.value.map((opt) => opt.value);
    };

    const handleSubmit = async () => {
      if (!props.ticketId) {
        message.warning('请先选择工单');
        return;
      }
      try {
        await formRef.value?.validate();
      } catch {
        return;
      }
      submitting.value = true;
      try {
        const params: Record<string, unknown> = {
          ...props.ticketDetail,
          ticketId: String(props.ticketId),
          ...formData.value,
          fileUrlMap: fileUrlMap.value,
        };

        ['desc', 'reason', 'reach', 'processing', 'futurePlans'].forEach((field) => {
          const value = params[field];
          if (typeof value === 'string') {
            params[field] = value.replaceAll('&nbsp;', ' ');
          }
        });

        const res = await AlertAnalysisResource.processTicket(params);
        const body = res?.data?.body;
        if (body) {
          message.success('操作成功');
          emit('submitSuccess');
        }
      } catch (e) {
        console.error('Failed to submit ticket form:', e);
        message.error('提交失败，请重试');
      } finally {
        submitting.value = false;
      }
    };

    watch(
      () => props.ticketDetail,
      (detail) => {
        if (detail) {
          formData.value = {
            ...detail,
          } as TicketFormData;
          fileUrlMap.value = detail.fileUrlMap || {};
          groupId.value = detail.groupId || '';
          
          if (detail.groupId) {
            fetchReasonTags(detail.groupId);
          }
          
          // 只在首次有数据且员工列表为空时加载
          if (employeeOptions.value.length === 0) {
            fetchEmployees();
          }
        } else {
          formData.value = { ...defaultFormData };
          fileUrlMap.value = {};
          groupId.value = '';
        }
      },
      { immediate: true },
    );

    expose({
      getFormData,
      updateFormData,
      getReasonTagValues,
    });

    return () => (
      <div style={{ ...styles.detailBody }} >
        <Spin spinning={props.ticketDetailLoading} >
          <div class=" mx-auto p-7 shadow-sm bg-white" style={{ ...styles.borderRadiusLg }}>
            <Form ref={formRef} model={formData.value} layout="vertical" labelCol={{ span: 24 }}>
              <Form.Item label="问题描述">
                <TicketRichTextEditor
                  value={formData.value.desc}
                  onChange={(storage: string) => {
                    formData.value.desc = storage;
                  }}
                  placeholder="请输入问题描述"
                  height="150px"
                  fileUrlMap={fileUrlMap}
                />
              </Form.Item>

              <Form.Item label="报警原因Labels">
                <Select
                  v-model:value={formData.value.tags}
                  mode="tags"
                  placeholder="请输入或选择报警原因标签"
                  class="w-full"
                  allowClear
                  tokenSeparators={[',']}
                  loading={reasonTagsLoading.value}
                  options={reasonTagOptions.value}
                  showSearch
                  optionFilterProp="label"
                />
              </Form.Item>

              <Form.Item label="报警原因">
                <TicketRichTextEditor
                  value={formData.value.reason}
                  onChange={(storage: string) => {
                    formData.value.reason = storage;
                  }}
                  placeholder="请输入报警原因"
                  height="150px"
                  fileUrlMap={fileUrlMap}
                />
              </Form.Item>

              <Form.Item label="影响范围">
                <TicketRichTextEditor
                  value={formData.value.reach}
                  onChange={(storage: string) => {
                    formData.value.reach = storage;
                  }}
                  placeholder="请输入影响范围"
                  height="120px"
                  fileUrlMap={fileUrlMap}
                />
              </Form.Item>

              <Form.Item label="处理过程">
                <TicketRichTextEditor
                  value={formData.value.processing}
                  onChange={(storage: string) => {
                    formData.value.processing = storage;
                  }}
                  placeholder="请输入处理过程"
                  height="180px"
                  fileUrlMap={fileUrlMap}
                />
              </Form.Item>

              <Form.Item
                label="处理人"
                name="handler"
                rules={[
                  {
                    required: true,
                    type: 'array',
                    min: 1,
                    message: '请选择处理人',
                  },
                ]}
              >
                <Select
                  v-model:value={formData.value.handler}
                  mode="multiple"
                  placeholder="请选择处理人"
                  class="w-full"
                  loading={employeesLoading.value}
                  options={employeeOptions.value}
                  allowClear
                  showSearch
                  optionFilterProp="label"
                  filterOption={(input: string, opt: unknown) => {
                    const o = opt as { label?: string; value?: string } | undefined;
                    const label = (o?.label ?? '').toLowerCase();
                    const value = (o?.value ?? '').toString().toLowerCase();
                    const kw = input.trim().toLowerCase();
                    return !kw || label.includes(kw) || value.includes(kw);
                  }}
                />
              </Form.Item>

              <Form.Item label="改进计划">
                <TicketRichTextEditor
                  value={formData.value.futurePlans}
                  onChange={(storage: string) => {
                    formData.value.futurePlans = storage;
                  }}
                  placeholder="请输入改进计划"
                  height="150px"
                  fileUrlMap={fileUrlMap}
                />
              </Form.Item>

              <Form.Item label="是否发送到告警组">
                <Switch
                  v-model:checked={formData.value.enableNotify}
                  checkedChildren="是"
                  unCheckedChildren="否"
                />
              </Form.Item>
            </Form>

            <div class="flex justify-center gap-3 mt-6 pt-5 border-t border-slate-200">
              <Button onClick={resetForm}>重置</Button>
              <Button type="primary" loading={submitting.value} onClick={handleSubmit}>
                提交
              </Button>
            </div>
          </div>
        </Spin>
      </div>
    );
  },
});
