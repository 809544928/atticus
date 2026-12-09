import {
  AppstoreOutlined,
  ClockCircleOutlined,
  DeleteOutlined,
  EditOutlined,
  PlusOutlined,
  SearchOutlined,
  TagsOutlined,
  TeamOutlined,
  UserOutlined,
} from '@ant-design/icons-vue';
import {
  Button,
  Drawer,
  Input,
  Modal,
  Pagination,
  Select,
  Tag,
  Tooltip,
  message,
} from 'ant-design-vue';
import { computed, defineComponent, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { useRouter } from 'vue-router';

import AgentConfigResource from '@/resources/agent-config';
import {
  BUSINESS_LINE_OPTIONS,
  BUSINESS_LINE_TAG_COLOR,
  FREE_TAG_COLOR,
  TAG_MAX_COUNT,
} from '@/constants/business-lines';
import { fetchEmployeesCached, type EmployeeOption } from '@/utils/employee-cache';
import { fetchCurrentUser } from '@/utils/user-cache';

import { styles } from './styles';

/* ──────────────────── Types ──────────────────── */

interface AgentConfig {
  id?: string;
  agent_name: string;
  agentType: string;
  description: string;
  feishu_root_link?: string;
  metrics_sources: any[];
  mcp_servers: any[];
  external_skills?: any[];
  prompt?: string;
  operators?: string[];
  business_line?: string;
  tags?: string[];
  created_at?: string;
  updated_at?: string;
  created_by?: string;
  updated_by?: string;
}

/* ──────────────────── Helpers ──────────────────── */

/** 卡片上单行最多展示的标签数，超出用 +N 折叠 */
const TAG_DISPLAY_LIMIT = 3;

function getInitials(name: string): string {
  if (!name) return '?';
  const parts = name.split(/[-_./]+/).filter(Boolean);
  if (parts.length >= 2) return (parts[0][0] + parts[1][0]).toUpperCase();
  return name.slice(0, 2).toUpperCase();
}

function timeAgo(dateStr?: string): string {
  if (!dateStr) return '';
  const diff = Date.now() - new Date(dateStr).getTime();
  const mins = Math.floor(diff / 60000);
  if (mins < 1) return '刚刚';
  if (mins < 60) return `${mins} 分钟前`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `${hrs} 小时前`;
  const days = Math.floor(hrs / 24);
  if (days < 30) return `${days} 天前`;
  return new Date(dateStr).toLocaleDateString('zh-CN');
}

const GRADIENTS = [
  'linear-gradient(135deg, #6C5CE7, #a29bfe)',
  'linear-gradient(135deg, #00b894, #55efc4)',
  'linear-gradient(135deg, #0984e3, #74b9ff)',
  'linear-gradient(135deg, #e17055, #fab1a0)',
  'linear-gradient(135deg, #6c5ce7, #fd79a8)',
  'linear-gradient(135deg, #00cec9, #81ecec)',
  'linear-gradient(135deg, #fdcb6e, #ffeaa7)',
  'linear-gradient(135deg, #e84393, #fd79a8)',
];

function pickGradient(name: string): string {
  let h = 0;
  for (let i = 0; i < name.length; i++) h = name.charCodeAt(i) + ((h << 5) - h);
  return GRADIENTS[Math.abs(h) % GRADIENTS.length];
}

const PAGE_SIZE = 12;

/* ──────────────────── Component ──────────────────── */

export default defineComponent({
  name: 'ConfigPage',
  setup() {
    const router = useRouter();

    const systemAgents = ref<AgentConfig[]>([]);
    const customConfigs = ref<AgentConfig[]>([]);
    const loading = ref(false);
    const total = ref(0);
    const currentPage = ref(1);
    const searchKeyword = ref('');

    const hoveredCard = ref<string | null>(null);
    const hoveredSystemCard = ref<string | null>(null);
    /** 当前用户是否在「可创建/编辑 system 类型」名单内 */
    const canEditSystemAgent = ref(false);
    /** 当前用户邮箱 */
    const currentUserMail = ref('');

    type DetailTarget =
      | { type: 'system'; item: AgentConfig }
      | { type: 'custom'; item: AgentConfig }
      | null;
    const detailTarget = ref<DetailTarget>(null);
    const drawerVisible = ref(false);

    let searchDebounceTimer: ReturnType<typeof setTimeout> | undefined;

    /** 拉取当前用户与 system 编辑权限（按工号匹配） */
    const fetchUserAndEditors = async () => {
      try {
        const [user, editorsRes] = await Promise.all([
          fetchCurrentUser(),
          AgentConfigResource.systemEditors(),
        ]);
        currentUserMail.value = user?.mail ?? '';
        const employeeNumber = user?.employeeNumber ?? '';
        const editorsBody = editorsRes?.data?.body ?? editorsRes?.data;
        const editorIds: string[] = editorsBody?.userIds ?? editorsBody?.user_ids ?? [];
        canEditSystemAgent.value =
          !!employeeNumber && editorIds.some((id: string) => (id || '').trim() === employeeNumber);
      } catch {
        canEditSystemAgent.value = false;
      }
    };

    const canOperate = (config: AgentConfig) => {
      if (canEditSystemAgent.value) return true;
      if (!currentUserMail.value) return false;
      return (config.operators ?? []).includes(currentUserMail.value);
    };

    /* ── Employee list for operators selector (cached, lazy-loaded) ── */
    const employeeOptions = ref<EmployeeOption[]>([]);
    const employeesLoading = ref(false);
    const ensureEmployeesLoaded = async () => {
      if (employeeOptions.value.length > 0) return;
      employeesLoading.value = true;
      try {
        employeeOptions.value = await fetchEmployeesCached();
      } finally { employeesLoading.value = false; }
    };
    const employeeSelectOpts = () =>
      employeeOptions.value
        .filter((e) => !!e.mail)
        .map((e) => ({ label: e.name || e.mail!, value: e.mail! }));
    const filterOption = (input: string, opt: unknown) => {
      const o = opt as { label?: string; value?: string } | undefined;
      const kw = input.trim().toLowerCase();
      if (!kw) return true;
      return (o?.label ?? '').toLowerCase().includes(kw) || (o?.value ?? '').toLowerCase().includes(kw);
    };

    /* ── Operators modal ── */
    const opsModalVisible = ref(false);
    const opsModalTarget = ref<AgentConfig | null>(null);
    const opsModalList = ref<string[]>([]);
    const opsModalSaving = ref(false);

    const openOpsModal = (e: Event, record: AgentConfig) => {
      e.stopPropagation();
      opsModalTarget.value = record;
      opsModalList.value = [...(record.operators ?? [])];
      opsModalVisible.value = true;
      ensureEmployeesLoaded();
    };

    const saveOperators = async () => {
      const record = opsModalTarget.value;
      if (!record) return;
      const configId = record.id ?? (record as any)._id;
      if (!configId) return;
      opsModalSaving.value = true;
      try {
        await AgentConfigResource.update({ configId, operators: opsModalList.value });
        message.success('可操作成员已更新');
        opsModalVisible.value = false;
        record.operators = [...opsModalList.value];
      } catch {
        message.error('更新失败');
      } finally {
        opsModalSaving.value = false;
      }
    };

    /* ── 业务线 + 标签 modal（卡片上直接编辑 agent 的业务线 / 自由标签） ── */
    const tagModalVisible = ref(false);
    const tagModalTarget = ref<AgentConfig | null>(null);
    const tagModalLine = ref<string | undefined>(undefined);
    const tagModalList = ref<string[]>([]);
    const tagModalSaving = ref(false);

    const openTagModal = (e: Event, record: AgentConfig) => {
      e.stopPropagation();
      tagModalTarget.value = record;
      tagModalLine.value = record.business_line ?? undefined;
      tagModalList.value = [...(record.tags ?? [])];
      tagModalVisible.value = true;
    };

    const saveTags = async () => {
      const record = tagModalTarget.value;
      if (!record) return;
      const configId = record.id ?? (record as any)._id;
      if (!configId) return;
      if (!tagModalLine.value) {
        message.warning('业务线必填，请选择业务线');
        return;
      }
      tagModalSaving.value = true;
      try {
        await AgentConfigResource.update({
          configId,
          business_line: tagModalLine.value,
          tags: tagModalList.value,
        });
        message.success('业务线 / 标签已更新');
        tagModalVisible.value = false;
        record.business_line = tagModalLine.value;
        record.tags = [...tagModalList.value];
      } catch (err: any) {
        message.error(err?.data?.status?.detail || '更新失败');
      } finally {
        tagModalSaving.value = false;
      }
    };

    /* ── Data fetching: 分页拉取；search 走服务端跨字段匹配 name / description / operators / created_by / updated_by / tags / business_line ── */
    const fetchConfigs = async (page = currentPage.value) => {
      loading.value = true;
      try {
        const skip = (page - 1) * PAGE_SIZE;
        const kw = searchKeyword.value.trim();
        const params: Record<string, string | number> = { skip, limit: PAGE_SIZE };
        if (kw) params.search = kw;
        const res = await AgentConfigResource.list({ params });
        const body = res?.data?.body ?? res?.data ?? {};
        const rawList: any[] = Array.isArray(body.data) ? body.data : [];
        const all = rawList.map((c: any) => ({
          ...c,
          id: c?.id ?? c?._id ?? undefined,
        }));
        systemAgents.value = all.filter((c: AgentConfig) => ((c as any).agentType ?? (c as any).agent_type) === 'system');
        customConfigs.value = all.filter((c: AgentConfig) => ((c as any).agentType ?? (c as any).agent_type) !== 'system');
        total.value = body.total ?? 0;
        currentPage.value = page;
      } catch (e) {
        console.error('Failed to fetch agent configs:', e);
        message.error('加载 Agent 列表失败');
      } finally {
        loading.value = false;
      }
    };

    const onPageChange = (page: number) => fetchConfigs(page);

    /* ── Navigation ── */
    const goCreate = () => router.push('/config/create');
    const goEdit = (id: string) => router.push(`/config/edit/${id}`);

    const openDetail = (target: DetailTarget) => {
      detailTarget.value = target;
      drawerVisible.value = true;
    };
    const closeDetail = () => {
      drawerVisible.value = false;
      detailTarget.value = null;
    };

    const handleSystemCardClick = (item: AgentConfig) => {
      openDetail({ type: 'system', item });
    };

    const handleCardClick = (record: AgentConfig) => {
      openDetail({ type: 'custom', item: record });
    };

    const handleEditClick = (e: Event, record: AgentConfig) => {
      e.stopPropagation();
      const id = record.id ?? (record as any)._id;
      if (id) {
        closeDetail();
        goEdit(String(id));
      } else message.warning('无法进入编辑：缺少配置 ID');
    };

    const handleDelete = (e: Event, record: AgentConfig) => {
      e.stopPropagation();
      Modal.confirm({
        title: '确认删除',
        content: `确定要删除「${record.agent_name}」吗？`,
        okText: '删除',
        cancelText: '取消',
        okButtonProps: { danger: true },
        async onOk() {
          try {
            const configId = record.id ?? (record as any)._id;
            if (!configId) {
              message.error('缺少配置 ID，无法删除');
              return;
            }
            await AgentConfigResource.delete({ configId });
            message.success('删除成功');
            await fetchConfigs(1);
          } catch { message.error('删除失败'); }
        },
      });
    };

    onMounted(() => {
      fetchUserAndEditors();
      fetchConfigs(1);
      ensureEmployeesLoaded();
    });

    watch(searchKeyword, () => {
      currentPage.value = 1;
      if (searchDebounceTimer) clearTimeout(searchDebounceTimer);
      searchDebounceTimer = setTimeout(() => {
        searchDebounceTimer = undefined;
        void fetchConfigs(1);
      }, 300);
    });

    onBeforeUnmount(() => {
      if (searchDebounceTimer) clearTimeout(searchDebounceTimer);
    });

    /* ══════════════ Sub-renders ══════════════ */

    const renderSystemCard = (item: AgentConfig, index: number) => {
      const isHovered = hoveredSystemCard.value === item.agent_name;
      const delay = index * 60;
      const cardStyle = {
        ...styles.card,
        ...styles.cardSystem,
        animation: `card-fade-up 0.4s cubic-bezier(.4,0,.2,1) ${delay}ms both`,
        ...(isHovered ? styles.cardSystemHover : {}),
      };
      const displayName = item.agent_name || item.agentType || 'Agent';
      return (
        <div
          key={`system-${item.agentType}-${item.agent_name || 'default'}`}
          class="agent-card agent-card-system"
          style={cardStyle}
          onMouseenter={() => (hoveredSystemCard.value = item.agent_name ?? null)}
          onMouseleave={() => (hoveredSystemCard.value = null)}
          onClick={() => handleSystemCardClick(item)}
        >
          <div style={styles.cardHeader}>
            <div style={{ ...styles.cardAvatar, ...styles.cardAvatarSystem }}>
              {getInitials(displayName)}
            </div>
            <div style={styles.cardName}>{displayName}</div>
            <span style={styles.tagSystem}>系统</span>
          </div>
          <div style={styles.cardDesc}>{item.description || '内置系统 Agent，不可编辑'}</div>
        </div>
      );
    };

    const renderTags = (record: AgentConfig) => {
      const tags: string[] = [];
      const ds = (record.metrics_sources || []).length;
      const mcp = (record.mcp_servers || []).length;
      const skill = (record.external_skills || []).length;
      if (ds > 0) tags.push(`数据源 ${ds}`);
      if (mcp > 0) tags.push(`MCP ${mcp}`);
      if (skill > 0) tags.push(`Skill ${skill}`);
      if (record.feishu_root_link) tags.push('飞书文档');
      try {
        const p = record.prompt ? JSON.parse(record.prompt) : {};
        if (p.analysis_guidelines) tags.push('分析指引');
        if (p.domain_knowledge) tags.push('领域知识');
      } catch (_) {}
      if (!tags.length) return null;
      return (
        <div style={styles.cardTags}>
          {tags.map((t) => <span key={t} style={styles.tag}>{t}</span>)}
        </div>
      );
    };

    const renderCard = (record: AgentConfig, index: number) => {
      const isHovered = hoveredCard.value === record.agent_name;
      const delay = index * 60;
      const cardStyle = {
        ...styles.card,
        animation: `card-fade-up 0.4s cubic-bezier(.4,0,.2,1) ${delay}ms both`,
        ...(isHovered ? styles.cardHover : {}),
      };

      return (
        <div
          key={record.id ?? record.agent_name ?? index}
          class="agent-card"
          style={cardStyle}
          onMouseenter={() => (hoveredCard.value = record.agent_name)}
          onMouseleave={() => (hoveredCard.value = null)}
          onClick={() => handleCardClick(record)}
        >
          <div style={styles.cardHeader}>
            <div style={{ ...styles.cardAvatar, background: pickGradient(record.agent_name) }}>
              {getInitials(record.agent_name)}
            </div>
            <div style={styles.cardName}>{record.agent_name}</div>
          </div>

          <div style={styles.cardDesc}>{record.description || '暂无描述'}</div>

          {renderTags(record)}

          {(!!record.business_line || (record.tags?.length ?? 0) > 0) && (
            <div style={{ display: 'flex', flexWrap: 'nowrap', gap: '4px', marginTop: '8px', overflow: 'hidden' }}>
              {!!record.business_line && (
                <Tag color={BUSINESS_LINE_TAG_COLOR} style={{ marginInlineEnd: 0, flexShrink: 0, maxWidth: '120px', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {record.business_line}
                </Tag>
              )}
              {(record.tags ?? []).slice(0, TAG_DISPLAY_LIMIT).map((t) => (
                <Tag key={t} color={FREE_TAG_COLOR} style={{ marginInlineEnd: 0, maxWidth: '120px', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {t}
                </Tag>
              ))}
              {(record.tags?.length ?? 0) > TAG_DISPLAY_LIMIT && (
                <Tooltip title={(record.tags ?? []).slice(TAG_DISPLAY_LIMIT).join('、')}>
                  <Tag color={FREE_TAG_COLOR} style={{ marginInlineEnd: 0, flexShrink: 0 }}>
                    +{(record.tags?.length ?? 0) - TAG_DISPLAY_LIMIT}
                  </Tag>
                </Tooltip>
              )}
            </div>
          )}

          <div style={styles.cardFooter}>
            <div style={styles.cardMeta}>
              {record.updated_by && (
                <div style={styles.cardMetaRow}>
                  <UserOutlined style={{ fontSize: '11px' }} />
                  <span>{record.updated_by}</span>
                </div>
              )}
              {record.updated_at && (
                <div style={styles.cardMetaRow}>
                  <ClockCircleOutlined style={{ fontSize: '11px' }} />
                  <span>{timeAgo(record.updated_at)}</span>
                </div>
              )}
              {!record.updated_by && !record.updated_at && <span>—</span>}
            </div>

            {canOperate(record) && (
              <div class="agent-card-actions" style={styles.cardActions}>
                <Tooltip title="编辑标签">
                  <button
                    class="agent-action-btn"
                    style={styles.actionBtn}
                    onClick={(e: Event) => openTagModal(e, record)}
                  >
                    <TagsOutlined />
                  </button>
                </Tooltip>
                <Tooltip title="可操作成员">
                  <button
                    class="agent-action-btn"
                    style={styles.actionBtn}
                    onClick={(e: Event) => openOpsModal(e, record)}
                  >
                    <TeamOutlined />
                  </button>
                </Tooltip>
                <Tooltip title="编辑">
                  <button
                    class="agent-action-btn"
                    style={styles.actionBtn}
                    onClick={(e: Event) => handleEditClick(e, record)}
                  >
                    <EditOutlined />
                  </button>
                </Tooltip>
                <Tooltip title="删除">
                  <button
                    class="agent-action-btn agent-action-btn-danger"
                    style={styles.actionBtn}
                    onClick={(e: Event) => handleDelete(e, record)}
                  >
                    <DeleteOutlined />
                  </button>
                </Tooltip>
              </div>
            )}
          </div>
        </div>
      );
    };

    const renderSkeletons = (count = 6) =>
      Array.from({ length: count }, (_, i) => (
        <div key={`sk-${i}`} style={{ ...styles.skeletonCard, animationDelay: `${i * 80}ms` }}>
          <div style={styles.skeletonRow}>
            <div class="skeleton-shimmer" style={styles.skeletonCircle} />
            <div class="skeleton-shimmer" style={{ ...styles.skeletonLine, width: '55%', height: '16px' }} />
          </div>
          <div class="skeleton-shimmer" style={{ ...styles.skeletonLine, width: '90%' }} />
          <div class="skeleton-shimmer" style={{ ...styles.skeletonLine, width: '65%' }} />
          <div style={{ flex: '1' }} />
          <div class="skeleton-shimmer" style={{ ...styles.skeletonLine, width: '40%', height: '12px' }} />
        </div>
      ));

    /* ══════════════ Render ══════════════ */

    return () => (
      <div style={styles.container}>
        <div style={styles.header}>
          <div style={styles.headerTitle}>Agent 广场</div>
          <div style={styles.headerActions}>
            <Input
              v-model:value={searchKeyword.value}
              placeholder="搜索名称 / 描述 / 成员 / 邮箱 / 标签 / 业务线"
              prefix={<SearchOutlined />}
              allowClear
              style={{ width: '240px', borderRadius: 'var(--radius-xl)' }}
            />
            <Button type="primary" icon={<PlusOutlined />} onClick={goCreate}>
              新建
            </Button>
          </div>
        </div>

        {loading.value && systemAgents.value.length === 0 && customConfigs.value.length === 0 ? (
          <div style={styles.grid}>{renderSkeletons()}</div>
        ) : (
          <div style={styles.grid}>
            {systemAgents.value.map((item, i) => renderSystemCard(item, i))}
            {loading.value
              ? renderSkeletons(6)
              : customConfigs.value.map((c, i) => renderCard(c, i))}
          </div>
        )}

        {!loading.value &&
          systemAgents.value.length === 0 &&
          customConfigs.value.length === 0 &&
          searchKeyword.value.trim() && (
            <div style={styles.empty}>
              <AppstoreOutlined style={styles.emptyIcon} />
              <span style={styles.emptyText}>未找到匹配的 Agent</span>
            </div>
          )}

        {!loading.value && total.value > PAGE_SIZE && (
          <div style={styles.paginationBar}>
            <Pagination
              current={currentPage.value}
              pageSize={PAGE_SIZE}
              total={total.value}
              showSizeChanger={false}
              onChange={onPageChange}
            />
          </div>
        )}

        <Drawer
          open={drawerVisible.value}
          onClose={closeDetail}
          width={560}
          title={null}
          class="agent-detail-drawer"
          bodyStyle={{ paddingTop: 0, paddingBottom: 24, maxHeight: 'calc(100vh - 180px)', overflowY: 'auto' }}
          headerStyle={{ paddingBottom: 16, borderBottom: '1px solid var(--color-border)' }}
          footerStyle={{ paddingTop: 16, borderTop: '1px solid var(--color-border)' }}
          v-slots={{
            header: () => {
              if (!detailTarget.value) return null;
              const isSystem = detailTarget.value.type === 'system';
              const name = detailTarget.value.item.agent_name || detailTarget.value.item.agentType || 'Agent';
              return (
                <div style={{ display: 'flex', alignItems: 'center', gap: '14px' }}>
                  <div
                    style={{
                      ...styles.cardAvatar,
                      ...(isSystem ? styles.cardAvatarSystem : {}),
                      background: isSystem ? undefined : pickGradient(name),
                    }}
                  >
                    {getInitials(name)}
                  </div>
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div style={{ fontSize: '20px', fontWeight: 600, color: 'var(--color-black)', marginBottom: 4 }}>
                      {name}
                    </div>
                    {isSystem && <Tag color="default">系统 Agent</Tag>}
                  </div>
                </div>
              );
            },
            footer: () => {
              if (!detailTarget.value) return null;
              const isSystem = detailTarget.value.type === 'system';
              const item = detailTarget.value.item;
              const configId = item.id ?? (item as any)._id;
              const showEdit = configId && (!isSystem || canEditSystemAgent.value) && canOperate(item);
              return (
                <div style={{ display: 'flex', justifyContent: 'flex-end', gap: '10px' }}>
                  {showEdit && (
                    <Button type="primary" onClick={() => handleEditClick(new Event('click'), item)}>
                      编辑
                    </Button>
                  )}
                  <Button onClick={closeDetail}>关闭</Button>
                </div>
              );
            },
          }}
        >
          {detailTarget.value?.type === 'system' && (() => {
            const item = detailTarget.value.item;
            return (
              <div style={{ marginTop: 8 }}>
                <div style={styles.drawerSection}>
                  <div style={styles.drawerSectionTitle}>基本信息</div>
                  <div style={styles.drawerCard}>
                    <div style={{ ...styles.drawerRow, ...styles.drawerRowFirst }}>
                      <span style={styles.drawerLabel}>名称</span>
                      <span style={styles.drawerValue}>{item.agent_name}</span>
                    </div>
                    <div style={styles.drawerRow}>
                      <span style={styles.drawerLabel}>类型</span>
                      <span style={styles.drawerValue}>{item.agentType || 'system'}</span>
                    </div>
                    <div style={styles.drawerRow}>
                      <span style={styles.drawerLabel}>业务线</span>
                      <span style={styles.drawerValue}>
                        {item.business_line
                          ? <Tag color={BUSINESS_LINE_TAG_COLOR} style={{ margin: 0 }}>{item.business_line}</Tag>
                          : '—'}
                      </span>
                    </div>
                    <div style={{ ...styles.drawerRow, ...styles.drawerRowLast }}>
                      <span style={styles.drawerLabel}>标签</span>
                      <span style={styles.drawerValue}>
                        {(item.tags ?? []).length > 0
                          ? (item.tags ?? []).map((t: string) => (
                            <Tag key={t} color={FREE_TAG_COLOR} style={{ margin: '0 4px 0 0' }}>{t}</Tag>
                          ))
                          : '—'}
                      </span>
                    </div>
                  </div>
                </div>
                <div style={styles.drawerSection}>
                  <div style={styles.drawerSectionTitle}>说明</div>
                  {item.description ? (
                    <div style={styles.drawerCard}>
                      <div style={{ ...styles.drawerValue, textAlign: 'left' }}>{item.description}</div>
                    </div>
                  ) : (
                    <div style={{ ...styles.drawerValue, color: '#8A8A8E' }}>—</div>
                  )}
                </div>
              </div>
            );
          })()}
          {detailTarget.value?.type === 'custom' && (() => {
            const item = detailTarget.value.item;
            const metricsCount = item.metrics_sources?.length ?? 0;
            const mcpCount = item.mcp_servers?.length ?? 0;
            const mcpNames = (item.mcp_servers ?? []).map((m: any) => m?.name).filter(Boolean);

            return (
              <div style={{ marginTop: 8 }}>
                <div style={styles.drawerSection}>
                  <div style={styles.drawerSectionTitle}>基本信息</div>
                  <div style={styles.drawerCard}>
                    <div style={{ ...styles.drawerRow, ...styles.drawerRowFirst }}>
                      <span style={styles.drawerLabel}>Agent 名称</span>
                      <span style={styles.drawerValue}>{item.agent_name}</span>
                    </div>
                    <div style={styles.drawerRow}>
                      <span style={styles.drawerLabel}>描述</span>
                      <span style={styles.drawerValue}>{item.description || '—'}</span>
                    </div>
                    <div style={styles.drawerRow}>
                      <span style={styles.drawerLabel}>业务线</span>
                      <span style={styles.drawerValue}>
                        {item.business_line
                          ? <Tag color={BUSINESS_LINE_TAG_COLOR} style={{ margin: 0 }}>{item.business_line}</Tag>
                          : '—'}
                      </span>
                    </div>
                    <div style={{ ...styles.drawerRow, ...styles.drawerRowLast }}>
                      <span style={styles.drawerLabel}>标签</span>
                      <span style={styles.drawerValue}>
                        {(item.tags ?? []).length > 0
                          ? (item.tags ?? []).map((t: string) => (
                            <Tag key={t} color={FREE_TAG_COLOR} style={{ margin: '0 4px 0 0' }}>{t}</Tag>
                          ))
                          : '—'}
                      </span>
                    </div>
                  </div>
                </div>
                <div style={styles.drawerSection}>
                  <div style={styles.drawerSectionTitle}>SOP目录地址</div>
                  {item.feishu_root_link ? (
                    <div style={styles.drawerCode}>{item.feishu_root_link}</div>
                  ) : (
                    <div style={{ ...styles.drawerValue, color: '#8A8A8E' }}>未配置</div>
                  )}
                </div>
                <div style={styles.drawerSection}>
                  <div style={styles.drawerSectionTitle}>可操作成员</div>
                  {(item.operators ?? []).length > 0 ? (
                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px' }}>
                      {(item.operators ?? []).map((mail: string) => {
                        const emp = employeeOptions.value.find((e) => e.mail === mail);
                        return <Tag key={mail} style={{ margin: 0 }}>{emp ? emp.name : mail}</Tag>;
                      })}
                    </div>
                  ) : (
                    <div style={{ ...styles.drawerValue, color: '#8A8A8E' }}>—</div>
                  )}
                </div>
                <div style={styles.drawerSection}>
                  <div style={styles.drawerSectionTitle}>能力配置</div>
                  <div style={styles.drawerStatRow}>
                    <div style={styles.drawerStatCard}>
                      <div style={styles.drawerStatNumber}>{metricsCount}</div>
                      <div style={styles.drawerStatLabel}>Metrics 数据源</div>
                    </div>
                    <div style={styles.drawerStatCard}>
                      <div style={styles.drawerStatNumber}>{mcpCount}</div>
                      <div style={styles.drawerStatLabel}>MCP 服务</div>
                    </div>
                  </div>
                  {mcpNames.length > 0 && (
                    <div style={styles.drawerTagList}>
                      {mcpNames.map((name: string) => (
                        <span key={name} style={styles.drawerTag}>{name}</span>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            );
          })()}
        </Drawer>

        {/* ── Operators Modal ── */}
        <Modal
          open={opsModalVisible.value}
          title="管理可操作成员"
          onCancel={() => { opsModalVisible.value = false; }}
          confirmLoading={opsModalSaving.value}
          onOk={saveOperators}
          okText="保存"
          cancelText="取消"
          width={480}
        >
          <div style={{ marginBottom: '12px', fontSize: '13px', color: 'rgba(0,0,0,0.45)' }}>
            只有列表中的成员可以编辑此 Agent 配置
          </div>
          <Select
            v-model:value={opsModalList.value}
            mode="multiple"
            placeholder="搜索并选择成员"
            allowClear
            showSearch
            optionFilterProp="label"
            filterOption={filterOption}
            loading={employeesLoading.value}
            options={employeeSelectOpts()}
            maxTagCount={5}
            maxTagPlaceholder={(omitted: any) => `+${omitted.length}`}
            style={{ width: '100%' }}
          />
        </Modal>

        <Modal
          open={tagModalVisible.value}
          title={`编辑业务线 / 标签${tagModalTarget.value ? ` - ${tagModalTarget.value.agent_name}` : ''}`}
          onCancel={() => { tagModalVisible.value = false; }}
          confirmLoading={tagModalSaving.value}
          onOk={saveTags}
          okText="保存"
          cancelText="取消"
          width={480}
        >
          <div style={{ marginBottom: '8px', fontSize: '13px' }}>
            业务线 <span style={{ color: '#ff4d4f' }}>*</span>
          </div>
          <Select
            v-model:value={tagModalLine.value}
            placeholder="选择业务线（必填）"
            allowClear
            showSearch
            optionFilterProp="label"
            options={BUSINESS_LINE_OPTIONS}
            style={{ width: '100%', marginBottom: '16px' }}
          />
          <div style={{ marginBottom: '8px', fontSize: '13px' }}>标签</div>
          <Select
            value={tagModalList.value}
            mode="tags"
            placeholder={`输入标签后回车，最多 ${TAG_MAX_COUNT} 个`}
            allowClear
            tokenSeparators={[',', '，', ' ']}
            maxTagCount={8}
            style={{ width: '100%' }}
            onChange={(val: any) => {
              const next = (val as string[]) ?? [];
              if (next.length > TAG_MAX_COUNT) {
                message.warning(`标签最多 ${TAG_MAX_COUNT} 个`);
                tagModalList.value = next.slice(0, TAG_MAX_COUNT);
              } else {
                tagModalList.value = next;
              }
            }}
          />
        </Modal>
      </div>
    );
  },
});
