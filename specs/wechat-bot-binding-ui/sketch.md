**Workspace**: `wechat-bot-binding-ui`
**Created**: 2026-07-02
**Input**: 用户描述: "页面在创建/修改agent的时候，可以绑定企业微信机器人，需要填写一下内容：botCode，encodingAesKey，token,然后调用rag的创建接口；位置放在External Skills下边，风格同上，可以创建/删除；然后在atticus后端代码新增接口，去掉用rag的bind接口，这部分之前的sketch里面应该有描述"

---

## 目标

在 Atticus agent 编辑页 **External Skills** section 下方，新增"**企业微信机器人**" section（对齐 External Skills 卡片风格）：

- 支持"**绑定**"（打开表单填 `botCode` / `token` / `encodingAesKey`，提交 → 调 atticus 后端 → 转发 rag `POST /api/bot-agent/bind`）
- 支持"**解绑**"（卡片删除按钮 → 调 atticus 后端 → 转发 rag `POST /api/bot-agent/unbind`）
- 支持"**回显**"（打开编辑页时拉当前 agent 已绑定的机器人 → 卡片展示）
- 每个 agent 最多绑 **1 个**机器人（前端 UI 层 + 后端 proxy 层 double-check）

之前 `specs/atticus-chat-integration/sketch.md` Phase 2.5 已描述过后端 `rag-bind` / `rag-unbind` proxy，本次是它的**收尾**：加"list 回显 + 前端 UI + corpID 前端不填"。

## 已确认的关键决策（本轮问答）

1. **corpID 前端不出现**：atticus 侧 `WechatBotCredentials.corp_id` / `BindWechatBotRequest.corp_id` 由**必填**改为**可选默认 `""`**；rag 侧同步放宽（依赖，见下）。
2. **列表数据源**：走 **atticus 后端 → rag GET 列表接口**（权威源是 rag），编辑页打开时拉一次。不在 atticus DB 里存冗余。
3. **1 agent : 1 bot**：前端在有绑定卡片时隐藏"绑定"按钮；后端 bind 前先 list 查已有绑定，非空返 409（防竞态 / 防直接调 rag 绕过前端）。
4. **不展示 callback_url**：前端卡片只展示 `botCode`（脱敏后的 token/aesKey 摘要），不展示 `callback_url`；运营在别处已知 URL。
5. **category 固定为常量 `"atticus"`**：`rag_binding_routes.py` 里 `_ATTICUS_CATEGORY="atticus"`，不再作为请求字段 / config-center 项，避免运营误改导致 rag 侧 `category_registry` 找不到；`rag_default_category` config 定义已移除。rag 侧一次性动作：DBA 在 `category_registry` 表里预注册 `atticus`。

## 推荐方案

### 三段改动，主体在 atticus（后端 + 前端），rag 是外部依赖

- **atticus 后端**（小改）：`rag_client.py` + `rag_binding_routes.py` 各加一个 list 方法/endpoint；两处放宽 `corp_id` 到可选默认 ""；bind 前做 1:1 预检。
- **atticus 前端**（新增）：新 `resources/rag-binding.ts` + 新 composable `use-wechat-bot-binding.tsx` + `edit.tsx` 在 External Skills section 之后追加一个 sectionCard。
- **rag 侧**（本次已配套完成）：`GET /api/bot-agent/list?agentIdentifier=xxx&provider=xxx` 已在 `BotAgentBindController` 中实现，走 `BotService.listByProviderAndAgent` + `CategoryBotConfigMapper.selectByProviderAndAgentIdentifier`；`corpID` 一直没有 `@NotBlank`（只有 `token` / `encodingAesKey` 是 `WECHAT` 类型强校验字段），传空串直通。**atticus 侧优雅降级**保留：`list` 502/网络失败时前端展示"未接入 rag / 稍后再试"，不阻塞其他 section 保存。

### UI 交互

进入编辑页 →
- 页面 mount 后异步调 `GET /atticus/agent/config/{agent_name}/rag-bindings`（**仅在 isEdit=true 时调**；新建时 agent 未 create 就没有 bindings）
- **列表非空**（size=1）→ 展示一张卡片："企业微信机器人" 主标题 + `已绑定` Tag + 副行 `绑定人：{applicant} · 绑定于 {timeCreated}` + 删除按钮；隐藏"绑定"按钮（**不展示 `botCode`**——运营在 1:1 语义下没有感知它的需要）
- **列表为空** → 展示占位（"暂未绑定企业微信机器人，点击绑定"） + "绑定"按钮
- 点"绑定" → 弹 `Modal.form`：两字段（`token` 必填 + `encodingAesKey` 必填）→ 提交调 `POST rag-bind` → 成功后把返回的 record 塞入本地列表 + `message.success`；失败按后端 http 状态映射错误提示
  - `botCode` 由后端按 `atticus_{agent_name}` 拼，前端不再暴露，避免运营手填出错（1:1 语义下也没意义）
