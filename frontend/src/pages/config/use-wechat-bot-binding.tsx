/**
 * 企业微信机器人绑定子系统：把"回显 / 绑定表单 / 解绑"内聚成一个 composable。
 *
 * 设计要点：
 * - 沿用 `use-external-skills.tsx` 的组织方式（reactive state + 显式方法 + JSX 弹窗渲染）。
 * - 数据源是 rag（走 atticus 后端 proxy）；不在 agent_config 里冗余存 botCodes——
 *   避免"UI 拿到的镜像与 rag 库真实状态不一致"。
 * - 1 agent : 1 bot（Phase 2.5 决策）。UI 只在列表空时显示"绑定"按钮；后端 proxy 层
 *   还有一道 409 兜底。删除默认走 `delete_bot=true`（凭证一起删，避免 rag 侧留死凭证）。
 */
import { Modal, message } from 'ant-design-vue';
import { reactive, ref } from 'vue';

import RagBindingResource from '@/resources/rag-binding';

/** rag 侧 category_bot_config 记录（只挑 UI 用到的字段）。
 *
 * 注意：`botCode` 属于内部路由 key，UI 层刻意不向用户展示（1:1 绑定语义下用户没有
 * 感知它的必要）；仅在 removeBinding 里作为 unbind 的入参使用。
 */
export interface WechatBotBinding {
  botCode: string;
  agentIdentifier: string;
  provider: string;
  category?: string;
  id?: number;
  applicant?: string;
  timeCreated?: number;
}

interface BindModalState {
  visible: boolean;
  token: string;
  encodingAesKey: string;
}

const initialBindModal = (): BindModalState => ({
  visible: false,
  token: '',
  encodingAesKey: '',
});

/**
 * atticus 后端业务码（保持与 `atticus.api.agent.rag_binding_routes` 常量同步）。
 * @yqg/resource 拿到 `status.code != 0` 会把响应当作错误 reject，前端在 catch
 * 分支里通过 `extractBizCode` 精确识别，避免用 detail 关键字模糊匹配。
 */
const BIZ_SUCCESS = 0;
const BIZ_PARAM_ERROR = 10001;
const BIZ_INTERNAL_ERROR = 10002;
const BIZ_AGENT_BOT_ALREADY_BOUND = 10030;
const BIZ_RAG_UNAVAILABLE = 10031;

/** 从异常里挑一条对用户友好的 detail；兼容 yqg/resource 的 reject 结构。 */
function extractErrorDetail(e: any, fallback: string): string {
  const detail =
    e?.data?.status?.detail ??
    e?.response?.data?.status?.detail ??
    e?.data?.body?.detail ??
    e?.message;
  return detail ? String(detail) : fallback;
}

/** 优先取 atticus 业务码 `status.code`；HTTP 层错误退化为 undefined。 */
function extractBizCode(e: any): number | undefined {
  const code =
    e?.data?.status?.code ??
    e?.response?.data?.status?.code ??
    undefined;
  return typeof code === 'number' ? code : undefined;
}

