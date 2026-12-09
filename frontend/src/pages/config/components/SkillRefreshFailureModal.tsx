/**
 * Skill 刷新失效弹窗（设计 §8.4）：上游 ai-hub / GitLab 404 时弹出，
 * 让用户在「继续用当前版本」「从本 Agent 删除」之间选择。
 */
import { WarningOutlined } from '@ant-design/icons-vue';
import { Button, Modal, Tag } from 'ant-design-vue';
import { defineComponent } from 'vue';
import type { PropType } from 'vue';

export interface SkillRefreshFailureModalState {
  visible: boolean;
  itemId: string;
  name: string;
  currentSha: string;
  verifiedAt: string;
  errorCode: string;
  errorMessage: string;
  /** 该项在 external_skills 数组中的下标，关联到「从本 Agent 删除」操作。 */
  indexInList: number;
}

export default defineComponent({
  name: 'SkillRefreshFailureModal',
  props: {
    state: {
      type: Object as PropType<SkillRefreshFailureModalState>,
      required: true,
    },
    onConfirmRemove: {
      type: Function as PropType<() => void>,
      required: true,
    },
  },
  setup(props) {
    return () => {
      const st = props.state;
      return (
        <Modal
          open={st.visible}
          title={
            <span>
              <WarningOutlined
                style={{ color: '#faad14', marginRight: '6px' }}
              />
              该 Skill 在上游已失效
            </span>
          }
          onCancel={() => {
            st.visible = false;
          }}
          footer={
            <div
              style={{
                display: 'flex',
                gap: '8px',
                justifyContent: 'flex-end',
              }}
            >
              <Button
                type='primary'
                onClick={() => {
                  st.visible = false;
                }}
              >
                继续用当前版本
              </Button>
              <Button danger onClick={props.onConfirmRemove}>
                从本 Agent 删除
              </Button>
            </div>
          }
          width={520}
        >
          <div style={{ marginBottom: '12px', color: '#595959' }}>
            <Tag color='warning' style={{ marginRight: '6px' }}>
              {st.name}
            </Tag>
            {st.errorMessage}
          </div>
          <div
            style={{
              padding: '12px',
              backgroundColor: '#fafafa',
              borderRadius: '6px',
              fontSize: '13px',
              color: '#595959',
            }}
          >
            <div
              style={{
                marginBottom: '6px',
                color: '#8c8c8c',
                fontSize: '12px',
              }}
            >
              当前版本（运行期仍可用）
            </div>
            <div style={{ display: 'flex', gap: '8px', alignItems: 'center' }}>
              <span
                style={{
                  fontFamily: "'SF Mono', 'Fira Code', monospace",
                  fontSize: '12px',
                }}
              >
                sha {(st.currentSha || '').slice(0, 7) || '—'}
              </span>
              <span style={{ fontSize: '12px', color: '#8c8c8c' }}>
                · 当时校验通过的版本会持续可用，OSS 内容不受上游变更影响
              </span>
            </div>
          </div>
          <div
            style={{ marginTop: '12px', fontSize: '12px', color: '#8c8c8c' }}
          >
            说明：外部 Skill 不会被动失效；只有你主动「刷新」才会查上游可达性。
            选择「继续用当前版本」可保留本次刷新前的状态；选择「从本 Agent
            删除」会从当前 Agent 移除该 Skill 引用。
          </div>
        </Modal>
      );
    };
  },
});
