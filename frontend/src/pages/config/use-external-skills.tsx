/**
 * External Skill 子系统：把"添加 / 详情 / 刷新 / 删除 / 失效弹窗"全部内聚到一个 composable。
 *
 * 设计要点：
 * - 不持有 externalSkills / mcpServers 这些"agent 草稿"状态——这些仍然由 edit.tsx 拥有，
 *   通过 Ref 透传进来；composable 只负责 UI 弹窗状态 + 调外部 API + 改 ref 内容。
 * - 失败汇总的 Modal.warning / Modal.error 渲染留在这里（包含 JSX），所以文件后缀是 .tsx。
 * - flashField 由 edit.tsx 注入，避免 composable 直接耦合页面的字段闪烁动画系统。
 */
import { Modal, Tag, message } from 'ant-design-vue';
import { reactive, ref } from 'vue';
import type { Ref } from 'vue';

import BizResource from '@/resources/biz';
import ExternalSkillResource from '@/resources/external-skill';

import type { ExternalSkillRef, SkillListItem } from './components/mcp-types';

/** 后端业务错误 code → 中文提示标签。仅覆盖 add/refresh 同步路径还会产出的
 *  错误码；脚本拦截 / 本地引用 / MCP 契约判定现在都在保存后的异步 LLM 校验
 *  里跑，对应错误通过 verification_status 渲染，不会再走这套 label。 */
const SKILL_ERROR_LABELS: Record<string, string> = {
  frontmatter_missing: 'SKILL.md 缺 YAML frontmatter',
  frontmatter_invalid_yaml: 'YAML frontmatter 解析失败',
  frontmatter_missing_field: 'frontmatter 缺必填字段（name/description）',
  body_too_large: 'SKILL.md 体积超过 32KB',
  external_skill_has_sibling_files: 'skill 目录含 SKILL.md 之外的文件',
  plaza_detail_failed: 'ai-hub 详情接口失败（可能下架或权限失效）',
  plaza_item_not_available: 'plaza item 权限不可用',
  repository_url_parse_failed: '无法解析 repositoryUrl',
  gitlab_instance_not_configured: 'GitLab 实例未配置或缺 token',
  gitlab_commit_lookup_failed: 'GitLab commit 查询失败',
  skill_file_not_found: '在 GitLab 找不到 SKILL.md',
  oss_write_failed: '写入 OSS 失败',
};

/** 把后端结构化错误格式化为 UI 友好的三段：label / detail / code。 */
function formatSkillError(
  body: any,
): { label: string; detail: string; code: string } {
  const code = String(body?.code || '');
  const rawMsg = String(body?.message || '');
  const label = SKILL_ERROR_LABELS[code] || (code ? `错误 [${code}]` : '未知错误');
  const detail = rawMsg.length > 480 ? rawMsg.slice(0, 480) + '…' : rawMsg;
  return { label, detail, code };
}

const MAX_EXTERNAL_SKILLS = 10;

export interface UseExternalSkillsOptions {
  externalSkills: Ref<ExternalSkillRef[]>;
  mcpServers: Ref<any[]>;
  /** 是否处于编辑模式（影响 /content 是否带 agent_config_id 拉校验态）。 */
  isEdit: Ref<boolean>;
  /** 当前 agent_config_id（仅 isEdit=true 时有意义）。 */
  configId: Ref<string>;
  /** edit.tsx 注入的字段闪烁高亮触发器。 */
  flashField: (key: string) => void;
}