export function useWechatBotBinding() {
  const bindings = ref<WechatBotBinding[]>([]);
  const loadingBindings = ref(false);
  /** rag list 502/503 时置 true → UI 展示"服务暂不可用"提示，允许后续重试。 */
  const listUnavailable = ref(false);
  const submittingBinding = ref(false);
  const bindModal = reactive<BindModalState>(initialBindModal());

  const resetModal = () => {
    Object.assign(bindModal, initialBindModal());
  };

  /** 拉取当前 agent 已绑定的企微机器人（编辑页 mount / agent_name 变化时调用）。 */
  const fetchBindings = async (agentName: string): Promise<void> => {
    if (!agentName) {
      bindings.value = [];
      return;
    }
    loadingBindings.value = true;
    listUnavailable.value = false;
    try {
      const res: any = await RagBindingResource.listBindings({
        agentName,
        hideLoading: true,
      });
      // 后端标准 wrapper：`{status:{code:0}, body:{bindings:[...]}}`。
      // @yqg/resource 一般会自动拆掉 axios 层，暴露 body；这里两种形状都兼容。
      const list =
        res?.body?.bindings ?? res?.data?.body?.bindings ?? [];
      bindings.value = Array.isArray(list) ? (list as WechatBotBinding[]) : [];
    } catch (e: any) {
      const code = extractBizCode(e);
      if (code === BIZ_RAG_UNAVAILABLE) {
        // rag 侧短暂不可达 / 未接入 → 优雅降级为空，UI 提示服务暂不可用；不吐 warning。
        bindings.value = [];
        listUnavailable.value = true;
      } else {
        bindings.value = [];
        message.warning(
          `拉取企业微信绑定列表失败：${extractErrorDetail(e, '未知错误')}`,
        );
      }
    } finally {
      loadingBindings.value = false;
    }
  };

  const openBindModal = (): void => {
    resetModal();
    bindModal.visible = true;
  };

  const closeBindModal = (): void => {
    bindModal.visible = false;
    resetModal();
  };

  /** 提交表单 → 调后端 bind → 成功后追加到本地列表。 */
  const submitBind = async (agentName: string): Promise<void> => {
    if (submittingBinding.value) return;
    const token = bindModal.token.trim();
    const encodingAesKey = bindModal.encodingAesKey.trim();
    if (!token) {
      message.warning('请填写企业微信 token');
      return;
    }
    if (!encodingAesKey) {
      message.warning('请填写企业微信 encodingAesKey');
      return;
    }
    submittingBinding.value = true;
    try {
      // botCode 完全由后端根据 agent_name 拼（`atticus_{agent_name}`），前端不再暴露该字段；
      // 保持 payload 精简，rag 侧写死的默认值即成事实契约。
      const res: any = await RagBindingResource.bind({
        agentName,
        token,
        encoding_aes_key: encodingAesKey,
        corp_id: '',
        hideLoading: true,
      });
      const body = res?.body ?? res?.data?.body ?? {};
      const record: WechatBotBinding = {
        botCode: body.bot_code || `atticus_${agentName}`,
        agentIdentifier: agentName,
        provider: 'atticus',
      };
      if (body.record && typeof body.record === 'object') {
        Object.assign(record, body.record);
      }
      bindings.value = [...bindings.value, record];
      message.success('绑定成功');
      closeBindModal();
    } catch (e: any) {
      const code = extractBizCode(e);
      const detail = extractErrorDetail(e, '绑定失败');
      if (code === BIZ_AGENT_BOT_ALREADY_BOUND) {
        message.warning('该 agent 已绑定企业微信机器人，请刷新页面查看');
        // 尽力刷新一次，让 UI 与 rag 状态对齐。
        fetchBindings(agentName);
      } else if (code === BIZ_RAG_UNAVAILABLE) {
        message.error(`企业微信绑定服务暂不可用：${detail}`);
      } else if (
        code === BIZ_PARAM_ERROR
        && /不存在/.test(detail)
      ) {
        message.error(`agent '${agentName}' 不存在，请先保存 agent`);
      } else {
        message.error(`绑定失败：${detail}`);
      }
    } finally {
      submittingBinding.value = false;
    }
  };

  /** 删除单条绑定（默认连凭证一起删，避免 rag 侧留死凭证）。 */
  const removeBinding = (agentName: string, botCode: string): void => {
    Modal.confirm({
      title: '确认解绑企业微信机器人？',
      okText: '解绑',
      okType: 'danger',
      cancelText: '取消',
      onOk: async () => {
        try {
          await RagBindingResource.unbind({
            agentName,
            bot_code: botCode,
            delete_bot: true,
            hideLoading: true,
          });
          bindings.value = bindings.value.filter((b) => b.botCode !== botCode);
          message.success('已解绑');
        } catch (e: any) {
          const code = extractBizCode(e);
          const detail = extractErrorDetail(e, '解绑失败');
          if (code === BIZ_RAG_UNAVAILABLE) {
            message.error(`企业微信绑定服务暂不可用：${detail}`);
          } else {
            message.error(`解绑失败：${detail}`);
          }
        }
      },
    });
  };

  return {
    bindings,
    loadingBindings,
    listUnavailable,
    submittingBinding,
    bindModal,
    fetchBindings,
    openBindModal,
    closeBindModal,
    submitBind,
    removeBinding,
  };
}