- 点"删除" → `Modal.confirm` 二次确认 → 调 `POST rag-unbind`（默认 `delete_bot=true`，把 rag 侧 category_bot_config 记录一起删，避免残留死凭证）→ 从列表移除 + `message.success`

### 数据流

```
[编辑页 mount, isEdit=true]
  → GET /atticus/agent/config/{agent_name}/rag-bindings
     → atticus proxy → rag GET /api/bot-agent/list?agentIdentifier={agent_name}&provider=atticus
     → 返回 records[]（当前 UI 只取第一条）

[用户点绑定 → 表单提交]
  → POST /atticus/agent/config/{agent_name}/rag-bind
     body: {bot_code?, token, encoding_aes_key}  // corp_id 默认 "" 由后端注入
     → atticus proxy 预检：已有绑定 → 409
     → atticus proxy → rag POST /api/bot-agent/bind
     → 返 {bot_code, callback_url, record}

[用户点删除]
  → POST /atticus/agent/config/{agent_name}/rag-unbind
     body: {bot_code, delete_bot: true}
     → atticus proxy → rag POST /api/bot-agent/unbind
```

## 改动点

### atticus 后端（Python）

- `src/atticus/infra/rag_client.py`
  - `WechatBotCredentials`：`corp_id: str = ""`（改为默认 ""；仍是 str，不是 Optional，避免 rag 侧 JSON key 缺失）
  - 新增方法 `RagClient.list_wechat_bots_by_agent(*, agent_identifier: str, provider: str = "atticus") -> list[dict[str, Any]]`
    - GET `{base_url}/api/bot-agent/list?agentIdentifier=xxx&provider=atticus`
    - 复用 `_join_url` + `httpx.AsyncClient`；沿用 `RagClientError`（业务码非 0 或 5xx 抛）
    - 返回 rag 侧 `body.list` 数组（每项即 `category_bot_config` record）
  - `bind_wechat_bot`：`payload["botConfig"]["corpID"]` 允许 `""`（当前代码就是原样透传，改动零；只需 dataclass 默认值到位）

- `src/atticus/api/agent/rag_binding_routes.py`
  - `BindWechatBotRequest.corp_id`：`str = Field(default="", description="企微 corpID（可选，缺省 ""）")`（去掉 `min_length=1`）
  - `bind_rag` handler 里 `req.corp_id.strip()` 不变（`"".strip() == ""`，rag_client 层照旧透传）
  - **新增 endpoint** `GET /{agent_name}/rag-bindings`：
    ```python
    @router.get("/{agent_name}/rag-bindings", ...)
    async def list_rag_bindings(
        agent_name: str = Path(...),
        current_user: CurrentUser = Depends(get_current_user),
        rag: RagClient = Depends(_get_rag_client),
    ) -> dict[str, list[dict[str, Any]]]:
        _validate_agent_name(agent_name)
        try:
            records = await rag.list_wechat_bots_by_agent(
                agent_identifier=agent_name, provider="atticus"
            )
        except RagClientError as e:
            ...  # 沿用 _map_rag_error_to_http；502 时前端做"未接入 rag"降级
        return {"list": records}
    ```
  - `bind_rag` 加 **1:1 预检**：调 `rag.list_wechat_bots_by_agent(...)`，若返回非空 → `raise HTTPException(status_code=409, detail="该 agent 已绑定企业微信机器人，请先解绑后再绑定")`
    - 位置：紧跟 `_validate_agent_name` / `AgentConfigStore.get_config` 之后，`bind_wechat_bot` 之前
    - 若 list 调用本身 502（rag 短暂不可达）→ 不阻塞 bind，记 warn log 后继续（避免 rag list 抖动导致所有绑定都失败）；由 rag 侧唯一键兜底

- `src/atticus/api/agent/rag_binding_routes.py::_map_rag_error_to_http`
  - 无需改；`list` 复用同一份映射

- `src/atticus/main.py`
  - 无需改（router 已注册 Phase 2.5）

### atticus 后端测试