export function useExternalSkills(options: UseExternalSkillsOptions) {
  const { externalSkills, mcpServers, isEdit, configId, flashField } = options;

  const buildMcpSnapshot = () =>
    mcpServers.value
      .filter((s: any) => s && typeof s.name === 'string' && s.name.trim())
      .map((s: any) => ({ name: s.name.trim() }));

  /** 添加 Skill Modal：从 plaza 拉全量、本地搜索、多选、按关联度排序。 */
  const skillAddModal = reactive({
    visible: false,
    loading: false,
    list: [] as SkillListItem[],
    /** ai-hub plaza 上报的全量 skill 数（含搜索过滤后）；用于「共 N 个」提示。 */
    total: 0,
    keyword: '',
    /** 已选中的 itemId 集合。 */
    selectedIds: [] as string[],
    /** 正在调 add 接口（confirm 时置 true，避免重复点击）。 */
    adding: false,
    /** 服务端 keyword 搜索的 debounce 计时器；input 期间防抖避免每键一请求。 */
    searchTimer: null as ReturnType<typeof setTimeout> | null,
  });

  /** 单条 skill 刷新失效弹窗（设计 §8.4）：上游 ai-hub / GitLab 404 时弹此窗，
   *  让用户在"继续用当前版本 / 从本 agent 删除"之间选择。 */
  const skillRefreshFailureModal = reactive({
    visible: false,
    itemId: '',
    name: '',
    currentSha: '',
    verifiedAt: '',
    errorCode: '',
    errorMessage: '',
    indexInList: -1,
  });

  /** Skill 详情 Modal：点击已添加卡片时展开，展示 OSS 中的 SKILL.md 全文。 */
  const skillDetailModal = reactive({
    visible: false,
    loading: false,
    itemId: '',
    commitSha: '',
    name: '',
    description: '',
    content: '',
    bodySize: 0,
    branch: '',
    repositoryUrl: '',
    mcpTools: [] as string[],
    /** 拉取失败时 hold 住错误展示（区分 oss_miss / version_not_found / network）。 */
    errorLabel: '',
    errorDetail: '',
    /** 异步 LLM 校验状态展示（从 agent_config.external_skills[i] 同步过来）。 */
    verificationStatus: 'verified' as 'verifying' | 'verified' | 'rejected',
    verificationReason: '',
    mcpResolved: [] as Array<{ tool: string; server: string }>,
    mcpMissing: [] as string[],
  });

  /** 正在 refresh 的 item_id 集合（按行禁用刷新按钮 + 显示 loading）。 */
  const refreshingSkillIds = ref<Set<string>>(new Set());

  const fetchSkillPage = async (keyword: string): Promise<void> => {
    skillAddModal.loading = true;
    try {
      const res: any = await BizResource.getSkillPage({
        params: { keyword: keyword || '', pageNo: 1, pageSize: 15 },
      });
      const body = res?.body ?? res?.data?.body;
      const list = Array.isArray(body?.list)
        ? (body.list as SkillListItem[])
        : [];
      skillAddModal.list = list;
      skillAddModal.total = typeof body?.total === 'number' ? body.total : list.length;
    } catch (e) {
      message.error('获取 Skill 列表失败');
      skillAddModal.list = [];
      skillAddModal.total = 0;
    } finally {
      skillAddModal.loading = false;
    }
  };

  /** input 输入时 debounce 300ms 再发请求 ─ 避免每按一个键都打一次后端。 */
  const onSkillKeywordInput = (raw: string): void => {
    skillAddModal.keyword = raw;
    if (skillAddModal.searchTimer) clearTimeout(skillAddModal.searchTimer);
    skillAddModal.searchTimer = setTimeout(() => {
      fetchSkillPage(skillAddModal.keyword.trim());
    }, 300);
  };

  /** 打开 Add Modal：拉首屏 + 清空选择。 */
  const openSkillAddModal = (): void => {
    skillAddModal.visible = true;
    skillAddModal.selectedIds = [];
    skillAddModal.keyword = '';
    fetchSkillPage('');
  };

  /** 是否已在当前 agent 配置过（按 item_id）。 */
  const isSkillAlreadyAdded = (itemId: string): boolean => {
    return externalSkills.value.some((s) => s.item_id === itemId);
  };

  /** 多选 toggle；已添加的项不可选。 */
  const toggleSkillSelection = (x: SkillListItem): void => {
    if (isSkillAlreadyAdded(x.itemId)) return;
    const idx = skillAddModal.selectedIds.indexOf(x.itemId);
    if (idx >= 0) {
      skillAddModal.selectedIds = skillAddModal.selectedIds.filter(
        (i) => i !== x.itemId,
      );
    } else {
      skillAddModal.selectedIds = [...skillAddModal.selectedIds, x.itemId];
    }
  };

  /** 批量从 Modal 添加：按 itemId 调 add 接口，成功的入表单，失败汇总到 Modal。 */
  const confirmAddSkillsFromRemote = async (): Promise<void> => {
    if (skillAddModal.selectedIds.length === 0) {
      message.warning('请至少选择一项 Skill');
      return;
    }
    if (skillAddModal.adding) return;
    const remainingSlots = MAX_EXTERNAL_SKILLS - externalSkills.value.length;
    if (remainingSlots <= 0) {
      message.warning(
        `外部 Skill 已达上限（${MAX_EXTERNAL_SKILLS} 个），请先移除后再添加`,
      );
      return;
    }
    if (skillAddModal.selectedIds.length > remainingSlots) {
      message.warning(
        `本次最多还能添加 ${remainingSlots} 个 Skill（上限 ${MAX_EXTERNAL_SKILLS}），请减少选择`,
      );
      return;
    }
    skillAddModal.adding = true;
    const mcpSnapshot = buildMcpSnapshot();
    const ids = [...skillAddModal.selectedIds];
    const succeeded: string[] = [];
    type FailedItem = {
      itemId: string;
      name: string;
      label: string;
      detail: string;
      code: string;
    };
    const failed: FailedItem[] = [];
    /** 从已加载的 Modal 列表里反查 skill 显示名，没找到就退化为 item_id。 */
    const nameOf = (itemId: string): string =>
      skillAddModal.list.find((x) => x.itemId === itemId)?.name || itemId;

    try {
      for (const itemId of ids) {
        try {
          // 业务错误统一在批量结束后通过 Modal 汇总展示。`hideLoading: true`
          // 是按 @yqg/resource 约定走，但部分 customPost 路径上的 toast 仍可能
          // 漏出来（拦截器与封装层不完全协作），所以最后还会调一次 message.destroy()
          // 做兜底，确保用户只看到 Modal、不会被 N 条 toast 干扰。
          const resp: any = await ExternalSkillResource.add(
            { item_id: itemId, mcp_servers: mcpSnapshot },
            { hideLoading: true },
          );
          const body = resp?.body ?? resp?.data?.body ?? {};
          if (body?.code) {
            failed.push({ itemId, name: nameOf(itemId), ...formatSkillError(body) });
            continue;
          }
          if (!body?.item_id || !body?.commit_sha) {
            failed.push({
              itemId,
              name: nameOf(itemId),
              label: '返回数据异常',
              detail: '后端 add 接口未返回 item_id / commit_sha',
              code: 'invalid_response',
            });
            continue;
          }
          const ref: ExternalSkillRef = {
            item_id: body.item_id,
            commit_sha: body.commit_sha,
            name: body.name || '',
            description: body.description || '',
            mcp_servers_snapshot: Array.isArray(body.mcp_servers_snapshot)
              ? body.mcp_servers_snapshot
              : [],
            mcp_tools: Array.isArray(body.mcp_tools) ? body.mcp_tools : [],
            body_size:
              typeof body.body_size === 'number' ? body.body_size : undefined,
            verification_status: 'verifying',
          };
          const existingIdx = externalSkills.value.findIndex(
            (x) => x.item_id === ref.item_id,
          );
          if (existingIdx >= 0) externalSkills.value[existingIdx] = ref;
          else externalSkills.value.push(ref);
          succeeded.push(ref.name || ref.item_id);
        } catch (e: any) {
          // 拦截器 reject 的是 axios response（含 data.body 结构化错误），
          // 真正的网络异常才会落到 e.message。两层兜底：
          //  1) e.data.body 有 code → 业务错误（最常见路径）
          //  2) e.data.status.detail 有内容 → 上游/Pydantic 等非结构化错误
          //  3) 都没有 → 真网络异常
          const body = e?.data?.body;
          const status = e?.data?.status;
          if (body && body.code) {
            failed.push({
              itemId,
              name: nameOf(itemId),
              ...formatSkillError(body),
            });
          } else if (status?.code && status.code !== 0) {
            const raw = String(status.detail || status.type || '请求失败');
            // 防御：极偶发情况下 detail 是一大坨（如 Pydantic 报错），截断到 200。
            const detail = raw.length > 200 ? raw.slice(0, 200) + '…' : raw;
            failed.push({
              itemId,
              name: nameOf(itemId),
              label: '请求失败',
              detail,
              code: String(status.code),
            });
          } else {
            failed.push({
              itemId,
              name: nameOf(itemId),
              label: '网络异常',
              detail: String(e?.message || '请检查网络后重试'),
              code: 'network_error',
            });
          }
        }
      }

      if (succeeded.length > 0) flashField('external_skills');

      // 兜底：清掉任何在请求过程中由拦截器漏出来的全局 toast——既然 Modal
      // 会把成功/失败信息完整呈现，就不需要 toast 再叠加干扰用户。
      message.destroy();

      /** 单条失败卡片：醒目错误类型 Tag + 详情正文 + skill 名 + 灰色 itemId。
       *  比起原本的「Tag(itemId) + 一长串文字」更易扫读。 */
      const renderFailedItem = (f: FailedItem) => (
        <div
          key={f.itemId}
          style={{
            padding: '10px 12px',
            border: '1px solid #ffd6d6',
            backgroundColor: '#fff5f5',
            borderRadius: '6px',
            marginBottom: '8px',
          }}
        >
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: '8px',
              marginBottom: '6px',
            }}
          >
            <Tag color='error' style={{ margin: 0 }}>
              {f.label}
            </Tag>
            <span style={{ fontWeight: 500, color: '#1a1a2e', fontSize: '13px' }}>
              {f.name}
            </span>
          </div>
          {f.detail ? (
            <div
              style={{
                fontSize: '12px',
                color: '#595959',
                lineHeight: 1.6,
                whiteSpace: 'pre-wrap',
                wordBreak: 'break-word',
                marginBottom: '4px',
              }}
            >
              {f.detail}
            </div>
          ) : null}
          <div style={{ fontSize: '11px', color: '#bfbfbf' }}>
            code: {f.code} · item: {f.itemId}
          </div>
        </div>
      );

      if (succeeded.length > 0 && failed.length === 0) {
        message.success(
          `已加入 ${succeeded.length} 个 Skill 草稿，保存配置后将自动校验`,
        );
      } else if (succeeded.length > 0 && failed.length > 0) {
        Modal.warning({
          title: `已加入 ${succeeded.length} 个草稿，${failed.length} 个失败`,
          width: 560,
          content: () => (
            <div style={{ maxHeight: '420px', overflowY: 'auto' }}>
              <div
                style={{
                  marginBottom: '12px',
                  fontSize: '13px',
                  color: '#52c41a',
                }}
              >
                ✓ 成功：{succeeded.join('、')}
              </div>
              <div
                style={{
                  marginBottom: '8px',
                  fontSize: '13px',
                  color: '#1a1a2e',
                }}
              >
                ✗ 以下 Skill 未添加：
              </div>
              {failed.map(renderFailedItem)}
            </div>
          ),
          okText: '知道了',
        });
      } else if (failed.length > 0) {
        Modal.error({
          title:
            failed.length === 1 ? '添加失败' : `${failed.length} 个 Skill 添加失败`,
          width: 560,
          content: () => (
            <div style={{ maxHeight: '420px', overflowY: 'auto' }}>
              {failed.map(renderFailedItem)}
            </div>
          ),
          okText: '关闭',
        });
      }

      // 关掉 Modal 并清选中（即便部分失败，已经汇总到 Modal.warning，列表关闭更直观）
      if (succeeded.length > 0) {
        skillAddModal.visible = false;
        skillAddModal.selectedIds = [];
      }
    } finally {
      skillAddModal.adding = false;
    }
  };

  /** 打开 skill 详情 Modal：拉 OSS 中的 SKILL.md 全文。
   *
   *  关键决策：始终走 OSS（add 时锁定的版本），不回源 ai-hub readmeContent ─
   *  这样无论原仓库 / ai-hub 是否还能访问，已添加的 skill 都能稳定还原"当时"
   *  的内容（设计 §6.4：运行期只读 OSS）。 */
  const openSkillDetailModal = async (
    skill: ExternalSkillRef,
  ): Promise<void> => {
    skillDetailModal.visible = true;
    skillDetailModal.loading = true;
    skillDetailModal.itemId = skill.item_id;
    skillDetailModal.commitSha = skill.commit_sha;
    // 先用卡片上已有的元数据预填，等接口回来再覆盖；体验上 Modal 一打开就有内容。
    skillDetailModal.name = skill.name || skill.item_id;
    skillDetailModal.description = skill.description || '';
    skillDetailModal.content = '';
    skillDetailModal.bodySize = skill.body_size || 0;
    skillDetailModal.branch = '';
    skillDetailModal.repositoryUrl = '';
    skillDetailModal.mcpTools = skill.mcp_tools || [];
    skillDetailModal.errorLabel = '';
    skillDetailModal.errorDetail = '';
    // 先用表单上已有的校验态预填，等 /content 接口可能带回更新后再覆盖
    skillDetailModal.verificationStatus =
      (skill.verification_status as any) || 'verified';
    skillDetailModal.verificationReason = skill.verification_reason || '';
    skillDetailModal.mcpResolved = Array.isArray(skill.mcp_resolved)
      ? skill.mcp_resolved
      : [];
    skillDetailModal.mcpMissing = Array.isArray(skill.mcp_missing)
      ? skill.mcp_missing
      : [];

    try {
      const params: Record<string, string> = {
        item_id: skill.item_id,
        commit_sha: skill.commit_sha,
      };
      if (isEdit.value && configId.value) {
        params.agent_config_id = configId.value;
      }
      const res: any = await ExternalSkillResource.getContent({
        params,
        hideLoading: true,
      });
      const body = res?.body ?? res?.data?.body ?? {};
      skillDetailModal.name = body.name || skillDetailModal.name;
      skillDetailModal.description =
        body.description || skillDetailModal.description;
      skillDetailModal.content = String(body.content || '');
      skillDetailModal.bodySize =
        typeof body.body_size === 'number'
          ? body.body_size
          : skillDetailModal.bodySize;
      skillDetailModal.branch = String(body.branch || '');
      skillDetailModal.repositoryUrl = String(body.repository_url || '');
      skillDetailModal.mcpTools = Array.isArray(body.mcp_tools)
        ? (body.mcp_tools as string[])
        : skillDetailModal.mcpTools;
      if (body.verification_status) {
        skillDetailModal.verificationStatus = body.verification_status;
      }
      if (typeof body.verification_reason === 'string') {
        skillDetailModal.verificationReason = body.verification_reason;
      }
      if (Array.isArray(body.mcp_resolved)) {
        skillDetailModal.mcpResolved = body.mcp_resolved;
      }
      if (Array.isArray(body.mcp_missing)) {
        skillDetailModal.mcpMissing = body.mcp_missing;
      }
    } catch (e: any) {
      const body = e?.data?.body;
      if (body && body.code) {
        // 已知业务错误：用后端 message 直接显示
        skillDetailModal.errorLabel =
          body.code === 'oss_miss'
            ? 'SKILL.md 内容已丢失'
            : body.code === 'version_not_found'
            ? '未找到该版本'
            : `错误 [${body.code}]`;
        skillDetailModal.errorDetail = String(body.message || '');
      } else {
        skillDetailModal.errorLabel = '网络异常';
        skillDetailModal.errorDetail = String(
          e?.message || '请检查网络后重试',
        );
      }
    } finally {
      skillDetailModal.loading = false;
    }
  };

  /** 单条 skill 刷新：调 refresh 接口；
   *  - 成功且 already_latest=true → message.info('已是最新版本')
   *  - 成功且 sha 变化 → 替换对应条目 + message.success('已刷新到 sha xxx')
   *  - 后端返结构化错误 → 弹"失效弹窗"让用户在"继续用当前版本/删除"间选 */
  const refreshExternalSkill = async (index: number): Promise<void> => {
    const ref = externalSkills.value[index];
    if (!ref) return;
    if (refreshingSkillIds.value.has(ref.item_id)) return;
    const newSet = new Set(refreshingSkillIds.value);
    newSet.add(ref.item_id);
    refreshingSkillIds.value = newSet;
    const mcpSnapshot = buildMcpSnapshot();
    try {
      const resp: any = await ExternalSkillResource.refresh({
        item_id: ref.item_id,
        current_commit_sha: ref.commit_sha,
        mcp_servers: mcpSnapshot,
      });
      const body = resp?.body ?? resp?.data?.body ?? {};
      if (body?.code) {
        // 结构化错误：plaza 404 / GitLab 404 → 弹失效弹窗（保留当前条目，给用户选择）
        const isUpstreamGone =
          body.code === 'plaza_detail_failed' ||
          body.code === 'plaza_item_not_available' ||
          body.code === 'skill_file_not_found' ||
          body.code === 'gitlab_commit_lookup_failed';
        if (isUpstreamGone) {
          skillRefreshFailureModal.visible = true;
          skillRefreshFailureModal.itemId = ref.item_id;
          skillRefreshFailureModal.name = ref.name || ref.item_id;
          skillRefreshFailureModal.currentSha = ref.commit_sha;
          skillRefreshFailureModal.verifiedAt = '';
          skillRefreshFailureModal.errorCode = body.code;
          const formatted = formatSkillError(body);
          skillRefreshFailureModal.errorMessage = formatted.detail
            ? `${formatted.label}：${formatted.detail}`
            : formatted.label;
          skillRefreshFailureModal.indexInList = index;
        } else {
          // 其它错误（如脚本拦截、契约缺失）→ 直接报错，仍保留旧条目
          const formatted = formatSkillError(body);
          message.error(
            formatted.detail
              ? `${formatted.label}：${formatted.detail}`
              : formatted.label,
          );
        }
        return;
      }
      if (!body?.item_id || !body?.commit_sha) {
        message.error('refresh 返回数据异常');
        return;
      }
      if (body.already_latest) {
        message.info(`「${ref.name || ref.item_id}」已是最新版本`);
        return;
      }
      const updated: ExternalSkillRef = {
        item_id: body.item_id,
        commit_sha: body.commit_sha,
        name: body.name || ref.name,
        description: body.description || ref.description,
        mcp_servers_snapshot: Array.isArray(body.mcp_servers_snapshot)
          ? body.mcp_servers_snapshot
          : [],
        mcp_tools: Array.isArray(body.mcp_tools) ? body.mcp_tools : [],
        body_size:
          typeof body.body_size === 'number' ? body.body_size : undefined,
        verification_status: 'verifying',
      };
      externalSkills.value[index] = updated;
      flashField('external_skills');
      message.success(
        `已刷新到 sha ${(body.commit_sha || '').slice(0, 7) || '?'}`,
      );
    } catch (e: any) {
      const body = e?.data?.body;
      if (body && body.code) {
        const isUpstreamGone =
          body.code === 'plaza_detail_failed' ||
          body.code === 'plaza_item_not_available' ||
          body.code === 'skill_file_not_found' ||
          body.code === 'gitlab_commit_lookup_failed';
        if (isUpstreamGone) {
          skillRefreshFailureModal.visible = true;
          skillRefreshFailureModal.itemId = ref.item_id;
          skillRefreshFailureModal.name = ref.name || ref.item_id;
          skillRefreshFailureModal.currentSha = ref.commit_sha;
          skillRefreshFailureModal.verifiedAt = '';
          skillRefreshFailureModal.errorCode = body.code;
          const formatted = formatSkillError(body);
          skillRefreshFailureModal.errorMessage = formatted.detail
            ? `${formatted.label}：${formatted.detail}`
            : formatted.label;
          skillRefreshFailureModal.indexInList = index;
        } else {
          const formatted = formatSkillError(body);
          message.error(
            formatted.detail
              ? `${formatted.label}：${formatted.detail}`
              : formatted.label,
          );
        }
      } else {
        const detail = e?.data?.status?.detail;
        message.error(
          `刷新失败：${detail || e?.message || '网络异常'}`,
        );
      }
    } finally {
      const s = new Set(refreshingSkillIds.value);
      s.delete(ref.item_id);
      refreshingSkillIds.value = s;
    }
  };

  /** 删除单条 external skill。 */
  const removeExternalSkill = (index: number): void => {
    externalSkills.value.splice(index, 1);
  };

  /** "刷新失效"弹窗的"从本 agent 删除"按钮 → 删该条 + 关弹窗。 */
  const confirmRemoveFromFailureModal = (): void => {
    const idx = skillRefreshFailureModal.indexInList;
    if (idx >= 0 && idx < externalSkills.value.length) {
      externalSkills.value.splice(idx, 1);
    }
    skillRefreshFailureModal.visible = false;
  };

  return {
    skillAddModal,
    skillDetailModal,
    skillRefreshFailureModal,
    refreshingSkillIds,
    onSkillKeywordInput,
    openSkillAddModal,
    isSkillAlreadyAdded,
    toggleSkillSelection,
    confirmAddSkillsFromRemote,
    openSkillDetailModal,
    refreshExternalSkill,
    removeExternalSkill,
    confirmRemoveFromFailureModal,
  };
}
