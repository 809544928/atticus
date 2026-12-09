/**
 * 添加 External Skill 弹窗：从 ai-hub plaza 拉授权列表 + 关键词搜索 + 多选添加。
 */
import { Empty, Input, Modal, Spin, Tooltip } from 'ant-design-vue';
import { defineComponent } from 'vue';
import type { PropType } from 'vue';

import type { SkillListItem } from './mcp-types';

export interface SkillAddModalState {
  visible: boolean;
  loading: boolean;
  list: SkillListItem[];
  total: number;
  keyword: string;
  selectedIds: string[];
  adding: boolean;
  searchTimer: ReturnType<typeof setTimeout> | null;
}

export default defineComponent({
  name: 'SkillAddModal',
  props: {
    state: { type: Object as PropType<SkillAddModalState>, required: true },
    onKeywordInput: {
      type: Function as PropType<(raw: string) => void>,
      required: true,
    },
    isAlreadyAdded: {
      type: Function as PropType<(itemId: string) => boolean>,
      required: true,
    },
    onToggle: {
      type: Function as PropType<(x: SkillListItem) => void>,
      required: true,
    },
    onConfirm: {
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
          title='添加外部 Skill'
          onCancel={() => {
            if (st.adding) return;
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
          width={640}
          confirmLoading={st.adding}
          okButtonProps={{
            disabled: st.selectedIds.length === 0 || st.adding,
          }}
        >
          <div style={{ marginBottom: '12px' }}>
            <Input
              allowClear
              placeholder='搜索 Skill 名称、描述或作者'
              value={st.keyword}
              onInput={(e: any) => props.onKeywordInput(e.target?.value ?? '')}
              style={{ width: '100%' }}
            />
            {/* 计数提示：只展示用户能添加的数量（不暴露 ai-hub 内部未授权状态）。
                单页 list 拉满（== 15）→ 提示「可能还有更多，请用更精确关键词」。 */}
            {!st.loading && st.list.length > 0 ? (
              <div
                style={{
                  marginTop: '6px',
                  fontSize: '12px',
                  color: '#8c8c8c',
                }}
              >
                {st.keyword.trim()
                  ? `找到 ${st.list.length} 个匹配的可用 Skill${
                      st.list.length >= 15
                        ? '（可能还有更多，请用更精确关键词）'
                        : ''
                    }`
                  : `已加载 ${st.list.length} 个授权 Skill${
                      st.list.length >= 15 ? ' ─ 用关键词搜索其它' : ''
                    }`}
              </div>
            ) : null}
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
              if (st.list.length === 0) {
                return (
                  <Empty
                    description={
                      st.keyword.trim()
                        ? `未找到匹配 "${st.keyword.trim()}" 的 Skill ─ 换个关键词试试`
                        : '暂无可用 Skill，请确认你已在 ai-hub 上授权过该资源'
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
                    maxHeight: '420px',
                    overflowY: 'auto',
                  }}
                >
                  {st.list.map((x: SkillListItem) => {
                    const id = x.itemId;
                    const alreadyAdded = props.isAlreadyAdded(id);
                    const isSelected =
                      !alreadyAdded && id && st.selectedIds.includes(id);
                    return (
                      <div
                        key={id || x.name}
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
                            ? 'rgba(250, 173, 20, 0.12)'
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
                                isSelected ? '#faad14' : '#d9d9d9'
                              }`,
                              borderRadius: '4px',
                              backgroundColor: isSelected
                                ? '#faad14'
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
                                {x.name || '—'}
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
                              {x.repositoryName && (
                                <Tooltip title={`仓库：${x.repositoryName}`}>
                                  <span
                                    style={{
                                      fontSize: '11px',
                                      color: '#8c8c8c',
                                      padding: '0 6px',
                                      background: '#fafafa',
                                      borderRadius: '4px',
                                    }}
                                  >
                                    {x.repositoryName}
                                  </span>
                                </Tooltip>
                              )}
                              {Array.isArray(x.authors) &&
                                x.authors.length > 0 && (
                                  <span
                                    style={{
                                      fontSize: '11px',
                                      color: '#8c8c8c',
                                    }}
                                  >
                                    @{x.authors[0]}
                                  </span>
                                )}
                            </div>
                            {x.description && (
                              <div
                                style={{
                                  fontSize: '12px',
                                  color: '#8c8c8c',
                                  marginTop: '4px',
                                  lineHeight: 1.4,
                                }}
                              >
                                {x.description}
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
          <div
            style={{ marginTop: '12px', fontSize: '12px', color: '#8c8c8c' }}
          >
            添加时会自动校验：YAML frontmatter / 体积 / 脚本拦截 / 依赖 MCP
            满足情况。 校验失败会逐条提示，已添加项不会被影响。
          </div>
        </Modal>
      );
    };
  },
});
