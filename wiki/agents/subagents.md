---
type: tech-doc
summary: 子 Agent 名册与触发边界：explore/general-purpose/apm/code/custom/execution 的职责与 use_cases；当前 coordinator endpoint 实际只挂 explore，专用能力多由协调器自身工具完成
sources:
- src/atticus/agents/core/base.py#SubagentDef
- src/atticus/agents/subagents/__init__.py
- src/atticus/agents/subagents/explore_agent.py
- src/atticus/agents/subagents/apm_analysis_agent.py
- src/atticus/agents/subagents/custom_analysis_agent.py#build_custom_analysis_system_prompt()
- src/atticus/agents/endpoints/custom_debug.py#CustomDebugAgent
links:
- agents/orchestration.md
- agents/prompt-assembly.md
hash: 7828be67be2eaa43c46cfa3c2707adb21cb93138f0584575ca971ff68253afaa
---
子 Agent（subagent）是协调器通过 DeepAgents `task` 工具委派的专用工人。每个由 `SubagentDef` 描述，区别在于角色提示词、工具子集、模型和「何时被委派」的 use_cases。本页梳理子 Agent 名册、各自的触发边界，以及当前 coordinator endpoint 实际只挂载哪一个。

## Scope

覆盖 `subagents/` 下各子 Agent 的职责边界与触发条件、`SubagentDef` 契约。不覆盖派发的运行时机制（`task` 工具、单向上下文回传，见 [[agents/orchestration.md]]）。

## SubagentDef：框架无关的子 Agent 定义

`SubagentDef`（`core/base.py`）是与具体编排框架解耦的 dataclass，关键字段：`name`（协调器委派时的标识）、`description` + `tool_summary` + `use_cases`（注入协调器提示词，供其做委派决策）、`system_prompt`、`tools`、可选 `model`。`to_deepagents_dict()` 把它转成 DeepAgents 期望的 dict（工具经 `to_langchain_list` 转 LangChain）。`with_tools/with_model/with_metadata` 返回不可变副本，用于按请求注入工具或切模型。构造期强校验 name/description/system_prompt 非空。

## 子 Agent 名册与触发边界

| 子 Agent | 角色 | 工具 | 何时被委派（use_cases） |
| --- | --- | --- | --- |
| `explore-subagent` | 快速只读取数工人，不做分析/推理，只结构化返回 | 由协调器按请求注入（飞书 Wiki、网页搜索、时间解析等） | 需从飞书/外网检索文档、解析时间范围并取数时 |
| `general-purpose` | 综合推理与给建议 | 与协调器共享工具 | 需跨多源信息推理、写结论或给可执行建议时 |
| `apm_analysis` | 性能/SLA/流量/日志根因分析 | APM + 日志 + `resolve_time_range` | 性能或 SLA 异常、流量突增/骤降、需查延迟/错误率/日志根因 |
| `code_analysis` | GitLab 仓库内查文件/列目录/搜代码/查 MR/commit | GitLab 工具（`gitlab_instances` 未配置时为空） | 用户给 GitLab 项目链接并询问仓库功能/文件/MR 时 |
| `custom_analysis` | 业务自定义指标/数据源查询分析 | 按 `tool_defs` 注入（metrics_sources / MCP） | 业务侧需查自定义指标或数据源 |
| `execution` | 报告查询、运维操作执行 | 当前为空（报告生成由协调器直接做） | 查历史报告或被指示执行操作时 |

`explore_agent` / `general_purpose_agent` / `code_analysis_agent` / `apm_analysis_agent` 的 prompt 经统一模板渲染（前两者用专用 `*_subagent.jinja2`，`apm_analysis` 走 `template.jinja2` 的 `mode="specialist"`）；`apm_agent` / `custom_analysis_agent` / `execution_agent` 用内联字符串 prompt。

## 当前装配现状：coordinator 只挂 explore

尽管名册有 6 个子 Agent，当前三个 coordinator endpoint（`coordinator-agent` / `custom-debug-agent` / `chat-agent`）在 `_build_subagents` 里**只挂载 `explore-subagent`** 一个；`general-purpose` 在 `custom_debug.py` 里被注释掉。其余子 Agent（apm/code/custom/execution）定义存在并可被装配，但当前 endpoint 未挂载。`langfuse-analyst-agent` 显式返回**空子 Agent 列表**，自己在单图内串三阶段（见 [[agents/prompt-assembly.md]]）。

这意味着实际运行时，专用排查能力（APM、代码、自定义指标）主要由**协调器自身直接持有的工具**完成，而非委派给同名子 Agent —— 协调器与子 Agent 共享同一组 `BIZ_BASED_TOOL_SOURCES` 工具实例。修改 endpoint 时若新增子 Agent，需注意它与协调器工具集的重叠会导致同一能力两条调用路径。

## 子 Agent 的快速收敛约定

多数子 Agent prompt 内嵌「1-2 轮内完成」的硬约束（`apm_agent` / `custom_analysis_agent`）：Round 1 一条消息内并行调用所有需要的工具，Round 2 输出结论，避免 3+ 轮往返。`apm_analysis` / `custom_analysis` 还强约束「时间戳必须经 `resolve_time_range` 工具换算，不得自行计算 epoch_ms」以及「按数据源 `type` 匹配正确查询方言（ClickHouse/Hive/InfluxDB/Lindorm/PromQL）」。这些是子 Agent 输出质量的可验证边界。
