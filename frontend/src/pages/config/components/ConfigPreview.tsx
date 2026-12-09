/**
 * ConfigPreview
 *
 * AI 模式下左侧的只读预览：展示 AI 已生成的 agent 配置快照。
 * 完全只读 — 不提供任何编辑入口；这正是 AI 模式的核心约束。
 *
 * 空态（尚未有任何字段被写入）显示一段引导，提示用户到右侧对话里
 * 描述需求。
 */

import {
  CloudServerOutlined,
  DatabaseOutlined,
  FormOutlined,
  RobotOutlined,
  SettingOutlined,
} from '@ant-design/icons-vue';
import { Empty, Tag } from 'ant-design-vue';
import { Marked } from 'marked';
import { computed, defineComponent } from 'vue';
import type { CSSProperties, PropType } from 'vue';

const marked = new Marked({ breaks: true, gfm: true });
const renderMarkdown = (md: string): string => {
  const html = marked.parse(md);
  return typeof html === 'string' ? html : '';
};

interface ColumnDef {
  name: string;
  type: string;
  description?: string;
}
interface TableDef {
  name: string;
  description?: string;
  columns?: ColumnDef[];
  retention_policy?: string;
}
interface DataSourceDef {
  name: string;
  type: string;
  description?: string;
  tables?: TableDef[];
}

export interface ConfigPreviewData {
  agent_name?: string;
  description?: string;
  feishu_root_link?: string;
  analysis_guidelines?: string;
  domain_knowledge?: string;
  metrics_sources?: DataSourceDef[];
  mcp_servers?: Array<{ name?: string; type?: string; url?: string; description?: string }>;
  /** 外部 skill 引用（设计 §6）；只取 name + description 用于预览展示。 */
  external_skills?: Array<{
    item_id?: string;
    commit_sha?: string;
    name?: string;
    description?: string;
    mcp_tools?: string[];
    mcp_servers_snapshot?: string[];
  }>;
}

const s: Record<string, CSSProperties> = {
  root: {
    display: 'flex',
    flexDirection: 'column',
    gap: '16px',
  },
  card: {
    backgroundColor: '#fff',
    borderRadius: '8px',
    border: '1px solid #f0f0f0',
    padding: '20px 24px',
  },
  cardHeader: {
    display: 'flex',
    alignItems: 'center',
    gap: '10px',
    marginBottom: '12px',
    fontSize: '14px',
    fontWeight: 600,
    color: '#1a1a2e',
  },
  cardIcon: {
    width: '28px',
    height: '28px',
    borderRadius: '6px',
    backgroundColor: '#f5f5f5',
    color: '#8c8c8c',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    fontSize: '14px',
    flexShrink: 0,
  },
  row: {
    display: 'flex',
    gap: '16px',
    fontSize: '13px',
    marginBottom: '8px',
  },
  label: {
    color: '#8c8c8c',
    minWidth: '84px',
    flexShrink: 0,
  },
  value: {
    color: '#1a1a2e',
    wordBreak: 'break-word',
    flex: 1,
  },
  muted: {
    color: '#bfbfbf',
    fontStyle: 'italic',
  },
  mdBlock: {
    fontSize: '13px',
    lineHeight: '1.75',
    color: '#1a1a2e',
    backgroundColor: '#fafafa',
    borderRadius: '6px',
    padding: '12px 14px',
  },
  subsection: {
    marginTop: '14px',
  },
  subsectionTitle: {
    display: 'flex',
    alignItems: 'center',
    gap: '8px',
    fontSize: '13px',
    fontWeight: 600,
    color: '#1a1a2e',
    marginBottom: '8px',
    paddingLeft: '10px',
    borderLeft: '3px solid #1677ff',
    lineHeight: '1.2',
  },
  subsectionTitleAlt: {
    display: 'flex',
    alignItems: 'center',
    gap: '8px',
    fontSize: '13px',
    fontWeight: 600,
    color: '#1a1a2e',
    marginBottom: '8px',
    paddingLeft: '10px',
    borderLeft: '3px solid #722ed1',
    lineHeight: '1.2',
  },
  dsItem: {
    padding: '10px 12px',
    backgroundColor: '#fafafa',
    borderRadius: '6px',
    marginBottom: '8px',
  },
  dsTitle: {
    display: 'flex',
    alignItems: 'center',
    gap: '8px',
    fontSize: '13px',
    fontWeight: 500,
    color: '#1a1a2e',
  },
  dsTables: {
    marginTop: '6px',
    paddingLeft: '12px',
    borderLeft: '2px solid #e8e8e8',
    display: 'flex',
    flexDirection: 'column',
    gap: '4px',
  },
  tableRow: {
    fontSize: '12px',
    color: '#595959',
    fontFamily: "'SF Mono', 'Fira Code', 'Consolas', monospace",
  },
  tableCols: {
    color: '#8c8c8c',
    fontSize: '11px',
    marginLeft: '6px',
  },
  mcpItem: {
    padding: '10px 12px',
    backgroundColor: '#fafafa',
    borderRadius: '6px',
    marginBottom: '8px',
    fontSize: '13px',
  },
  mcpName: {
    fontWeight: 500,
    color: '#1a1a2e',
  },
  mcpDesc: {
    color: '#8c8c8c',
    fontSize: '12px',
    marginTop: '4px',
  },
  mcpUrl: {
    color: '#8c8c8c',
    fontSize: '12px',
    marginTop: '4px',
    fontFamily: "'SF Mono', 'Fira Code', 'Consolas', monospace",
    wordBreak: 'break-all',
  },
  empty: {
    height: '100%',
    minHeight: '360px',
    display: 'flex',
    flexDirection: 'column',
    alignItems: 'center',
    justifyContent: 'center',
    color: '#8c8c8c',
    gap: '12px',
    padding: '48px 24px',
  },
  emptyIcon: {
    fontSize: '48px',
    color: '#d9d9d9',
  },
  emptyTitle: {
    fontSize: '15px',
    color: '#595959',
    fontWeight: 500,
  },
  emptyHint: {
    fontSize: '13px',
    color: '#8c8c8c',
    maxWidth: '360px',
    textAlign: 'center',
    lineHeight: '1.7',
  },
};

