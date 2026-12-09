"""Assemble runtime tools and ToolSpec list from tool_sources + biz_name.

Used by endpoints (e.g. sop-executor) so prompt Section 3 and create_deep_agent(tools=...)
come from the same config.

Tool source 元数据（:class:`ToolSourceMeta`）：每个内置能力由一条不可变常量描述，
包含 key / display_name / description / is_dynamic_per_biz，是 MCP 去重判定
（``atticus.infra.builtin_capability``）唯一的事实源（SSOT）。新增 source 时必须
在此处填全 ``description``，否则 dataclass 构造期就会失败；业务动态 source
（``BIZ_METRICS`` / ``BIZ_MCP``）需显式设置 ``is_dynamic_per_biz=True``，以从去重
能力清单中自动排除。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Tuple

from atticus.agents.prompt_template.config import ToolSpec

logger = logging.getLogger(__name__)


@dataclass(frozen=True, eq=False)
class ToolSourceMeta:
    """内置 tool source 的不可变元数据。

    - ``key``：唯一标识，同时作为 ``assemble_tools(tool_sources=...)`` 的元素语义。
    - ``display_name``：面向用户（去重红标提示、审计日志）的能力名。
    - ``description``：面向 LLM 的能力描述，用于 MCP 去重两步判定的 Step 1 分类提示词。
      新增常量时**必须**提供，禁止留空或占位（测试有 ≥ 50 字兜底）。
    - ``is_dynamic_per_biz``：该 source 是否按业务配置动态生成 tool（``biz_metrics`` /
      ``biz_mcp``）。设为 ``True`` 的 source 会从 ``BUILTIN_CAPABILITIES`` 中自动排除，
      不参与 MCP 去重判定。

    自定义 ``__eq__`` / ``__hash__`` 以保持向后兼容：旧代码 ``if src == "feishu"``
    与 ``if src == FEISHU`` 两种写法都能继续工作。
    """

    key: str
    display_name: str
    description: str
    is_dynamic_per_biz: bool = False

    def __str__(self) -> str:
        return self.key

    def __eq__(self, other: object) -> bool:
        if isinstance(other, ToolSourceMeta):
            return self.key == other.key
        if isinstance(other, str):
            return self.key == other
        return NotImplemented

    def __hash__(self) -> int:
        return hash(self.key)


# Source keys for assemble_tools(tool_sources, ...).
# 注意：description 字段是 MCP 去重判定的事实源，新增/修改 tool 能力时必须同步。
FEISHU = ToolSourceMeta(
    key="feishu",
    display_name="飞书 Wiki 文档",
    description=(
        "飞书（Lark）知识库 / Wiki 文档能力："
        "目录树遍历、单文档 head 预览、多文档并行 head 批量预览、"
        "读取含图片/表格的完整富文本内容、按 Markdown 创建新文档并挂载到指定目录。"
    ),
)
TIME = ToolSourceMeta(
    key="time",
    display_name="时间解析",
    description=(
        "获取当前时间（epoch ms + ISO 格式）；"
        "把自然语言或相对时间表达式（如 '昨天下午'、'最近 1 小时'）解析为具体的起止时间戳，"
        "并同时返回 epoch ms / ISO / 日期串等多种格式以适配不同数据源。"
    ),
)
LOG = ToolSourceMeta(
    key="log",
    display_name="业务应用日志",
    description=(
        "业务应用日志的查询与分析（内部 SLS 日志平台 + Istio sidecar 访问日志 + K8s 集群事件）："
        "按 pattern 聚类查看 top 错误形态（cluster 模式）、按关键字/字段过滤抽样（sample 模式）、"
        "按 trace_id / request_id 关联全链路日志、"
        "按时间桶聚合的 ERROR 日志趋势与突刺检测、"
        "Istio Envoy 访问日志（含 5xx 网关错误、上游连接问题的分析）、"
        "K8s 事件查询（OOMKilled、探针失败、调度失败、镜像拉取异常等 Pod 级别事件）。"
    ),
)
APM = ToolSourceMeta(
    key="apm",
    display_name="应用性能监控（APM）",
    description=(
        "基于 Rhino APM 的应用性能监控能力："
        "金指标查询（QPS / RT / 错误率，含 overview + timeseries + errors）、"
        "应用运行时指标（CPU / 内存 / GC / 线程数，支持 service 或 pod 粒度）、"
        "JVM 指标（堆/非堆/GC 次数与耗时，Java 应用）、"
        "pod 排序（按 runtime 或 jvm 指标排 top N）、"
        "变更事件查询（部署 / 配置变更时间线）、"
        "一站式 APM overview（金指标 + 变更 + 异常检测）。"
    ),
)
GITLAB = ToolSourceMeta(
    key="gitlab",
    display_name="GitLab 代码与 MR",
    description=(
        "GitLab 只读查询能力："
        "仓库文件与目录浏览（单文件 raw 内容、目录列表）、代码关键字搜索（含本地 clone + grep/ripgrep 兜底）、"
        "分支 / tag / commit 之间的 compare（变更 commit 列表与改动文件）、"
        "commit 列表与详情查询、MR 列表与详情、MR 所含 commits 列表。"
    ),
)
PHABRICATOR = ToolSourceMeta(
    key="phabricator",
    display_name="Phabricator 代码审查",
    description=(
        "Phabricator Differential（D 系列）代码审查的只读查询能力："
        "Revision 元信息（标题、作者、状态、描述）、"
        "Revision 的 Diff 详情（diffID / 修改的文件列表 / 关联 commits）、"
        "原始 unified diff 内容、Revision 评论（含带文件路径与行号的 inline 行内评论）。"
    ),
)
GRAFANA = ToolSourceMeta(
    key="grafana",
    display_name="Grafana 仪表板",
    description=(
        "Grafana 仪表板只读查询能力："
        "列出 dashboard 下所有可查询 panel、"
        "查询单个 panel 的时序数据（含 min / max / avg / p50 / p99 汇总）、"
        "一次性拉取 dashboard 全部 panel 的统计摘要。"
    ),
)
REPORT = ToolSourceMeta(
    key="report",
    display_name="内置报告写入",
    description=(
        "把分析报告（告警分析 / 故障分析 / 巡检 / runbook 等）以 Markdown 形式写入平台报告库，"
        "供后续查阅与追溯；单一能力为「写入」。"
    ),
)
CODE_EXEC = ToolSourceMeta(
    key="code_exec",
    display_name="Python 代码沙箱",
    description=(
        "平台托管的 Python 代码执行沙箱，用于数据处理、计算、格式转换："
        "允许使用的标准库限定白名单（json、datetime、statistics、collections、math、re、"
        "itertools、functools、decimal、fractions 等），执行结果以 stdout 文本返回。"
    ),
)
TOPOLOGY = ToolSourceMeta(
    key="topology",
    display_name="服务拓扑与调用关系",
    description=(
        "基于 Rhino 服务拓扑图谱的查询能力，覆盖服务 / 组件 / 域名多层面："
        "(1) 拓扑子图：围绕某 service 的 1-hop 邻接（Service / Component / Domain 节点与边、含协议标签）；"
        "(2) Trace 拓扑：按 traceId 重建单次请求的拓扑（含 region / env 过滤，可选返回原始 Jaeger spans / Istio 日志）；"
        "(3) 边下钻：服务的 upstream / downstream 对端（按 caller 或 callee 粒度）、"
        "每对端 QPS / 错误 / 延迟指标，以及 caller→callee 接口列表和接口级 QPS / 错误 / 延迟时序；"
        "(4) 组件下钻：服务对 MySQL / Redis / MongoDB / Kafka 组件集群的 QPS 聚合与时序、"
        "组件下的 entity 列表（MySQL 表、Redis key 前缀、Mongo collection、Kafka topic）；"
        "(5) 域名流量：域名级 WAF 与 DDoS 指标时序（按 host + path 粒度，支持 QPS / AVG / P50~P99 等统计量）；"
        "(6) 指标元数据：服务已扫描入库指标摘要（按 datasource / category 分组，用于后续指标查询前的发现）。"
    ),
)
PROFILING = ToolSourceMeta(
    key="profiling",
    display_name="CPU Profiling",
    description=(
        "基于 Pyroscope 的 CPU 火焰图分析能力："
        "指定应用的 CPU 火焰图摘要（Top N 热点函数及占比 + 时间序列）、"
        "完整 Pyroscope Flamebearer Profile（含所有调用栈层级，用于深入分析调用链）、"
        "两个时间段或两个 Pod 之间的 CPU 火焰图差异摘要（变化最大的 Top N 函数）。"
    ),
)

# 业务级动态 source：由 biz_config 决定具体 tool 组合，不参与内置去重判定。
BIZ_METRICS = ToolSourceMeta(
    key="biz_metrics",
    display_name="业务自定义指标",
    description=(
        "由业务方在 biz_config.metrics_sources 中动态声明的 Prometheus / 自定义指标查询工具组："
        "具体指标表和查询能力随业务配置变化，不纳入平台内置去重判定。"
    ),
    is_dynamic_per_biz=True,
)
BIZ_MCP = ToolSourceMeta(
    key="biz_mcp",
    display_name="业务配置的内置 MCP",
    description=(
        "业务方在 biz_config.mcp_servers 中显式声明、由平台加载的内置 MCP server 工具组："
        "与用户自配 MCP 的去重在 URL 维度另行处理，不纳入本文件的能力描述清单。"
    ),
    is_dynamic_per_biz=True,
)
BATCH_TOOL = ToolSourceMeta(
    key="batch_tool",
    display_name="批量工具调用",
    description=(
        "批量执行多个 MCP 工具调用并将结果写入 NDJSON 文件的能力："
        "适用于需要对同一 MCP 工具执行大量同质调用的场景（如批量校验 200+ 配置项），"
        "自动重试与逐个兜底保证高成功率，结果文件可通过 read_file / code_exec 后续分析。"
    ),
    is_dynamic_per_biz=True,
)

BIZ_BASED_TOOL_SOURCES: tuple[ToolSourceMeta, ...] = (
    FEISHU,
    TIME,
    LOG,
    APM,
    BIZ_METRICS,
    BIZ_MCP,
    GITLAB,
    PHABRICATOR,
    GRAFANA,
    REPORT,
    CODE_EXEC,
    TOPOLOGY,
    PROFILING,
    BATCH_TOOL,
)


def _filter_builtin_mcp_servers(mcp_configs: list[Any]) -> list[Any]:
    """Remove MCP server configs whose URL matches a built-in MCP (runtime safety-net)."""
    from atticus.infra.builtin_mcp import filter_builtin_mcp_configs

    return filter_builtin_mcp_configs(mcp_configs)


def tools_to_specs(tools: list[Any]) -> list[ToolSpec]:
    """Build ToolSpec list from LangChain tools (name + description)."""
    specs: list[ToolSpec] = []
    for t in tools:
        name = getattr(t, "name", "unknown")
        desc = getattr(t, "description", "") or ""
        specs.append(ToolSpec(name=str(name), description=str(desc)))
    return specs


async def assemble_tools(
    tool_sources: list[str | ToolSourceMeta],
    agent_name: str | None = None,
    session_dir: str | None = None,
) -> Tuple[list[Any], list[ToolSpec]]:
    """Assemble actual tools and ToolSpec list for prompt from tool_sources and biz_name.

    Returns:
        (actual_tools for create_deep_agent, tool_specs for EndpointPromptConfig.tools)
    """
    from atticus.business.config import get_business_config
    from atticus.business.custom_agent import (
        build_metrics_tools,
        load_mcp_tools_safe,
        normalize_business_mcp_servers,
    )
    from atticus.tools.apm import get_apm_tools
    from atticus.tools.feishu_mcp import feishu_tools
    from atticus.tools.gitlab.tools import get_gitlab_tools
    from atticus.tools.grafana import grafana_tools
    from atticus.tools.logs import get_log_tools
    from atticus.tools.phabricator.tools import get_phabricator_tools
    from atticus.tools.report import get_report_tools
    from atticus.tools.time_range import get_time_tools

    actual: list[Any] = []
    mcp_tools_loaded: list[Any] = []
    biz_config = await get_business_config(agent_name)

    for src in tool_sources:
        logger.debug("Assembling tools from source: %s", src)
        if src == FEISHU:
            actual.extend(feishu_tools)
        elif src == GITLAB:
            actual.extend(get_gitlab_tools())
        elif src == PHABRICATOR:
            actual.extend(get_phabricator_tools())
        elif src == TIME:
            actual.extend(get_time_tools())
        elif src == LOG:
            actual.extend(get_log_tools())
        elif src == APM:
            actual.extend(get_apm_tools())
        elif src == BIZ_METRICS and biz_config and biz_config.metrics_sources:
            actual.extend(build_metrics_tools(biz_config.metrics_sources))
        elif src == GRAFANA:
            actual.extend(grafana_tools)
        elif src == REPORT:
            actual.extend(get_report_tools())
        elif src == CODE_EXEC:
            from atticus.tools.code_exec import get_code_exec_tools

            code_exec_kwargs: dict = {}
            if session_dir:
                from atticus.infra.config import dynamic_settings

                code_exec_timeout = dynamic_settings.get("code_exec_timeout", 120)
                code_exec_kwargs["session_dir"] = session_dir
                code_exec_kwargs["timeout"] = code_exec_timeout
            actual.extend(get_code_exec_tools(**code_exec_kwargs))
        elif src == BIZ_MCP and biz_config and biz_config.mcp_servers:
            mcp_configs = normalize_business_mcp_servers(biz_config.mcp_servers)
            mcp_configs = _filter_builtin_mcp_servers(mcp_configs)
            if mcp_configs:
                loaded = load_mcp_tools_safe(mcp_configs, "custom_debug mcp")
                actual.extend(loaded)
                mcp_tools_loaded.extend(loaded)
        elif src == TOPOLOGY:
            from atticus.tools.topology import get_topology_tools

            actual.extend(get_topology_tools())
        elif src == PROFILING:
            from atticus.tools.profiling import get_profiling_tools

            profiling = get_profiling_tools()
            actual.extend(profiling)
            mcp_tools_loaded.extend(profiling)
        elif src == BATCH_TOOL and session_dir and mcp_tools_loaded:
            from atticus.tools.batch_tool import get_batch_tools

            actual.extend(get_batch_tools(
                session_dir=session_dir,
                available_tools=mcp_tools_loaded,
            ))
        else:
            if src in (BIZ_METRICS, BIZ_MCP) and not biz_config:
                logger.debug("skip %s: no biz_config", src)
            elif src in (BIZ_METRICS, BIZ_MCP):
                logger.debug("skip %s: empty config", src)

    seen: set[str] = set()
    deduped: list[Any] = []
    for t in actual:
        name = getattr(t, "name", id(t))
        if name not in seen:
            seen.add(name)
            deduped.append(t)
        else:
            logger.debug("Dropped duplicate tool: %s", name)

    specs = tools_to_specs(deduped)
    return deduped, specs