- `tests/infra/test_rag_client.py` — 新增 3 个 case：
  - `test_list_wechat_bots_by_agent_success`（mock httpx 返 `{status:{code:0}, body:{list:[{...}]}}`，断言返回 list）
  - `test_list_wechat_bots_by_agent_empty`（返回空列表 → 空数组）
  - `test_list_wechat_bots_by_agent_rag_5xx_raises`（500 → RagClientError）
  - `test_bind_with_empty_corp_id_passes_through`（`WechatBotCredentials(corp_id="", ...)` → payload `botConfig.corpID == ""`）

- `tests/api/agent/test_rag_binding_routes.py` — 新增 4 个 case：
  - `test_list_rag_bindings_returns_records`（stub `list_wechat_bots_by_agent` 返一条 → GET 返 `{list:[{...}]}`）
  - `test_list_rag_bindings_agent_name_invalid`（bad path → 400）
  - `test_bind_rejects_when_already_bound`（`list_wechat_bots_by_agent` 返非空 → POST bind 返 409）
  - `test_bind_succeeds_when_list_transient_error`（`list` 抛 RagClientError → 继续 bind 不阻塞，记 warn）
  - `test_bind_accepts_empty_corp_id`（body 无 corp_id → 200，rag_client 收到 corp_id=""）

### atticus 前端（Vue + JSX）

- `frontend/src/resources/rag-binding.ts` — **新增**
  ```ts
  import { assign, customGet, customPost } from '@yqg/resource';

  /**
   * 企业微信机器人绑定接口。
   *
   * 后端约定：
   * - list:   GET  /atticus/agent/config/:agentName/rag-bindings
   *           响应：{ status:{code:0}, body:{ list: [ { botCode, agentIdentifier, ...} ] } }
   * - bind:   POST /atticus/agent/config/:agentName/rag-bind
   *           body: { bot_code?: string, token: string, encoding_aes_key: string }
   *           响应：{ body: { bot_code, callback_url, record } }
   *           409: 已绑定
   * - unbind: POST /atticus/agent/config/:agentName/rag-unbind
   *           body: { bot_code: string, delete_bot?: boolean }
   */
  export default assign({
    urlPrefix: '/atticus/agent/config',
    listBindings: customGet(':agentName/rag-bindings'),
    bind: customPost(':agentName/rag-bind'),
    unbind: customPost(':agentName/rag-unbind'),
  });
  ```

- `frontend/src/pages/config/use-wechat-bot-binding.tsx` — **新增**（composable，对齐 `use-external-skills.tsx` 风格）
  - 内部 state：
    - `bindings: Ref<WechatBotBinding[]>`（`{ botCode, agentIdentifier, provider, applicant?, timeCreated?, ... }`；`botCode` 仅内部 unbind 时用，不向用户展示）
    - `loading: Ref<boolean>`（拉列表 loading）
    - `submitting: Ref<boolean>`（bind/unbind 提交中）
    - `bindModal: reactive({ visible, token, encodingAesKey })`（`botCode` 由后端按 `atticus_{agent_name}` 拼，前端不暴露）
  - 暴露方法：
    - `fetchBindings(agentName: string)` — 编辑页 mount / agent_name 变化时调
    - `openBindModal()` / `closeBindModal()`
    - `submitBind(agentName: string)` — 提交表单；成功后 push 到 `bindings.value`；409 提示"该 agent 已绑定"
    - `removeBinding(agentName: string, botCode: string)` — Modal.confirm 二次确认；成功后从 list 移除
  - 错误处理：
    - `list` 502 / 503 → `bindings.value = []` + `message.warning('企业微信绑定服务暂不可用')`，允许后续重试
    - `bind`：400（凭证/参数错） → `message.error(detail)`；409（已绑定） → `message.warning('该 agent 已绑定')`；502/503 → 提示网络异常
    - `unbind` 类似

