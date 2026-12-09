/**
 * Skill 详情弹窗：点击已添加卡片时打开，展示 OSS 中固化版本的 SKILL.md。
 * 数据源是 add 时锁定的 commit_sha，所以即便上游 ai-hub 变化也能稳定还原。
 */
import { BookOutlined } from '@ant-design/icons-vue';
import { Modal, Spin, Tooltip } from 'ant-design-vue';
import { Marked } from 'marked';
import { defineComponent } from 'vue';
import type { PropType } from 'vue';

const skillMarked = new Marked({ breaks: true, gfm: true });
const renderMd = (md: string): string => {
  const html = skillMarked.parse(md || '');
  return typeof html === 'string' ? html : '';
};

export interface SkillDetailModalState {
  visible: boolean;
  loading: boolean;
  itemId: string;
  commitSha: string;
  name: string;
  description: string;
  content: string;
  bodySize: number;
  branch: string;
  repositoryUrl: string;
  mcpTools: string[];
  errorLabel: string;
  errorDetail: string;
  verificationStatus: 'verifying' | 'verified' | 'rejected';
  verificationReason: string;
  mcpResolved: Array<{ tool: string; server: string }>;
  mcpMissing: string[];
}

export default defineComponent({
  name: 'SkillDetailModal',
  props: {
    state: { type: Object as PropType<SkillDetailModalState>, required: true },
  },
  setup(props) {
    return () => {
      const st = props.state;
      return (
        <Modal
          open={st.visible}
          title={
            <span style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
              <BookOutlined style={{ color: '#00cec9' }} />
              <span>{st.name || st.itemId}</span>
              {st.commitSha ? (
                <Tooltip title={`commit_sha: ${st.commitSha}`}>
                  <span
                    style={{
                      fontFamily:
                        "'SF Mono', 'Fira Code', 'Consolas', monospace",
                      fontSize: '12px',
                      color: '#8c8c8c',
                      fontWeight: 'normal',
                    }}
                  >
                    sha {st.commitSha.slice(0, 7)}
                  </span>
                </Tooltip>
              ) : null}
            </span>
          }
          width={820}
          footer={null}
          onCancel={() => {
            st.visible = false;
          }}
          destroyOnClose
        >
          <div>
            {/* 校验状态条：verifying / rejected 时给醒目提示；verified 不显示 */}
            {st.verificationStatus === 'verifying' ? (
              <div
                style={{
                  marginBottom: '12px',
                  padding: '10px 12px',
                  border: '1px dashed rgba(140, 140, 140, 0.55)',
                  borderRadius: '6px',
                  backgroundColor: 'rgba(140, 140, 140, 0.06)',
                  color: '#595959',
                  fontSize: '13px',
                }}
              >
                <b>校验中</b> ─ LLM 正在后台审计 SKILL.md 内容安全与 MCP 依赖，请稍后刷新页面查看结果。
              </div>
            ) : null}
            {st.verificationStatus === 'rejected' ? (
              <div
                style={{
                  marginBottom: '12px',
                  padding: '10px 12px',
                  border: '1px solid rgba(245, 34, 45, 0.35)',
                  borderRadius: '6px',
                  backgroundColor: 'rgba(245, 34, 45, 0.04)',
                  color: '#cf1322',
                  fontSize: '13px',
                  lineHeight: 1.6,
                }}
              >
                <div style={{ fontWeight: 600, marginBottom: '4px' }}>
                  已屏蔽：LLM 校验未通过
                </div>
                {st.verificationReason ? (
                  <div style={{ whiteSpace: 'pre-wrap' }}>
                    {st.verificationReason}
                  </div>
                ) : null}
                {st.mcpMissing.length > 0 ? (
                  <div style={{ marginTop: '6px' }}>
                    缺失依赖 MCP：
                    {st.mcpMissing.join('、')}
                  </div>
                ) : null}
              </div>
            ) : null}
            {st.verificationStatus === 'verified' ? (
              <div
                style={{
                  marginBottom: '12px',
                  padding: '10px 12px',
                  border: '1px solid rgba(82, 196, 26, 0.35)',
                  borderRadius: '6px',
                  backgroundColor: 'rgba(82, 196, 26, 0.06)',
                  color: '#389e0d',
                  fontSize: '13px',
                }}
              >
                <b>生效中</b> ─ LLM 校验已通过，本 skill 已对当前 agent 可见。
              </div>
            ) : null}

            {/* 元数据区：description / branch / repo / mcp 依赖 / OSS 大小 */}
            {st.description ? (
              <div
                style={{
                  marginBottom: '12px',
                  color: '#595959',
                  fontSize: '13px',
                  lineHeight: 1.6,
                }}
              >
                {st.description}
              </div>
            ) : null}
            <div
              style={{
                marginBottom: '14px',
                display: 'flex',
                flexWrap: 'wrap',
                gap: '6px 10px',
                fontSize: '12px',
                color: '#8c8c8c',
              }}
            >
              {st.branch ? <span>分支：{st.branch}</span> : null}
              {st.repositoryUrl ? (
                <a
                  href={st.repositoryUrl}
                  target='_blank'
                  rel='noreferrer'
                  style={{ color: '#1677ff' }}
                >
                  仓库 ↗
                </a>
              ) : null}
              {st.bodySize > 0 ? (
                <span>正文 {(st.bodySize / 1024).toFixed(1)} KB</span>
              ) : null}
              {st.mcpTools.length > 0 ? (
                <Tooltip title={`依赖 MCP 工具：${st.mcpTools.join('、')}`}>
                  <span>依赖 MCP 工具 × {st.mcpTools.length}</span>
                </Tooltip>
              ) : null}
              {st.mcpResolved.length > 0 ? (
                <Tooltip
                  title={
                    <div style={{ whiteSpace: 'pre-wrap' }}>
                      {st.mcpResolved
                        .map((r) => `${r.tool} ← ${r.server}`)
                        .join('\n')}
                    </div>
                  }
                >
                  <span style={{ color: '#52c41a' }}>
                    已匹配 {st.mcpResolved.length} 项依赖
                  </span>
                </Tooltip>
              ) : null}
            </div>

            {/* 主体：loading / error / markdown 三态 */}
            {st.loading ? (
              <div
                style={{
                  minHeight: '240px',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                }}
              >
                <Spin tip='正在读取 SKILL.md ...' />
              </div>
            ) : st.errorLabel ? (
              <div
                style={{
                  padding: '16px',
                  border: '1px solid rgba(255,77,79,0.35)',
                  borderRadius: '8px',
                  backgroundColor: 'rgba(255,77,79,0.04)',
                  color: '#d4380d',
                }}
              >
                <div style={{ fontWeight: 600, marginBottom: '6px' }}>
                  {st.errorLabel}
                </div>
                <div style={{ fontSize: '13px', color: '#595959' }}>
                  {st.errorDetail}
                </div>
              </div>
            ) : !st.content.trim() ? (
              <div
                style={{
                  padding: '24px',
                  textAlign: 'center',
                  border: '1px dashed var(--color-border)',
                  borderRadius: '8px',
                  backgroundColor: '#fafafa',
                  color: '#8c8c8c',
                  fontSize: '13px',
                }}
              >
                SKILL.md 内容为空
              </div>
            ) : (
              <div
                class='markdown-body'
                style={{
                  maxHeight: '60vh',
                  overflowY: 'auto',
                  padding: '14px 16px',
                  border: '1px solid var(--color-border)',
                  borderRadius: '8px',
                  backgroundColor: '#fafafa',
                  fontSize: '13px',
                  lineHeight: 1.7,
                }}
                innerHTML={renderMd(st.content)}
              />
            )}
          </div>
        </Modal>
      );
    };
  },
});