export default defineComponent({
  name: 'ConfigPreview',
  props: {
    data: {
      type: Object as PropType<ConfigPreviewData>,
      required: true,
    },
  },
  setup(props) {
    const hasAnyContent = computed(() => {
      const d = props.data || {};
      return !!(
        d.agent_name
        || d.description
        || d.feishu_root_link
        || d.analysis_guidelines
        || d.domain_knowledge
        || (d.metrics_sources && d.metrics_sources.length)
        || (d.mcp_servers && d.mcp_servers.length)
        || (d.external_skills && d.external_skills.length)
      );
    });

    const renderBasicCard = () => {
      const d = props.data;
      return (
        <div style={s.card}>
          <div style={s.cardHeader}>
            <span style={s.cardIcon}><FormOutlined /></span>
            基本信息
          </div>
          <div style={s.row}>
            <span style={s.label}>名称</span>
            <span style={s.value}>
              {d.agent_name || <span style={s.muted}>待 AI 生成</span>}
            </span>
          </div>
          <div style={s.row}>
            <span style={s.label}>描述</span>
            <span style={s.value}>
              {d.description || <span style={s.muted}>待 AI 生成</span>}
            </span>
          </div>
        </div>
      );
    };

    const renderBehaviorCard = () => {
      const d = props.data;
      if (!d.analysis_guidelines && !d.domain_knowledge) return null;
      return (
        <div style={s.card}>
          <div style={s.cardHeader}>
            <span style={s.cardIcon}><SettingOutlined /></span>
            行为定制
          </div>
          {d.analysis_guidelines ? (
            <div>
              <div style={s.subsectionTitle}>分析指引</div>
              <div
                class="markdown-body"
                style={s.mdBlock}
                innerHTML={renderMarkdown(d.analysis_guidelines)}
              />
            </div>
          ) : null}
          {d.domain_knowledge ? (
            <div style={d.analysis_guidelines ? s.subsection : undefined}>
              <div style={s.subsectionTitleAlt}>领域知识</div>
              <div
                class="markdown-body"
                style={s.mdBlock}
                innerHTML={renderMarkdown(d.domain_knowledge)}
              />
            </div>
          ) : null}
        </div>
      );
    };

    const renderMetricsCard = () => {
      const sources = props.data.metrics_sources || [];
      if (!sources.length) return null;
      return (
        <div style={s.card}>
          <div style={s.cardHeader}>
            <span style={s.cardIcon}><DatabaseOutlined /></span>
            数据源
            <Tag style={{ marginLeft: 'auto' }}>{sources.length}</Tag>
          </div>
          {sources.map((ds, i) => (
            <div key={`${ds.name}-${i}`} style={s.dsItem}>
              <div style={s.dsTitle}>
                <Tag color="geekblue">{ds.type}</Tag>
                <span>{ds.name}</span>
              </div>
              {ds.description ? (
                <div style={{ fontSize: '12px', color: '#8c8c8c', marginTop: '4px' }}>
                  {ds.description}
                </div>
              ) : null}
              {ds.tables && ds.tables.length > 0 ? (
                <div style={s.dsTables}>
                  {ds.tables.map((t, ti) => (
                    <div key={`${t.name}-${ti}`} style={s.tableRow}>
                      {t.name}
                      {t.columns && t.columns.length > 0 ? (
                        <span style={s.tableCols}>
                          ({t.columns.length} 字段)
                        </span>
                      ) : null}
                    </div>
                  ))}
                </div>
              ) : null}
            </div>
          ))}
        </div>
      );
    };

    const renderMcpCard = () => {
      const mcps = props.data.mcp_servers || [];
      if (!mcps.length) return null;
      return (
        <div style={s.card}>
          <div style={s.cardHeader}>
            <span style={s.cardIcon}><CloudServerOutlined /></span>
            MCP 服务
            <Tag style={{ marginLeft: 'auto' }}>{mcps.length}</Tag>
          </div>
          {mcps.map((m, i) => (
            <div key={`${m.name}-${i}`} style={s.mcpItem}>
              <div style={s.mcpName}>{m.name || '—'}</div>
              {m.description ? <div style={s.mcpDesc}>{m.description}</div> : null}
              {m.url ? <div style={s.mcpUrl}>{m.url}</div> : null}
            </div>
          ))}
        </div>
      );
    };

    const renderExternalSkillCard = () => {
      const skills = props.data.external_skills || [];
      if (!skills.length) return null;
      return (
        <div style={s.card}>
          <div style={s.cardHeader}>
            <span style={s.cardIcon}><CloudServerOutlined /></span>
            外部 Skills
            <Tag color="warning" style={{ marginLeft: 'auto' }}>{skills.length}</Tag>
          </div>
          {skills.map((sk, i) => (
            <div key={`${sk.item_id}-${i}`} style={s.mcpItem}>
              <div style={s.mcpName}>
                {sk.name || sk.item_id || '—'}
                {sk.commit_sha ? (
                  <span style={{ marginLeft: '6px', fontSize: '11px', color: '#8c8c8c' }}>
                    sha {sk.commit_sha.slice(0, 7)}
                  </span>
                ) : null}
              </div>
              {sk.description ? <div style={s.mcpDesc}>{sk.description}</div> : null}
            </div>
          ))}
        </div>
      );
    };

    const renderFeishuCard = () => {
      const link = props.data.feishu_root_link;
      if (!link) return null;
      return (
        <div style={s.card}>
          <div style={s.cardHeader}>
            <span style={s.cardIcon}><FormOutlined /></span>
            飞书 SOP 根节点
          </div>
          <div style={{ ...s.value, fontSize: '13px', wordBreak: 'break-all' }}>
            <a href={link} target="_blank" rel="noopener noreferrer">{link}</a>
          </div>
        </div>
      );
    };

    return () => {
      if (!hasAnyContent.value) {
        return (
          <div style={s.empty}>
            <Empty
              image={<RobotOutlined style={s.emptyIcon} />}
              description={
                <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: '8px' }}>
                  <div style={s.emptyTitle}>等你描述想要的 Agent</div>
                  <div style={s.emptyHint}>
                    告诉右侧的 AI 你想要什么样的 Agent，它会在这里实时生成配置预览。例如："排查支付服务超时告警" 或 "监控订单成功率"。
                  </div>
                </div>
              }
            />
          </div>
        );
      }

      return (
        <div style={s.root}>
          {renderBasicCard()}
          {renderBehaviorCard()}
          {renderMetricsCard()}
          {renderMcpCard()}
          {renderExternalSkillCard()}
          {renderFeishuCard()}
        </div>
      );
    };
  },
});
