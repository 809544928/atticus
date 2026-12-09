**Workspace**: `ticket-system`
**Created**: 2026-06-03
**Input**: 用户描述: "设计基本搞定了现在是不是可以开始做代码实现了 —— Atticus 自定义工单系统,设计文档见飞书 https://fintopia.feishu.cn/docx/HmXZdDRU4ohWmZxZ4iCc7Jqbnud"

---

## 目标

让 Atticus 承接自定义告警,在平台内完成工单生命周期闭环:创建 → 分析 → 确认 → 验证(POST CHECK) → 关闭,可选外部回写。第一版做全九章:核心闭环 + 告警源 API 接入(含接入方 token 鉴权) + 真发通知 + 回写。

**前端**:第一版做工单列表页 + 右侧详情抽屉(分析报告展示、事件流时间线、确认/重分析/提交修复操作、验证进度)+ 人工手动建单。**视觉沿用现有 `global.less` 设计系统**(主色/字体/token 全部复用,仅扩展一个 `--color-verify: #00B4A6`),以高保真原型 [prototype.html](./prototype.html) 为**像素级基准**实现;功能交互/数据流参考 alert-analysis 的成熟实现。与现有 inspection/alert-analysis 视觉保持一致。

**不做**:分派、值班组、转交、超时升级、多级升级、排班(设计已明确排除)。

## 关键决策(已对齐)

- **数据**:只建两个集合 `tickets`、`ticket_events`,照抄 `InspectionTaskStore` 的 Store + 索引模式。
- **配置**:`config` 来源「事件入参优先 + 全局默认兜底」,全局默认走 Config Center(`TICKET_CONFIGS`),创建时合并快照写入 `Ticket.config`,后续只读快照。
- **分析/回写触发**:复用 `LLMTaskPool.submit()`(已有 `PRIORITY_ALERT_ANALYSIS`)。
- **POST CHECK 驱动**:新增 YJob handler `VerifyTickJob`,每分钟 cron 扫 `verify_state.next_run_at` 到期工单。
- **Agent 运行**:复用 `BaseAgent.run(query, session_id, trace_id, context)`,trace_id 走 `generate_trace_id()`,上下文走现有 `RequestContext`。
- **通知**:复用 `send_inspection_notify(content, group_id, user_ids)`(底层 POST 公司 alert-api 企微接口)。**接收人由事件携带 `group_id`/`user_ids`**,入库存进 `source_meta`,通知时读出来发。**去掉设计里的 "webhook" 措辞**(项目无通用 webhook 发送能力)。
- **接入方鉴权**:新增 `X-Atticus-Token` 入站 M2M 鉴权(现有只有用户 Cookie SSO,无 M2M),参考 Grafana service-account-token 出站模式反向实现;token ↔ source 绑定。

## 推荐方案

新增一个 `ticket` 垂直切片,完全对标现有 `inspection` 模块的分层(store / service / api / executor handler / schemas),最大化复用基建,不引入新框架。

分层落点:
- 数据层:`infra/ticket_store.py`(2 个 Store)
- 模型层:`models/ticket_models.py`(Mongo 文档模型) + `models/ticket_schemas.py`(API 出入参)
- 业务层:`services/ticket_service.py`(状态机 + 配置合并 + 事件追加) + `services/ticket_agent_service.py`(拉起分析/验证/回写 Agent) + `services/ticket_notify.py`(包一层 `send_inspection_notify`)
- 接入层:`api/ticket/routes.py`(intake/confirm/reanalyze/list/detail) + `infra/intake_auth.py`(X-Atticus-Token 校验)
- 调度层:`executor/handlers/verify_tick_handler.py`(POST CHECK)
- 配置:`infra/config_definitions.py` 增 `TICKET_CONFIGS`

## 相关改动 & 步骤

