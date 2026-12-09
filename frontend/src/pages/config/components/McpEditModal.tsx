/**
 * MCP 服务配置弹窗：编辑已有项 / 手动新增，统一以 JSON 文本承载
 * （MCP 字段不固定，JSON 编辑最贴合后端契约）。
 */
import { Input, Modal } from 'ant-design-vue';
import { defineComponent } from 'vue';
import type { PropType } from 'vue';

export interface McpEditModalState {
  visible: boolean;
  jsonText: string;
  jsonError: string;
  /** -1 表示新增，>= 0 表示编辑指定索引的项。 */
  editingIndex: number;
}

const PLACEHOLDER =
  '{\n  "mcpServers": {\n    "服务名1": {\n      "type": "streamableHttp",\n      "url": "https://..."\n    },\n    "服务名2": {\n      "url": "https://...",\n      "type": "streamableHttp"\n    }\n  }\n}\n\n支持填写一个或多个服务。必需字段：type（类型）、url（服务地址）。';

export default defineComponent({
  name: 'McpEditModal',
  props: {
    state: { type: Object as PropType<McpEditModalState>, required: true },
    onSave: { type: Function as PropType<() => void>, required: true },
  },
  setup(props) {
    return () => {
      const st = props.state;
      const isEdit = st.editingIndex >= 0;
      return (
        <Modal
          open={st.visible}
          title={isEdit ? '编辑 MCP 服务' : '添加 MCP 服务（手动填写）'}
          onCancel={() => {
            st.visible = false;
            st.jsonError = '';
          }}
          onOk={props.onSave}
          okText={isEdit ? '保存' : '添加'}
          cancelText='取消'
          width={640}
        >
          <Input.TextArea
            value={st.jsonText}
            onChange={(e: any) => {
              st.jsonText = e.target.value;
              st.jsonError = '';
            }}
            placeholder={PLACEHOLDER}
            rows={16}
            style={{
              fontFamily: "'SF Mono', 'Fira Code', 'Consolas', monospace",
              fontSize: '12px',
            }}
          />
          {st.jsonError && (
            <div
              style={{
                marginTop: '8px',
                color: 'var(--color-error)',
                fontSize: '13px',
              }}
            >
              {st.jsonError}
            </div>
          )}
        </Modal>
      );
    };
  },
});
