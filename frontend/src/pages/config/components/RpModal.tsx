/**
 * Retention Policy 选择弹窗：InfluxDB 自动发现字段前先确认 RP。
 * 纯展示组件，state 由父级 reactive() 持有并透传。
 */
import { Modal, Select, Spin } from 'ant-design-vue';
import { defineComponent } from 'vue';
import type { PropType } from 'vue';

export interface RpModalState {
  visible: boolean;
  loading: boolean;
  policies: { name: string; duration: string; is_default: boolean }[];
  selectedRp: string;
}

export default defineComponent({
  name: 'RpModal',
  props: {
    state: {
      type: Object as PropType<RpModalState>,
      required: true,
    },
    onConfirm: {
      type: Function as PropType<() => void>,
      required: true,
    },
  },
  setup(props) {
    return () => (
      <Modal
        open={props.state.visible}
        title='选择 Retention Policy'
        onCancel={() => {
          props.state.visible = false;
        }}
        onOk={props.onConfirm}
        okButtonProps={{ disabled: !props.state.selectedRp }}
        okText='发现字段'
        cancelText='取消'
        width={480}
      >
        {props.state.loading ? (
          <div style={{ textAlign: 'center', padding: '40px 0' }}>
            <Spin />
            <div
              style={{
                marginTop: '12px',
                color: '#8c8c8c',
                fontSize: '13px',
              }}
            >
              正在查询 Retention Policies…
            </div>
          </div>
        ) : props.state.policies.length > 0 ? (
          <div>
            <div
              style={{
                marginBottom: '12px',
                color: '#8c8c8c',
                fontSize: '13px',
              }}
            >
              InfluxDB 数据存储在不同的 Retention Policy 下，请选择要查询的
              RP：
            </div>
            <Select
              placeholder='选择 Retention Policy'
              style={{ width: '100%' }}
              size='large'
              value={props.state.selectedRp || undefined}
              onChange={(v: any) => {
                props.state.selectedRp = String(v);
              }}
              options={props.state.policies.map((rp) => ({
                value: rp.name,
                label: `${rp.name}${rp.is_default ? ' [默认]' : ''}`,
              }))}
            />
          </div>
        ) : (
          <div
            style={{
              textAlign: 'center',
              padding: '24px 0',
              color: '#8c8c8c',
              fontSize: '13px',
            }}
          >
            未发现 Retention Policy
          </div>
        )}
      </Modal>
    );
  },
});