### 1. 数据模型与 Store
- `src/atticus/models/ticket_models.py`(新增)— `Ticket`、`TicketEvent` Pydantic 模型,字段严格按设计 3.1 / 3.2:
  - `Ticket`: `ticket_id`(`generate_uuid(prefix="tic")`)、`source`、`idempotency_key`、`title`、`description`、`priority`(P0-P3 enum)、`status`(4 态 enum)、`config`(sops/verify_plan)、`source_meta`(occurred_at/evidence_links/summary/source_payload/**notify**: group_id/user_ids)、`verify_state`、`created_at`、`updated_at`
  - `TicketEvent`: `event_id`、`ticket_id`、`kind`(created/transition/agent_started/agent_failed/analysis/verify/notified/writeback)、`actor`、`payload`、`created_at`
  - 枚举:`TicketStatus`、`TicketEventKind`、`Priority`
- `src/atticus/infra/ticket_store.py`(新增)— 照抄 `infra/inspection_store.py::InspectionTaskStore` 结构:
  - `TicketStore`:`ensure_indexes()` 建 `idempotency_key` 唯一稀疏索引 + `verify_state.next_run_at` 查询索引 + `status`/`created_at`;CRUD + `find_due_for_verify(now)` + 原子更新 `verify_state` 的方法
  - `TicketEventStore`:`append(event)`、`list_by_ticket(ticket_id)`、`get_latest(ticket_id, kind)`(取最新 analysis)
- `src/atticus/main.py`(改)— lifespan 内 `await TicketStore().ensure_indexes()` / `TicketEventStore().ensure_indexes()`,照 `main.py:81-92` 现有写法追加。

### 2. 全局默认配置
- `src/atticus/infra/config_definitions.py`(改)— 新增 `TICKET_CONFIGS`(对标 `agent_model_routing`):`ticket_default_sops`(JSON)、`ticket_default_verify_plan`(JSON)、`ticket_default_priority`(str,默认 `P3`)、`ticket_default_notify_group`(str,可选兜底)、`ticket_default_agent_name`(str,分析/验证/回写默认 Agent,空则回落 coordinator)、`ticket_intake_tokens`(JSON `{token: source}`,intake 鉴权用)。读取走 `get_config_value("ticket_*")`。

### 3. 接入层 + 鉴权
- `src/atticus/infra/intake_auth.py`(新增)— `X-Atticus-Token` 校验依赖,token→source 映射(第一版可从 Config Center JSON `ticket_intake_tokens` 读 `{token: source}`),失败 401。
- `src/atticus/models/ticket_schemas.py`(新增)— 标准事件入参(兼容 camelCase/snake_case,service 内转 snake_case)、`/confirm`、`/reanalyze` 等动作请求/响应、列表/详情响应。
- `src/atticus/api/ticket/routes.py`(新增)— 对标 `api/inspection/routes.py`,统一挂在 `/atticus/ticket` 前缀(与现有 `/atticus/*` 约定一致,**非** `/api/ticket`):
  - `POST /atticus/ticket/intake`(告警源接入,`Depends(verify_intake_token)` 走 `X-Atticus-Token`)→ 鉴权 + 幂等 + 建单 + 投递分析任务,返回 `{status, body.ticketId, deduped}`
  - `POST /atticus/ticket/create`(**前端人工建单**,`Depends(get_current_user)` 用户 Cookie,`source` 固定为 `atticus.page`,`actor=user:<email>`)→ 复用同一条 `create_ticket` 链路;入参为简化表单(title/description/priority/sops 选择/notify),走全局默认兜底
  - `POST /atticus/ticket/{id}/confirm` / `reanalyze` / `false-positive` / `manual-verify`(`Depends(get_current_user)` 用户 Cookie)→ 状态流转,返回最新详情
  - `GET /atticus/ticket` 列表(分页/全文/多维筛选/排序/KPI 计数) / `GET /atticus/ticket/{id}` 详情(含事件流 + 最新分析报告)
- 注意:`create_ticket` service 入口同时支持「机器事件入参」和「前端表单入参」两种构造来源,经 `build_internal_event` 归一为内部事件后走同一建单逻辑。
- `src/atticus/main.py`(改)— lifespan 内 `app.include_router(ticket_router)` 挂上 ticket router(照现有 inspection router 注册方式)。

### 4. 业务逻辑 / 状态机
- `src/atticus/services/ticket_service.py`(新增):
  - `create_ticket(event)`:合并配置(事件优先,全局兜底,priority 兜底 P3)→ 算 `idempotency_key`(`source:external_id`,无则 `source:sha256(title+occurred_at+content)`)→ 唯一索引去重 → 写 `Ticket` + `created` 事件 → enqueue 创建通知 → `pool.submit(analyze)` → 返回。
  - `transition(ticket_id, to_status, actor, reason)`:校验合法流转(4.2 状态机:pending_analysis→pending_confirm→pending_verify→closed,带 confirm→analysis 重分析、verify→confirm 回退),写 `transition` 事件 + 更新 `status`/`updated_at`。
  - `confirm`:进入 pending_verify 时初始化 `verify_state`(`next_run_at = now + initial_delay_min`,锁定 `analysis_event_id`)。
  - `append_event(...)` 统一事件追加。
- `src/atticus/services/ticket_agent_service.py`(新增):构造 `session_id`/`trace_id`/`ticket_id`/`investigation_context`,调 `BaseAgent.run()`;analysis 读 `config.sops.analysis`+`fix_plan` SOP 与 `source_meta` 作为输入,异常重试 3 次失败写 `agent_failed`;verify 读 `verify` SOP 返回 pass/fail/undecidable;writeback 读 `writeback` SOP + 用户 MCP/tools。产物各追加一条 `TicketEvent`。
- `src/atticus/services/ticket_notify.py`(新增):包 `send_inspection_notify`,渲染模板 + 去重键合并,从 `source_meta.notify` 取 `group_id`/`user_ids`(空则用全局默认 group),发送后写 `notified` 事件。

### 5. POST CHECK 调度
- `src/atticus/executor/handlers/verify_tick_handler.py`(新增)— 对标 `executor/handlers/inspection_handler.py`:每分钟被 YJob 调起 → `TicketStore.find_due_for_verify(now)` → 逐单调 verify Agent → 写 `verify` 事件 + 更新 `verify_state`(undecidable 不计 `runs_executed` 只推后 `next_run_at`;连续通过达 `consecutive`→closed 并按需投递 writeback;`runs_executed≥max_runs` 未过→回 pending_confirm)。
- YJob 注册(**已核实**):无 Python 侧集中 handler 注册表,分发靠 `yjob_executor.YJobExecutor` 的 `@executor.handler(class_name)` 装饰器。落地:`infra/yjob_client.py` 新增 `VERIFY_TICK_JOB_CLASS_NAME` 常量 + `create_verify_tick_job`(分钟级 cron);`executor/handlers/verify_tick_handler.py::register` 用 `@executor.handler` 注册;`executor/handlers/__init__.py::register_all` 调 `register_verify_tick`。handler 内 `run_on_main_loop(run_due_verifications())` 把异步逻辑投回主事件循环。
- 本地兜底(**已落地**):集团 YJob 未在本环境部署时 `get_yjob_config()` 为空,`main.py` lifespan 起一个 asyncio 周期任务每分钟跑一轮 `run_due_verifications`;配置了 YJob 则由调度中心驱动,不重复执行。

### 6. 回写(第九章)
- 复用 `ticket_agent_service` 的 writeback 路径:工单进入 `closed` 且 `config.sops.writeback` 存在时 `pool.submit(writeback, ticket_id)`,Agent 按 SOP 调 MCP/tools,追加 `writeback` 事件记录工具真实返回 + trace_id;不做平台级重试,以 `ticket_id` 作幂等键。

### 7. 前端(Vue 3 + Ant Design Vue + @yqg/max)

技术栈与组织已探明:`@yqg/max` **显式路由**(`.maxrc.ts` 的 `routes` 配置,非约定式扫描)、`@yqg/resource` 封装 API、`marked` 渲染 Markdown、全 TSX(`defineComponent` + Composition API)、Ant Design Vue 4.2.1。

**设计已定稿** —— 经 `frontend-design` skill + 多轮交互对齐,产出高保真可运行原型 [prototype.html](./prototype.html)(实现时以此为像素级基准)。设计语言**完全沿用现有 [global.less](../../frontend/src/global.less) 设计系统**(主色 `#6C5CE7`、亮色、PingFang SC / SF Mono、现有 `--color-* / --space-* / --radius-* / --shadow-*` token),只在状态机色板上扩展一个 `--color-verify: #00B4A6`(待验证青色)。**长在现有体系里,不另起炉灶。**

**定稿后的核心交互决策**(实现必须遵循):
1. **单页收敛**:所有功能(列表/筛选/详情/处理/建单)都在左侧菜单「工单管理」这一个页面完成,详情走抽屉、建单走弹窗,不跳路由页。
2. **整页 = 一张工单大列表**(非左右分栏):每行 7 列高密度信息(优先级 / 工单[标题+ticketId+source+标签] / 状态 / 负责人 / 接收组 / 更新时间 / 操作)。左缘状态色条 + 行内状态胶囊;"我的"工单头像紫描边 + "·我"标记;`verify` 行内联 mini POST CHECK 进度;行尾快捷操作(`pending_confirm` 行直出"✓"确认按钮)。
3. **强化筛选**(应对海量工单):第一行 = 全文搜索(标题/ticketId/source/描述)+ 多维下拉(优先级/来源/接收组/时间);第二行 = 快捷范围 chip(只看我的[默认]/我创建的/我的接收组/🔥P0未关闭/⏳停留>1天)+ 活动筛选可删标签 + 清空 + 排序。顶部 4 个 KPI 卡 = 一级状态快筛(全部/待分析/待确认/验证中/已关闭)。
4. **点工单 → 右侧抽屉(720px)**:从上到下 = 标题+元信息 → **状态流转进度条(4 段,已完成填实、当前段脉动 —— 本页视觉主线)** → **常驻处理操作区(紧贴进度条下方,点开即见,不藏 Tab 里)** → Tab(分析报告[默认展开] / 事件流)。
5. **处理操作区随状态变形**:`pending_confirm` → 「✓ 确认已修复」/「↻ 重新分析」/「⊘ 误报关闭」+ 备注框;点确认后**原地**切换为 POST CHECK 验证进度 + 人工判定按钮;关闭后变"已关闭"。
6. **分析报告全屏阅读**:报告卡片右上角「⤢ 全屏」按钮 → 900px 居中沉浸阅读层(正文收窄 760px、行距放宽),应对长报告;ESC 优先关全屏。

落地文件:
- `frontend/src/resources/ticket.ts`(新增)— 对标 [resources/inspection.ts](../../frontend/src/resources/inspection.ts):`urlPrefix: '/atticus/ticket'`,定义 `listTickets`(customGet,带分页/多维筛选/排序参数)、`getTicketDetail`(事件流随详情一并返回,**无独立 getEvents**)、`createTicket`(customPost,人工建单)、`confirm`、`reanalyze`、`falsePositive`、`manualVerify`。
- `frontend/src/pages/ticket/index.tsx`(新增)— 主页面:KPI 状态条 + 强化筛选栏 + 工单大列表 + 分页。数据流(分页/轮询/toast/错误处理)参考 alert-analysis。
- `frontend/src/pages/ticket/components/`(新增):
  - `TicketDrawer.tsx` — 详情抽屉容器(进度条 + 常驻操作区 + Tabs)
  - `StatusPipeline.tsx` — 4 段状态流转进度条
  - `ActionZone.tsx` — 常驻处理操作区(按 status 变形:确认操作 ↔ 验证进度)
  - `EventTimeline.tsx` — 事件流时间线
  - `ReportRenderer.tsx` — Markdown 报告渲染 + 全屏阅读层(复用 [alert-analysis/markdown.ts](../../frontend/src/pages/alert-analysis/markdown.ts) 的 `renderMarkdown`)
  - `CreateTicketModal.tsx` — 人工建单弹窗(title/description/priority 色块选择/可选 SOP/notify group),提交调 `createTicket`
- `frontend/src/pages/ticket/{styles.ts,types.ts}`(新增)— `styles.ts` 用 `var(--color-*)` 等现有 token(参考 alert-analysis/styles.ts 的 `v()` 模式),仅新增 `--color-verify`;`types.ts` 与后端 `ticket_schemas` 字段严格对齐(尤其 status 枚举、事件 kind、verify_state 字段名)。
- 菜单/路由(**已核实**):菜单**由 [`frontend/.maxrc.ts`](../../frontend/.maxrc.ts) 的 `routes` 显式配置驱动**(`@yqg/max` 用显式路由,**非**约定式扫描,也**无后端 `/api/config/routes`**)。新增页面注册为 **`/ticket`**,菜单项 `{title:"工单管理", icon:"FileTextOutlined"}`,排在「SOP Harness」之后。`FileTextOutlined` 此前未在 [app.ts](../../frontend/src/app.ts) 的 iconMap 注册,已补上 import + iconMap 项,否则菜单图标不显示。

## 验证方式

- **UT(纯逻辑)**:
  - 运行 `tests/.../test_ticket_service.py` 覆盖:配置合并(事件优先/全局兜底/priority 兜底 P3)、`idempotency_key` 两种算法、状态机合法/非法流转、`verify_state` 初始化与三种判定分支(pass 累计/fail 清零/undecidable 不计数)。用 `@pytest.mark.parametrize` 覆盖多状态流转(对齐 CLAUDE.md 测试约定)。
- **集成测试(接口/模块交互)**:
  - 运行 `tests/.../test_ticket_api.py`:`POST /intake` 带合法/非法 `X-Atticus-Token`(401)、重复 `external_id`(返回 deduped=true 同一 ticketId)、confirm 流转后 `verify_state` 正确初始化。
  - 走 `agent-testing` skill 起本地服务,真实跑一遍 intake→分析 Agent 产出 analysis 事件→confirm→VerifyTickJob 手动 trigger→verify 事件→closed,核对 MongoDB `tickets`/`ticket_events` 与 Langfuse trace。
- **通知**:第一版真发,先用测试 `group_id` 跑一次 `send_inspection_notify`,确认企微群收到创建/分析完成/验证结论/关闭四类通知。
- **前端(UI 交互 + 设计)**:设计已定稿,以 [prototype.html](./prototype.html) 为像素级基准实现。完成后 `frontend` 目录 `npm run dev` 启动,人工验证:列表加载+分页;**强化筛选**(全文搜索 / 多维下拉 / 快捷范围 chip / KPI 快筛 / 活动筛选删除与清空)生效;"只看我的"能在海量工单中筛出本人工单;新建工单弹窗提交后列表刷新;点工单弹出抽屉,**进度条 + 常驻操作区 + 分析报告一屏直出**;分析报告「全屏」按钮可铺满阅读、ESC 退出;在 `pending_confirm` 点「确认已修复」后操作区原地切换为验证进度、状态流转到 `pending_verify`;事件流时间线渲染正常。无 E2E 框架时用 AI 浏览器验证。

## 已知风险与假设

- ~~**YJob handler 注册链路**~~(**已核实/已落地**):无 Python 侧集中注册表,分发靠 `yjob_executor.YJobExecutor` 的 `@executor.handler(class_name)` 装饰器,中心注册点 `executor/handlers/__init__.py::register_all`。集团 YJob 未在本环境部署时(`get_yjob_config()` 为空)`create_job` 返回 None,已在 `main.py` lifespan 加 asyncio 分钟级本地兜底跑 POST CHECK。
- **接入方 token 管理**:第一版用 Config Center JSON 静态维护 `{token: source}`,无签发/吊销后台;够用但非长久方案,后续可能要独立 token 表。
- **通知模板与去重键**:设计未定具体模板文案和去重键粒度,实现时按"工单+节点"做去重键,文案先简版。
- **camelCase/snake_case 兼容**:入参兼容转换的具体实现需确认现有是否有公共工具(对标 chat/inspection schemas 的处理),避免重复造轮子。
- ~~**前端约定式路由 + 菜单 meta**~~(**已核实更正**):`@yqg/max` 菜单由 [`frontend/.maxrc.ts`](../../frontend/.maxrc.ts) 的 `routes` 显式配置驱动,**无后端 `/api/config/routes`、也非约定式 pages 扫描**(sketch 原假设有误)。新增 `/ticket` 已在 `.maxrc.ts` 追加,`FileTextOutlined` 已补进 [app.ts](../../frontend/src/app.ts) iconMap。
- **前端设计基准**:UI 决策已锁定在 [prototype.html](./prototype.html)(整页列表 + 强化筛选 + 720px 详情抽屉 + 进度条 + 常驻操作区 + 报告全屏)。原型为纯静态演示,实现时需把样例数据换成真实接口数据、把克隆 DOM 的全屏方案改为单一数据源渲染(`renderMarkdown` 产物同时挂内联区与全屏层)。新增 `--color-verify` 需加进 global.less。
- **前端字段契约**:`pages/ticket/types.ts` 必须与后端 `ticket_schemas` 出参严格对齐(尤其 status 枚举值、事件 kind、verify_state 字段名),实现时以后端 schema 为准。
- **设计一致性**:定稿决策为**沿用现有 global.less 设计系统**(主色/字体/token 全部复用),仅扩展一个 `--color-verify`;与 inspection/alert-analysis 视觉保持一致,复用 `@yqg/max` 布局壳(顶栏/菜单/登录态)。

## External References

| 类型 | 链接/引用 | 说明 |
|------|-----------|------|
| 设计文档 | [Atticus 自定义工单系统设计(飞书)](https://fintopia.feishu.cn/docx/HmXZdDRU4ohWmZxZ4iCc7Jqbnud) | 本 sketch 的需求来源,九章完整设计 |
| 本地设计副本 | `/Users/gaozichao/Desktop/atticus-ticket-system-design.md` | 同一份设计的本地 Markdown |
| 前端设计原型 | [prototype.html](./prototype.html) | **已定稿**的高保真可运行原型,前端实现的像素级基准(整页列表 + 强化筛选 + 详情抽屉 + 进度条 + 常驻操作区 + 报告全屏) |
