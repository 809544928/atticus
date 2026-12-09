/**
 * 字段导入选择弹窗：从数据源 discoverColumns 接口拉到的字段列表中多选导入。
 * 纯展示组件，state 由父级 reactive() 持有并透传。
 */
import { Checkbox, Modal, Spin } from 'ant-design-vue';
import { defineComponent } from 'vue';
import type { PropType } from 'vue';

export interface ColumnSelectModalState {
  visible: boolean;
  loading: boolean;
  columns: { name: string; type: string; selected: boolean }[];
  /** 'table' = 写入 activeTable.columns；'addTable' = 写入 addTable.columns。 */
  target: '' | 'table' | 'addTable';
}

export default defineComponent({
  name: 'ColumnSelectModal',
  props: {
    state: {
      type: Object as PropType<ColumnSelectModalState>,
      required: true,
    },
    onConfirm: {
      type: Function as PropType<() => void>,
      required: true,
    },
    onToggleAll: {
      type: Function as PropType<(checked: boolean) => void>,
      required: true,
    },
  },
  setup(props) {
    return () => {
      const st = props.state;
      const selectedCount = st.columns.filter((c) => c.selected).length;
      return (
        <Modal
          open={st.visible}
          title='选择要导入的字段'
          onCancel={() => {
            st.visible = false;
          }}
          onOk={props.onConfirm}
          okButtonProps={{
            disabled: st.columns.every((c) => !c.selected),
          }}
          okText={`确认导入${selectedCount > 0 ? ` (${selectedCount})` : ''}`}
          cancelText='取消'
          width={600}
        >
          {st.loading ? (
            <div style={{ textAlign: 'center', padding: '40px 0' }}>
              <Spin />
              <div
                style={{
                  marginTop: '12px',
                  color: '#8c8c8c',
                  fontSize: '13px',
                }}
              >
                正在发现字段…
              </div>
            </div>
          ) : st.columns.length > 0 ? (
            <div>
              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  marginBottom: '12px',
                }}
              >
                <span style={{ color: '#8c8c8c', fontSize: '13px' }}>
                  共发现 {st.columns.length} 个字段
                </span>
                <Checkbox
                  checked={st.columns.every((c) => c.selected)}
                  indeterminate={
                    st.columns.some((c) => c.selected) &&
                    !st.columns.every((c) => c.selected)
                  }
                  onChange={(e: any) => props.onToggleAll(e.target.checked)}
                >
                  全选
                </Checkbox>
              </div>
              <div
                style={{
                  border: '1px solid #e8e8e8',
                  borderRadius: '6px',
                  overflow: 'hidden',
                  maxHeight: '400px',
                  overflowY: 'auto',
                }}
              >
                <div
                  style={{
                    display: 'flex',
                    padding: '8px 12px',
                    backgroundColor: '#fafafa',
                    borderBottom: '1px solid #f0f0f0',
                    fontSize: '12px',
                    fontWeight: '500',
                    color: '#8c8c8c',
                  }}
                >
                  <span style={{ width: '36px', flexShrink: '0' }} />
                  <span style={{ flex: '1' }}>字段名</span>
                  <span style={{ width: '200px', flexShrink: '0' }}>类型</span>
                </div>
                {st.columns.map((col, idx) => (
                  <div
                    key={idx}
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      padding: '6px 12px',
                      borderBottom: '1px solid #f5f5f5',
                      fontSize: '13px',
                      cursor: 'pointer',
                      backgroundColor: col.selected
                        ? 'rgba(59,130,246,0.04)'
                        : 'transparent',
                      transition: 'background 0.1s',
                    }}
                    onClick={() => {
                      col.selected = !col.selected;
                    }}
                  >
                    <span style={{ width: '36px', flexShrink: '0' }}>
                      <Checkbox checked={col.selected} />
                    </span>
                    <span
                      style={{
                        flex: '1',
                        fontFamily:
                          "'SF Mono', 'Fira Code', 'Consolas', monospace",
                        fontWeight: '500',
                        fontSize: '12px',
                        color: '#262626',
                      }}
                    >
                      {col.name}
                    </span>
                    <span
                      style={{
                        width: '200px',
                        flexShrink: '0',
                        fontSize: '12px',
                        color: '#8c8c8c',
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                        whiteSpace: 'nowrap',
                      }}
                      title={col.type}
                    >
                      {col.type || '—'}
                    </span>
                  </div>
                ))}
              </div>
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
              未发现任何字段
            </div>
          )}
        </Modal>
      );
    };
  },
});
