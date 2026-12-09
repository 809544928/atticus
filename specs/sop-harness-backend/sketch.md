**Workspace**: `sop-harness-backend`
**Created**: 2026-07-09
**Input**: 用户描述: "sop-harness 两个 skill（alert-harness / inspection-harness）在本地编排、真实能力全走 atticus prod HTTP 接口。需要 atticus 后端提供：真实场景 dry-run 试跑（零业务落库）、agent 真实工具清单、告警原始规则、数据源查询校验、读原 SOP。用户只拿 skill+脚本，拿不到 atticus 源码。"

---

## 目标

为 `sop-harness` 的两个 skill 提供后端真实能力接口，让 skill 只做「本地编排 + 调 HTTP + 本地文本处理」，所有需要内网资源/服务端能力的都落在 atticus。核心能力：

- **dry-run 试跑**：把待验证的新 SOP / 巡检指令注入真实场景真跑一次，同步返回完整结果 + 工具调用序列，**零业务落库**（不写 reports / request_logs / lifecycle）——验证 skill 产物能不能跑通、且不污染真实分析数据。
- **agent 工具清单**：返回目标 agent 真实可调用的工具（含内置工具 + MCP）及参数 schema，约束 SOP/指令只引用真实存在的工具。
- **告警原始规则**：返回告警配置的原始查询/阈值/cron/数据源，供 SOP 第一步「复现告警口径」。
- **数据源查询校验**：对 SOP/指令里的 SQL/PromQL 做分层校验（安全/结构/EXPLAIN），试跑前静态挡错。
- **读原 SOP**：读飞书原 SOP 全文，供优化模式解析。
- **飞书链接修正**：租户域名 + 异步 move 轮询，修既有 wiki 链接丢失/域名错问题。

**不做**：skill 本体（脚本/SKILL.md 在独立仓库，不进 atticus）；rhino 侧回填接口（在 yqg_alert 侧实现，skill 直连 rhino、不经 atticus）；dry-run 跳过 Langfuse trace（保留 trace 作调试记录，见「关键探索发现」）；给 MCP 工具补 parameters（上游未返回，selfcheck 仅校验 builtin，已知局限）。

---

## 推荐实现方案

新增以纯增量为主（8 个纯新增端点/schema），仅 2 处触碰既有共享代码且向后兼容。

**dry-run 双端点，共享 `dry_run` 短路**：

- `POST /atticus/agent/{name}/dry-run`（告警）、`POST /atticus/inspection/tasks/{id}/dry-run`（巡检）各自同步调 `agent.run(context={"dry_run": True, ...})`，不走 `_run_in_background`（故不写 request_logs）、不 register lifecycle。
- `write_report` 工具检测 `atticus_ctx.get("dry_run")` 前置短路 → 不写 reports 集合，只回提示串（报告正文仍在 tool_call args 里，供 skill 提取）。
- 提取 answer/toolCalls 的两个 helper 抽到 `api/agent/_dry_run.py`，避免 inspection 路由横向 import run_routes 私有函数。

**agent 工具清单**：`get_agent_tools` 在既有 MCP 段落前**追加** builtin 工具（`assemble_tools(BIZ_BASED_TOOL_SOURCES)`，与执行同源），每个 `AgentToolInfo` 带 `parameters`（LangChain `StructuredTool.args`）；MCP 工具仍只列声明、无 parameters。

**告警规则**：`GET /alert-analysis/config?configId=` 裁剪返回 `AlertRuleBody`（queries/thresholds/cron/dataSource）。

**查询校验**：`POST /biz/datasource/validate-query` 复用既有 `validate_query` 分层校验，错误码用 `BizCode`。

**飞书**：`create_document`/`create_wiki_document` 的 URL 从硬编码 `feishu.cn` 改用配置 `feishu_tenant_domain`（默认 `fintopia.feishu.cn`）；`move_doc_to_wiki` 异步分支新增 `_poll_move_task` 轮询拿 `wiki_token`（最多 6×1s），拿不到才回退 docx URL。

---

## 关键探索发现

- **dry-run 完整报告的位置**：agent 按模板强制调 `write_report(content=完整报告)`，完整报告在 `toolCalls` 里 `write_report` 的 `args.content`；返回的 `answer`（= `messages[-1].content`）只是 write_report 之后的对话式收尾，**不是报告本身**。skill 侧提取报告须取前者。
- **Langfuse trace 保留**：dry-run 的 `context["dry_run"]` 不传导到 `base_agent._build_config`（`observability` 只看全局 `is_langfuse_enabled()`），dry-run 会记 Langfuse trace。这属**观测数据**而非业务落库，**有意保留**作调试记录，不做跳过。
- **飞书方法既有调用方**：`create_wiki_document` 有 4 个既有调用方（feishu tools / sop routes / inspection_handler / trace_recovery_handler），均只消费返回 `url`/`wiki_token`、不解析域名，故域名变更与轮询增强对它们向后兼容（代价：异步 move 场景多等 ≤6s）。
- **get_agent_tools 消费方**：前端仅 `sop-harness/index.tsx` 调用且**不消费返回值**，故"返回列表多出 builtin 工具 + parameters 字段"对既有前端零感知。

---

## 测试 TC 表

