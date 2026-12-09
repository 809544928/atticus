---
type: tech-doc
summary: Harness 旁路图：按 context.source 分流到 SOP/巡检/Agent 助填三种无子 Agent 图，各自内联 skill prompt 与禁止猜测/生成后验证约束；harness 只读探查工具与 AGENT_PATCH 协议、MCP 两层去重
sources:
- src/atticus/agents/core/coordinator_base.py#_build_sop_harness_graph()
- src/atticus/agents/core/coordinator_base.py#_build_inspection_harness_graph()
- src/atticus/agents/core/coordinator_base.py#_build_agent_harness_graph()
- src/atticus/agents/core/harness_tools.py#build_agent_harness_tools()
- src/atticus/agents/core/harness_tools.py#_list_authorized_remote_mcps()
links:
- agents/orchestration.md
hash: 97259124abc46542b39ebc3b0b55c699fb8043c5622322430f0eb3467a58163f
---
除了排查类协调图，`CoordinatorBaseAgent._get_graph` 还会按 `context["source"]` 旁路到三种「harness」图：SOP 优化、巡检指令编写、Agent 配置助填。它们复用同一个 endpoint 实例与 LLM 装配通道，但用完全不同的内联 system prompt、专用工具集、且**不挂任何子 Agent**。本页说明分流逻辑与各 harness 的契约边界。

## Scope

覆盖 `core/coordinator_base.py` 里 `_build_sop_harness_graph` / `_build_inspection_harness_graph` / `_build_agent_harness_graph` 三条旁路，以及它们专用的 harness 工具（`core/harness_tools.py`）。不覆盖正常排查图（见 [[agents/orchestration.md]]）。

## source 分流：三个旁路 vs 默认协调图

`_get_graph` 在装配子 Agent/工具**之前**先检查 `ctx["source"]`：

| `source` 值 | 旁路图 | 用途 |
| --- | --- | --- |
| `inspection_harness` | `_build_inspection_harness_graph` | 编写/优化巡检任务指令 |
| `sop_harness` | `_build_sop_harness_graph` | 把 SOP 优化为 LLM 可执行格式 |
| `agent_harness` | `_build_agent_harness_graph` | 引导用户产出完整 AgentConfig |
| 其他 | 默认协调图 | 正常排查（subagents + 工具 + 模板） |

三个旁路图都 `subagents=[]`，prompt 是 endpoint 在 Python 里拼的长字符串（注入对应 skill markdown），而非走 `template.jinja2`。它们仍用 `get_checkpointer()` 持久化、用 `create_llm_for_agent` / `create_llm_with_model` 选模型。

## SOP / 巡检 harness：复用业务工具，剥离 skill 工具

SOP 与巡检 harness 行为相似：复用协调器的 `_build_coordinator_tools` 工具集，但**剔除 `get_skill_procedure` 工具**（harness 自己已把对应 skill 全文内联进 prompt，无需再按需加载）。两者都把 `_build_datasource_summary` 生成的可用数据源清单注入 prompt，并强约束相同的几条规则：

- 禁止猜测：缺关键信息（app_name、面板 ID、字段名、阈值、表名）时必须提问或用 `⚠️ [待确认: xxx]` 占位符标记，不得编造。
- 生成后验证：自行补充的 app_name 须调 `apm_overview` 验证、Grafana 面板引用须调 `grafana_list_panels` 验证。
- 数据源/工具引用必须来自注入的清单，不得采纳清单外的数据源或编造工具名。
- 飞书写入工具仅在用户明确要求时才调；只读飞书工具可用于读取已有文档做校验。
- 正文用 HTML 注释标记包裹：SOP 用 `<!-- SOP_BEGIN/END -->`、巡检用 `<!-- INSPECTION_INSTRUCTION_BEGIN/END -->`，对话性文字放标记外；可执行性检查结果用 `<!-- CHECK_PASS -->` / `<!-- CHECK_ISSUES:N -->` 标记且不被正文标记包裹。

两者区别在角色定位：SOP 侧重故障排查步骤与工具匹配；巡检指令侧重范围、检查项、判定标准与报告输出。

## Agent harness：独立工具集 + AGENT_PATCH 协议

`_build_agent_harness_graph` 与前两者不同 —— 它不优化某个文档，而是引导用户产出完整 `AgentConfig`（description / analysis_guidelines / domain_knowledge / feishu_root_link / metrics_sources / mcp_servers），并通过 **AGENT_PATCH** 协议把增量字段实时推回前端表单。

关键边界：

- **工具集隔离**：用 `build_agent_harness_tools()` 而非业务工具，避免 AI 调用排查类工具偏题。
- **模型独立**：默认走 `agent_llm_config['agent_harness']`（可单独调优降本），仅显式传 `model_name` 时覆盖。
- **三种 mode**（`ctx['agent_harness_mode']`）：`generate`（从零）/ `regenerate`（基于现有 cfg 完整覆盖式重写）/ `field_refine`（仅微调指定 `target_field`，禁止对其他字段产 patch）。
- **patch 约束**：AGENT_PATCH 必须是合法 JSON（无注释、无尾随逗号、无 markdown 围栏）；数组字段（metrics_sources / mcp_servers）须给完整数组覆盖式合并，不发增量项；解释/提问走普通对话不写进 patch。

## harness 工具：让助填引用真实资源

`core/harness_tools.py` 提供一组只读、快速、无副作用的探查工具，让 harness LLM 在对话中实时验证它写进 AGENT_PATCH 的 datasource/表/列/MCP 是真实存在的：

| 工具 | 作用 | 关键约束 |
| --- | --- | --- |
| `list_available_datasources` | 枚举平台数据源（可按 type 过滤） | 写 metrics_sources 前必调，确保 name 真实 |
| `discover_datasource_tables` | 列数据源内表/measurement | 写 `tables[].name` 前必调 |
| `discover_table_columns` | 列表的列/字段 | 写 `columns[]` 前必调 |
| `list_available_mcps` | 列平台内置 MCP | 内置 MCP 自动注入，**禁止**写进 `mcp_servers`（写了被运行期 filter 静默移除） |
| `list_authorized_remote_mcps` | 列用户在 ai-hub 已授权（APPROVED）的远端 MCP | 见下「两层去重」 |
| `validate_feishu_link` | 验证飞书 wiki 链接可达性、是否 wiki 节点、子节点数 | 写 feishu_root_link 前必调 |

`build_agent_harness_tools` 还挂了 GitLab 的「读代码」子集（`gitlab_get_file/list_dir/search_code/clone_and_grep`，`gitlab_instances` 未配置时为空）和飞书只读子集（`feishu_list_tree/head/read_content`，绝不暴露 `feishu_create_doc`）。所有工具失败时返回 `status: error` 而非抛异常，让 LLM 优雅恢复。

### list_authorized_remote_mcps 的两层去重

推荐远端 MCP 给用户前做两层判重：(1) **URL 精确去重** —— 远端项 URL host+path 命中内置 MCP 注册表的直接剔除（这类即便配进 `mcp_servers` 也会被运行期静默 filter）；(2) **能力级判重** —— 把 `BUILTIN_CAPABILITIES` 清单下发给 LLM，由 LLM 在挑选时主动判断候选 MCP 能力是否与某条内置能力实质重合，重合则不推荐（平台保存后会用同一份清单跑 LLM 判定并禁用，提前推荐无意义）。无 cookie / 空列表时回落到让用户手填 name+URL。