- `frontend/src/pages/config/edit.tsx` — **改**
  - 顶部 imports：
    ```ts
    import { useWechatBotBinding } from './use-wechat-bot-binding';
    ```
  - `setup()` 里初始化 composable（在 `useExternalSkills(...)` 附近）：
    ```ts
    const {
      bindings, loadingBindings, submittingBinding,
      bindModal,
      fetchBindings, openBindModal, submitBind, removeBinding,
    } = useWechatBotBinding();
    ```
  - `loadConfig` 成功分支尾部（已看到 `externalSkills.value = ...` 处，约 line 1656 附近）追加：
    ```ts
    if (isEdit.value) {
      fetchBindings(formData.value.agent_name);
    }
    ```
  - 在 External Skills 的 `</div>` 之后（约 line 3999 后、"更多" section 之前）追加**新 sectionCard**：
    - `sectionHeader`：icon 用 `WechatOutlined` / `RobotOutlined`（tint 蓝紫色，跟 External Skills 的青色区分）；标题 "企业微信机器人"；副标题 "绑定企业微信机器人接收消息（每个 agent 最多绑定 1 个）"
    - 右上角 `{bindings.value.length} / 1` Tag + "绑定"按钮（仅 `bindings.value.length === 0` 时可见）
    - `capabilityGrid` 里渲染 `bindings.value.map((b) => <BindingCard/>)`：
      - 左侧 icon（复用 `s.capabilityIcon` + `WechatOutlined`）
      - 中间 `s.capabilityInfo`：主标题 "企业微信机器人" + "已绑定" 绿色 Tag；副行 `绑定人：{applicant} · 绑定于 {timeCreated}`（**不展示 `botCode` / `agentIdentifier` / `provider`** 等技术字段）
      - 右侧删除按钮（`type=text danger icon=DeleteOutlined`，`onClick={() => removeBinding(...)}`）
    - 空态占位（复用 external skills 的空态 pattern）：`点击「绑定」添加`
  - **表单 Modal**（复用 ant-design `Modal` + 三个 `Input`）：
    - ~~`botCode`~~：不再展示；后端固定按 `atticus_${agent_name}` 拼，前端在提示文案里写明该规则
    - `token`：必填，`Input.Password` 遮罩
    - `encodingAesKey`：必填，`Input.Password` 遮罩
    - 底部"确定" `loading={submittingBinding.value}` / "取消"
  - **不影响 agent_config 保存流程**：绑定/解绑独立于"保存 agent"按钮（沿用 Phase 2.5 决策 #9：显式独立按钮），不进 `formData.value` 也不进 `AgentConfigResource.update` 的 payload
  - **新建 agent 场景**：`isEdit=false` 时整个 section 展示灰色禁用态 + 提示"请先保存 agent，再来绑定企业微信机器人"（因为 rag 侧需要 `agentIdentifier=agent_name`，agent 未保存就没确定名字；也避免 rag 侧留死引用）

### atticus 前端测试

- 无自动化测试基建强要求（前端目前没有 vitest / cypress 覆盖 edit.tsx；沿用现状）；手动验证见"验证方式"

### rag 侧（外部依赖，不在本次实施范围）

rag 侧配套改动已在本次一并完成（`rag-api` / `rag-core` 模块）：

- **新增** `GET /api/bot-agent/list?agentIdentifier=xxx&provider=xxx`（默认 `provider=atticus`）
  - Controller：`BotAgentBindController#list`，与 `bind` 共享 `AskServiceFactory.isProviderRegistered` 白名单
  - Service：`BotService#listByProviderAndAgent(provider, agentIdentifier)`，两参数都必填
  - Mapper：`CategoryBotConfigMapper#selectByProviderAndAgentIdentifier` (JDBC where `provider=? and agent_identifier=?`)
  - 返回 `{ status:{code:0}, body: [CategoryBotConfigRecord, ...] }`（body 是**裸数组**；atticus `RagClient.list_wechat_bots_by_agent` 同时兼容 `body.list` 和裸数组两种 shape）
  - 单测：`BotAgentBindControllerTest`（+4 case）+ `BotServiceUpsertTest`（+3 case），全部通过
  - 参数：`agentIdentifier`（必填）+ `provider`（可选，默认 `atticus`）
  - 无需鉴权（对齐 Phase 2.5 决策）
- **改** `BotAgentBindController.bind`：`botConfig.corpID` 允许空字符串（去 `@NotBlank`/`@NotEmpty` / 若靠 pojo default 校验，改成 `@Size(max=64)`）

## 验证方式

- 运行 `pytest tests/api/agent/test_rag_binding_routes.py tests/infra/test_rag_client.py -v` 全部通过（覆盖 list 新分支 + corp_id="" 分支 + 1:1 冲突分支）
- 静态代码扫描（**调用 static-code-scanner skill 执行**）→ Blocker/High = 0（仅新引入 issue）
  - 执行: 调用 `static-code-scanner` skill，传入 sources（仅走 skill 的 Step 1-3 扫描+报告，不进入 skill Step 4 交互）
  - sources: `src/atticus/infra/rag_client.py`, `src/atticus/api/agent/rag_binding_routes.py`, `frontend/src/resources/rag-binding.ts`, `frontend/src/pages/config/use-wechat-bot-binding.tsx`, `frontend/src/pages/config/edit.tsx`
  - 独立执行: 不依赖编译/测试结果（禁止编译，不需要编译产物）
  - 跳过条件: Sonar 服务不可达 / skill 不可用
  - Medium/Low: 仅记录说明，不阻塞门禁