| TC ID | Given/When/Then | 预期结果 |
|-------|----------------|----------|
| TC-001 | 给定一份新 SOP + 真实告警 payload，当 POST /agent/{name}/dry-run | 则同步返回 answer + toolCalls，且 reports/request_logs 无新增记录（零业务落库） |
| TC-002 | 给定一个 enabled=false 的巡检任务 + 待验证 instruction，当 POST /inspection/tasks/{id}/dry-run | 则用该任务的 agent/model 真跑并返回结果，enabled 状态不阻断 |
| TC-003 | 给定 dry-run 执行完成，当 write_report 被调用 | 则 reports 集合不写入，工具回提示串，报告正文保留在 tool_call args.content |
| TC-004 | 给定某 agentName，当 GET /sop/agent-tools | 则返回列表含 builtin 工具（source=builtin，带 parameters）+ MCP 工具（无 parameters） |
| TC-005 | 给定某 configId，当 GET /alert-analysis/config | 则返回该告警的 queries/thresholds/cron/dataSource |
| TC-006 | 给定一条含写操作/语法错的查询，当 POST /biz/datasource/validate-query | 则返回 valid=false + layer + errors；合法查询返回 valid=true |
| TC-007 | 给定一个飞书文档创建（同步 move 成功），当 create_wiki_document | 则返回 wiki_url 域名为 fintopia.feishu.cn |
| TC-008 | 给定飞书 move 走异步分支（响应仅 task_id），当 create_wiki_document | 则轮询 task 拿到 wiki_token 并返回 wiki 链接；轮询超时才回退 docx URL |

- TC-001~008 测试层: API（dry-run/校验/工具清单端点）+ UT（飞书 client move 轮询）
- 来源: A线（TC-001~007 直接对应目标能力）；TC-008 来源: B线（feishu_mcp/client.py move_doc_to_wiki 异步兜底路径）

### B 线补充

| TC ID | Given/When/Then | 预期结果 |
|-------|----------------|----------|
| TC-009 | 给定 dry-run 的 finally 清理临时文件时抛错，当接口返回 | 则清理异常被吞掉+留日志，不覆盖已构造的响应（不误报 500） |
| TC-010 | 给定某 builtin 工具读 .args 抛错，当 get_agent_tools 装配 | 则该工具 parameters 降级为空 + warning 日志（含工具名），不影响其余工具与接口返回 |

- 来源: B线（run_routes/inspection routes 的 finally 保护；sop/routes 的单工具取参降级）
- 测试层: API

---

## 改动点

- [ ] `src/atticus/api/agent/_dry_run.py`（**新建**）— `answer_from_run_result` / `extract_tool_calls`，dry-run 结果提取共享 helper
- [ ] `src/atticus/api/agent/run_routes.py` — 新增 `agent_dry_run` 端点；两个私有 helper 委托 `_dry_run`；finally cleanup 加异常保护
- [ ] `src/atticus/api/inspection/routes.py` — 新增 `dry_run_task` 端点（用 `_dry_run` helper，不 import run_routes 私有函数）；finally cleanup 加异常保护
- [ ] `src/atticus/api/sop/routes.py::get_agent_tools` — 追加 builtin 工具 + parameters；单工具取参失败降级为空 + warning；新增 `GET /read-feishu`
- [ ] `src/atticus/api/alert_analysis/routes.py` — 新增 `GET /config`（`get_alert_rule`）
- [ ] `src/atticus/api/biz/datasource_routes.py` — 新增 `POST /validate-query`；错误码用 `BizCode.PARAM_ERROR/INTERNAL_ERROR`
- [ ] `src/atticus/tools/report/tools.py::write_report` — 顶部 `dry_run` 短路，跳过 reports 落库
- [ ] `src/atticus/tools/feishu_mcp/client.py` — URL 用 `feishu_tenant_domain`；`move_doc_to_wiki` 异步分支 + 新增 `_poll_move_task`
- [ ] `src/atticus/infra/config_definitions.py` — 新增 `feishu_tenant_domain`（默认 `https://fintopia.feishu.cn`，required=False）
- [ ] `src/atticus/models/chat_schemas.py` — `AgentDryRun*` schema
- [ ] `src/atticus/models/inspection_schemas.py` — `InspectionDryRun*` schema
- [ ] `src/atticus/models/alert_analysis_schemas.py` — `AlertRuleBody` / `AlertRuleResponse`
- [ ] `src/atticus/models/response_schemas.py` — `ValidateQuery*` schema
- [ ] `src/atticus/models/sop_schemas.py` — `AgentToolInfo.parameters` 字段 + `ReadFeishu*` schema

---

## 门禁

- [ ] [Gate] API 集成测：agent/inspection dry-run 各跑一次 → 验证 TC-001~003（返回结构 + reports/request_logs 零新增）
- [ ] [Gate] API 测：GET /sop/agent-tools、GET /alert-analysis/config、POST /biz/datasource/validate-query → 验证 TC-004~006
- [ ] [Gate] UT：feishu_mcp/client move 同步/异步两路径 → 验证 TC-007~008
- [ ] [Gate] API 测：dry-run finally 清理抛错、get_agent_tools 单工具取参抛错 → 验证 TC-009~010（降级 + 不 500 + 有日志）
- [ ] [Gate] 飞书建文档链路人工冒烟：真实链接确认 fintopia.feishu.cn 可打开；覆盖 4 个既有调用方（SOP 写飞书 / 巡检报告归档 / trace 恢复归档 / feishu tool），异步 move ≤6s 可接受
- [ ] [Gate] 静态代码扫描 → Blocker/High = 0（仅新引入 issue）

---

## External References

| 类型 | 链接/引用 | 说明 |
|------|-----------|------|
| 关联 skill | `~/PromptProjects/sop-harness/.cursor/skills/{alert,inspection}-harness/` | 消费这些接口的两个 skill（独立仓库，不进 atticus specs） |
| rhino 回填接口 | `POST /alert-admin/v2/alertConfig/updateSopLink`（yqg_alert） | 告警 SOP 回填 sopLink，skill 直连 rhino、不经 atticus |
| 边界设计 | `~/Desktop/atticus-skill/three-skills-边界设计.md` | 三 skill 拆分与代码划分标准 |
