import {
  DislikeFilled,
  DislikeOutlined,
  LikeFilled,
  LikeOutlined,
} from '@ant-design/icons-vue';
import { Button, message, Tooltip } from 'ant-design-vue';
import { defineComponent, PropType, ref, watch } from 'vue';

import ReportResource from '@/resources/report';

type FbValue = 'useful' | 'not_useful' | 'none';

/**
 * 报告反馈按钮（👍/👎），视觉与 alert-analysis 页对齐。
 * 调 POST /atticus/reports/{reportId}/feedback；再次点击同样的值视为取消（写 none）。
 */
export default defineComponent({
  name: 'ReportFeedbackButtons',
  props: {
    reportId: { type: String as PropType<string | null | undefined>, default: '' },
    feedback: { type: String as PropType<string | null | undefined>, default: '' },
    currentUserMail: { type: String, default: '' },
  },
  emits: ['change'],
  setup(props, { emit }) {
    const local = ref<string | null>(props.feedback || null);
    const loading = ref(false);

    watch(
      () => props.feedback,
      (v) => {
        local.value = v || null;
      },
    );

    const submit = async (kind: 'useful' | 'not_useful') => {
      if (!props.reportId || loading.value) return;
      const prev = local.value;
      const next: FbValue = prev === kind ? 'none' : kind;
      const optimistic = next === 'none' ? null : next;
      local.value = optimistic;
      loading.value = true;
      try {
        await ReportResource.reportFeedback({
          reportId: props.reportId,
          feedback: next,
          feedbackBy: props.currentUserMail || '',
          hideLoading: true,
        });
        emit('change', optimistic);
        message.success(next === 'none' ? '已取消反馈' : next === 'useful' ? '感谢反馈' : '已记录');
      } catch {
        local.value = prev;
        message.error('反馈失败，请稍后再试');
      } finally {
        loading.value = false;
      }
    };

    return () => {
      if (!props.reportId) return null;
      const fb = local.value;
      const isUseful = fb === 'useful';
      const isNotUseful = fb === 'not_useful';
      return (
        <span
          class="atk-rfb"
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            gap: '2px',
            border: '1px solid #e8e8e8',
            borderRadius: '4px',
            padding: '0 2px',
            height: '24px',
          }}
        >
          <Tooltip title={isUseful ? '取消有用' : '有用'}>
            <Button
              size="small"
              type="text"
              loading={loading.value}
              style={{
                padding: '0 6px',
                height: '22px',
                lineHeight: '22px',
                color: isUseful ? '#52c41a' : '#8c8c8c',
              }}
              onClick={(ev: Event) => { ev.stopPropagation(); submit('useful'); }}
            >
              {isUseful ? <LikeFilled /> : <LikeOutlined />}
            </Button>
          </Tooltip>
          <span style={{ width: '1px', height: '14px', background: '#e8e8e8' }} />
          <Tooltip title={isNotUseful ? '取消' : '待改进'}>
            <Button
              size="small"
              type="text"
              loading={loading.value}
              style={{
                padding: '0 6px',
                height: '22px',
                lineHeight: '22px',
                color: isNotUseful ? '#fa8c16' : '#8c8c8c',
              }}
              onClick={(ev: Event) => { ev.stopPropagation(); submit('not_useful'); }}
            >
              {isNotUseful ? <DislikeFilled /> : <DislikeOutlined />}
            </Button>
          </Tooltip>
        </span>
      );
    };
  },
});