- 本地起 atticus 后端（`make server-local`），前端 `frontend/` `npm run dev`，浏览器登录后进入 agent 编辑页手动验证：
  1. 打开一个已保存的 agent 编辑页，External Skills 下方能看到"企业微信机器人" section，为空态
  2. 点"绑定" → 表单弹出 → 填 `token` 与 `encodingAesKey` → 确定 → 提示成功 + 卡片出现 + "绑定"按钮消失
  3. 再点"绑定"（若能触发）应该被"绑定"按钮消失而无法操作；直接 curl POST rag-bind 应返 409
  4. 点卡片"删除" → 二次确认 → 卡片消失 + "绑定"按钮回来
  5. 刷新页面 → 上一步的绑定状态正确回显（走 list 接口）
  6. 停掉 rag 服务再刷新 → 卡片列表清空 + 出现"企业微信绑定服务暂不可用"warning，页面其他部分不崩
  7. 新建 agent 场景 → section 展示禁用态 + 提示先保存

## 风险与假设

- **假设 1**（已解除）：rag 侧新增 `GET /api/bot-agent/list` 已在本次一并交付，无需跨仓协调；`corpID` 从 `BotService.valid()` 起就没做 `@NotBlank` 检查（仅校验 `token`+`encodingAesKey`），本次直接传 `""` 直通。rag 侧改动清单见 `实现要点 §2` 与 `Alignment 报告`。
- **假设 2**：`corp_id=""` 后 rag 侧对企微 corpID 的校验/密钥推导逻辑仍可正常工作（因为回调解密只需要 `token` + `encodingAesKey`，`corpID` 主要用于反向下发消息；本次场景是入向解密，`corpID` 可选合理）。**验证点**：联调时确认企微入向消息能正常解密处理。
- **风险 1**：若两个运营几乎同时点绑定同一 agent，前端 list 拉取窗口内可能都能通过 UI 校验；后端 1:1 预检在 `list` 抖动时降级放行 → 依赖 rag 侧 `bot_code` UNIQUE 兜底（不同人填不同 botCode 时 rag 侧不冲突，会成功创建 2 条，此时 atticus list 会展示第一条并隐藏"绑定"按钮，第二条要靠删掉第一条再看到）。**兜底**：sketch 里 rag list 顺序稳定即可，运营侧不太可能双开操作，可接受。
- **风险 2**：删除时 `delete_bot=true` 会一并抹掉 rag 侧凭证记录，若运营误操作后想恢复需要重新填 token/aesKey。**决策**：这是有意为之——避免 rag 侧留"能收消息但没 agent 路由"的死凭证；UI 二次确认里明确写"删除后需要重新在企微后台配置回调"。
- **风险 3**：Atticus 侧 agent 删除时（`AgentConfigStore.delete_config_by_id`）未联动 rag unbind，导致 rag 侧留死引用。**沿用 Phase 2.5 决策**：不做联动，rag 侧收到消息时 `AtticusAskService` fallback opensearch。**Out of scope**：agent 删除联动清理属于运营流程，本 sketch 不覆盖。
- **风险 4**：新建 agent（`isEdit=false`）流程被降级为"先保存再绑定"，运营需要多一次点击。**判断可接受**：新建 agent 本身就要走"填写→保存→验证"，绑定 bot 属于 second-order 动作，多一次提交不影响主链路。

## External References

| 类型 | 链接/引用 | 说明 |
|------|-----------|------|
| 前置 sketch | `specs/atticus-chat-integration/sketch.md` § "Phase 2.5 修订" | 后端 rag-bind/rag-unbind proxy 的原始设计，本次是它的收尾（补 list + 前端 UI） |
| 前置 sketch | `specs/atticus-chat-integration/phase-notes.md` § "Phase 2.5 修订" | Phase 2.5 决策历史（1 bot=1 agent，`delete_bot=true` 语义等） |
| 联调 checklist | `specs/atticus-chat-integration/manual-integration-test.md` | 现有 curl 联调步骤；本次实现完成后需追加 list + 1:1 冲突两条 case |
| 现有 UI 参考 | `frontend/src/pages/config/edit.tsx` L3677-L3999 (External Skills sectionCard) | 新 section 的样式/结构对齐参考 |
| 现有 composable 参考 | `frontend/src/pages/config/use-external-skills.tsx` | 新 `use-wechat-bot-binding.tsx` 的组织方式对齐参考 |
