/**
 * 添加 MCP 服务弹窗：从 ai-hub 拉全量列表（仅展示有权限的）+ 本地搜索 + 多选添加。
 * 纯展示组件，state / 选择逻辑由父级注入。
 */
import { Empty, Input, Modal, Spin } from 'ant-design-vue';
import { defineComponent } from 'vue';
import type { PropType } from 'vue';

import type { McpServerListItem } from './mcp-types';

export interface McpAddModalState {
  visible: boolean;
  loading: boolean;
  list: McpServerListItem[];
  keyword: string;
  selectedIds: string[];
}

export default defineComponent({
  name: 'McpAddModal',
  props: {
    state: { type: Object as PropType<McpAddModalState>, required: true },
    filterListByKeyword: {
      type: Function as PropType<(list: McpServerListItem[], kw: string) => McpServerListItem[]>,
      required: true,
    },
    getItemId: {
      type: Function as PropType<(x: McpServerListItem) => string>,
      required: true,
    },
    isAlreadyAdded: {
      type: Function as PropType<(x: McpServerListItem) => boolean>,
      required: true,
    },
    onToggle: {
      type: Function as PropType<(x: McpServerListItem) => void>,
      required: true,
    },
    onConfirm: {
      type: Function as PropType<() => void>,
      required: true,
    },
    onSwitchToManual: {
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
          title='添加 MCP 服务'
          onCancel={() => {
            st.visible = false;
            st.selectedIds = [];
          }}
          onOk={props.onConfirm}
          okText={
            st.selectedIds.length > 0
              ? `添加（已选 ${st.selectedIds.length} 项）`
              : '添加'
          }
          cancelText='取消'
          width={560}
          okButtonProps={{ disabled: st.selectedIds.length === 0 }}
        >
          <div style={{ marginBottom: '12px' }}>
            <Input
              allowClear
              placeholder='搜索 MCP 名称或描述'
              value={st.keyword}
              onInput={(e: any) => {
                st.keyword = e.target?.value ?? '';
              }}
              style={{ width: '100%' }}
            />
          </div>
          {st.loading ? (
            <div style={{ textAlign: 'center', padding: '40px 0' }}>
              <Spin />
              <div
                style={{ marginTop: '8px', color: '#8c8c8c', fontSize: '13px' }}
              >
                加载中…
              </div>
            </div>
          ) : (
            (() => {
              const filteredList = props.filterListByKeyword(st.list, st.keyword);
              if (filteredList.length === 0) {
                return (
                  <Empty
                    description={
                      st.list.length === 0
                        ? '暂无数据或请检查登录与权限'
                        : '无匹配结果'
                    }
                    style={{ padding: '24px 0' }}
                  />
                );
              }
              return (
                <div
                  style={{
                    border: '1px solid var(--color-border)',
                    borderRadius: '8px',
                    maxHeight: '360px',
                    overflowY: 'auto',
                  }}
                >
                  {filteredList.map((x: McpServerListItem) => {
                    const info = x.serverInfo || ({} as any);
                    const id = props.getItemId(x);
                    const alreadyAdded = props.isAlreadyAdded(x);
                    const isSelected =
                      !alreadyAdded && id && st.selectedIds.includes(id);
                    return (
                      <div
                        key={id || info.name}
                        role='button'
                        tabindex={alreadyAdded ? undefined : 0}
                        onClick={() => props.onToggle(x)}
                        onKeydown={(e: KeyboardEvent) => {
                          if (
                            !alreadyAdded &&
                            (e.key === 'Enter' || e.key === ' ')
                          ) {
                            e.preventDefault();
                            props.onToggle(x);
                          }
                        }}
                        style={{
                          padding: '12px 14px',
                          borderBottom: '1px solid var(--color-border)',
                          cursor: alreadyAdded ? 'not-allowed' : 'pointer',
                          backgroundColor: isSelected
                            ? 'rgba(0,206,201,0.12)'
                            : alreadyAdded
                            ? 'rgba(0,0,0,0.02)'
                            : 'transparent',
                          outline: 'none',
                          opacity: alreadyAdded ? 0.7 : 1,
                        }}
                      >
                        <div
                          style={{
                            display: 'flex',
                            alignItems: 'flex-start',
                            gap: '10px',
                          }}
                        >
                          <span
                            style={{
                              flexShrink: 0,
                              width: '18px',
                              height: '18px',
                              marginTop: '2px',
                              border: `2px solid ${
                                isSelected ? 'var(--color-teal)' : '#d9d9d9'
                              }`,
                              borderRadius: '4px',
                              backgroundColor: isSelected
                                ? 'var(--color-teal)'
                                : 'transparent',
                            }}
                          />
                          <div style={{ flex: 1, minWidth: 0 }}>
                            <div
                              style={{
                                display: 'flex',
                                alignItems: 'center',
                                gap: '8px',
                                flexWrap: 'wrap',
                              }}
                            >
                              <span
                                style={{
                                  fontWeight: '600',
                                  fontSize: '14px',
                                  color: alreadyAdded
                                    ? 'var(--color-gray)'
                                    : 'var(--color-black)',
                                }}
                              >
                                {info.title || info.name || '—'}
                              </span>
                              {alreadyAdded && (
                                <span
                                  style={{
                                    fontSize: '12px',
                                    color: '#8c8c8c',
                                    padding: '0 6px',
                                    background: '#f0f0f0',
                                    borderRadius: '4px',
                                  }}
                                >
                                  已添加
                                </span>
                              )}
                            </div>
                            {info.description && (
                              <div
                                style={{
                                  fontSize: '12px',
                                  color: '#8c8c8c',
                                  marginTop: '4px',
                                  lineHeight: 1.4,
                                }}
                              >
                                {info.description}
                              </div>
                            )}
                          </div>
                        </div>
                      </div>
                    );
                  })}
                </div>
              );
            })()
          )}
          <div style={{ marginTop: '12px', textAlign: 'center' }}>
            <a
              href='#'
              onClick={(e: MouseEvent) => {
                e.preventDefault();
                st.visible = false;
                st.selectedIds = [];
                props.onSwitchToManual();
              }}
              style={{ fontSize: '13px', color: 'var(--color-teal)' }}
            >
              或 手动填写 JSON
            </a>
          </div>
        </Modal>
      );
    };
  },
});
