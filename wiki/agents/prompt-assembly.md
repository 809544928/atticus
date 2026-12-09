---
type: tech-doc
summary: 提示词装配：统一 Jinja2 模板按 mode 分支、工具来源经 assemble_tools 同源投影到 ToolSpec、ToolSourceMeta 作 MCP 去重 SSOT、内置/外部 skill 渐进按需加载
sources:
- src/atticus/agents/prompt_template/renderer.py#build_system_prompt()
- src/atticus/agents/prompt_template/tool_assembly.py#assemble_tools()
- src/atticus/agents/prompt_template/tool_assembly.py#ToolSourceMeta
- src/atticus/agents/prompt_template/config.py#EndpointPromptConfig
- src/atticus/agents/prompt_template/skill_loader.py#make_get_skill_procedure_tool()
- src/atticus/agents/external_skills/tool.py#make_get_external_skill_procedure_tool()
- src/atticus/agents/external_skills/loader.py#get_external_skill_specs_for_agent()
- src/atticus/agents/prompt_template/templates/template.jinja2
links:
- agents/harness-graphs.md
- infra/mcp-verification-state.md
- services/external-skill/lifecycle.md
hash: a39ba596211dc9f00aeeb9c2726290dcbd1d221fa1cbdbc61274f90d3737bb6a
---
所有 coordinator 与 specialist 的 system prompt 由一套统一 Jinja2 模板 + 结构化 `EndpointPromptConfig` 渲染而成，工具、子 Agent、skill、数据源声明都从同一份配置投影进提示词，保证「提示词里宣告的能力」与「图里实际挂的工具」一致。本页说明这套装配链路与 skill 的渐进式按需加载机制。

## Scope

覆盖 `prompt_template/` 的提示词渲染、工具装配（`tool_assembly.py`）、内置/外部 skill 的渐进披露。不覆盖 harness 旁路图的内联 prompt（见 [[agents/harness-graphs.md]]）。

## 单一模板 + 模式分支

`build_system_prompt(config, extra_vars)`（`prompt_template/renderer.py`）渲染默认 `template.jinja2`，由 `EndpointPromptConfig.mode` 驱动分段：

- `coordinator`：渲染 `## Available Subagents`（指导用 `task` 委派）+ 协调器输出格式（结构化报告，配置了 `investigation_context` 时强约束调 `write_report`）。
- `specialist`：要求把分析写到 `/results/{agent}_analysis.md`，最终只回协调器一段简要总结。
- `single`：直接输出结论。

`patrol_template.jinja2`（巡检源）、`langfuse_analyst.jinja2`、`chat_agent.jinja2` 是按 endpoint 切换的专用模板（`config.template_name`）。巡检场景在 `_get_graph` 里检测 `investigation_context.source == "inspection"` 时把 `template_name` 切成 patrol 模板。

模板的 `EnvironmentSection` 由 `get_prompt_env()` 注入（version/region/infra_stack 等）。`token_truncate` 自定义过滤器对 `domain_knowledge` 做保头保尾截断（默认 20000 字符），不依赖 tokenizer。

## 工具来源 → 工具实例 → ToolSpec 的同源装配

`EndpointPromptConfig.tools`（提示词用的 `ToolSpec` 列表）与 `create_deep_agent(tools=...)`（实际可调工具）来自同一次 `assemble_tools` 调用，避免「宣告了却没挂」或反之。

`assemble_tools(tool_sources, agent_name, session_dir)`（`tool_assembly.py`）按 `ToolSourceMeta` 常量逐项装配。`BIZ_BASED_TOOL_SOURCES` 是 coordinator 的标准来源元组：feishu、time、log、apm、biz_metrics、biz_mcp、gitlab、phabricator、grafana、report、code_exec、topology、profiling、batch_tool。其中：

- `biz_metrics` / `biz_mcp` 是**业务动态来源**：仅当 `biz_config.metrics_sources` / `mcp_servers` 非空时才生成工具。
- `biz_mcp` 装配前经 `_filter_builtin_mcp_servers` 把 URL 命中内置 MCP 的配置剔除（运行期安全网，与保存期去重同源）。
- `batch_tool` 只在有 `session_dir` 且已加载 MCP/profiling 工具时挂载。
- `code_exec` 在有 `session_dir` 时按 `code_exec_timeout` 配置注入。

装配末尾按 `tool.name` 去重。

### ToolSourceMeta 是 MCP 去重的事实源

每个内置能力由一条 frozen `ToolSourceMeta`（key/display_name/description/is_dynamic_per_biz）描述，其 `description` 是 MCP 去重两步 LLM 判定的 Step 1 分类提示词的唯一事实源（SSOT，对应 `infra.builtin_capability`）。新增 source 必须填全 `description`；业务动态 source 须设 `is_dynamic_per_biz=True` 以从去重清单中排除。

## Skill 的渐进披露：name 在提示词，正文按需加载

System prompt 的 `## Available Skills` 段只放 skill 的 name + description；LLM 决定使用某 skill 时调 `get_skill_procedure(skill_name)`（`skill_loader.py`）才读 `SKILL.md` 全文，并把 `{{key}}` 运行时参数（如 SOP 根链接）替换后返回。模板还设了一道「Skill Loading Gate」：调 apm_*/log_*/gitlab_* 等工具组前**必须先**加载对应 skill，每会话只需加载一次。

### 外部 skill：用户授权的第三方 MCP 手册

外部 skill 走独立通道（`external_skills/`）：`ExternalSkillSpec` 携带 `(item_id, commit_sha)` 而非本地路径，`get_external_skill_procedure(skill_name)`（`external_skills/tool.py`）按 OSS key `atticus/external-skills/<item_id>/<sha>.md` 读取，**不做模板渲染**。

装配前 `get_external_skill_specs_for_agent`（`external_skills/loader.py`）从 `agent_config.external_skills` 反查版本表，并**过滤掉 `verification_status != "verified"` 的条目**（缺省视为 verified，兼容 LLM 校验上线前的历史数据）。OSS miss 时 tool 层不兜底，返回明确错误并 `logger.error` 触发报警，引导 LLM 绕开该 skill。内置与外部 skill 用不同工具加载，模板明确提示不要混用。

## 业务个性化字段的注入

`load_agent_prompt_config(agent_name, context)` 从 `agent_config` 反查并解析 `feishu_root_node` / `analysis_guidelines` / `domain_knowledge`（domain_knowledge 若是飞书 wiki URL 会被 `resolve_domain_knowledge_content` 拉取正文）。`chat-agent` / `custom-debug-agent` 在 `_build_prompt_variables` 里把 feishu 根目录写入 `investigation_context.sop_link` 与 `additional_context`，让模板渲染出「调 skill 在该目录下定位具体 SOP」的提示。`datasource_declarations` 经 `_build_datasource_declarations` 注入，使主 agent 一开始就按正确方言写查询；空列表时模板跳过整段（零 token 开销）。
