"""skill 中央注册表。

在 ``REGISTERED_SKILLS`` 中登记 skill，Agent 再通过
``get_skill_specs_for_agent`` 查询自己可以使用的 skill。
"""

from __future__ import annotations

from pathlib import Path

from atticus.agents.prompt_template.config import SkillSpec

SKILLS_DIR = Path(__file__).parent


REGISTERED_SKILLS: list[SkillSpec] = [
    SkillSpec(
        name="寻找最匹配的 SOP 文档",
        description=(
            "当上下文中存在 SOP 链接（含目录/根节点），调用本 skill 在目录下定位具体 SOP 文档。"
            "禁止只读一次 feishu_read_content 就停止——"
            "空文档/读取失败意味着它是目录，需要 feishu_list_tree 继续向下遍历。"
        ),
        path=str(SKILLS_DIR / "find_best_sop.md"),
        # custom-debug-agent 与 chat-agent 共用：两者都依赖 agent_config 的 feishu
        # 根目录，在主对话 / debug 场景里继续向下定位具体 SOP / 文档。
        agents=["custom-debug-agent", "chat-agent"],
    ),
    SkillSpec(
        name="Grafana 仪表盘数据读取",
        description=(
            "使用 grafana_* 工具读取并分析 Grafana 仪表盘数据。"
            "当用户提供 Grafana 仪表盘 URL 并希望查看指标、排查问题或了解服务健康状态时使用。"
        ),
        path=str(SKILLS_DIR / "grafana-dashboard-reader.md"),
        agents=None,
    ),
    # apm_analysis skill：系统化使用 APM 工具链，从全景概览到 Pod 级细节，分析服务性能问题。
    SkillSpec(
        name="APM 指标分析",
        description=(
            "系统化使用 APM 工具链分析服务性能问题。先用 apm_overview 获取全景，"
            "再根据异常类型（延迟/错误率/SLA）选择深挖路径，最终定位到 Pod 级别。"
        ),
        path=str(SKILLS_DIR / "apm_analysis.md"),
        agents=None,
    ),
    # log_analysis skill：漏斗式日志分析，从统计趋势到聚类搜索到单请求追踪，逐步聚焦问题根因。
    # 含 Istio sidecar access log 分析和 K8s 事件查询。
    SkillSpec(
        name="日志分析",
        description=(
            "漏斗式日志分析：先统计（error_trend → error_classify → pattern_detect），"
            "再搜索（cluster → sample），最后追踪（trace_id / request_id）。"
            "从宏观趋势逐步聚焦到单条请求。"
            "含 Istio 访问日志分析和 K8s 事件查询（OOMKilled/探针失败/调度异常等）。"
        ),
        path=str(SKILLS_DIR / "log_analysis.md"),
        agents=None,
    ),
    # change_correlation skill：分析时间窗口内所有类型的变更事件，与性能异常做关联，定位可疑变更。
    SkillSpec(
        name="变更关联分析",
        description=(
            "分析时间窗口内所有类型的变更事件，与性能异常做时间关联，"
            "判断哪些变更可能是问题的触发因素。不预设变更类型，从数据中发现。"
        ),
        path=str(SKILLS_DIR / "change_correlation.md"),
        agents=None,
    ),
    # code_investigation skill：在 GitLab 仓库中追踪近期代码变更，定位可能引发生产问题的改动。
    SkillSpec(
        name="代码追踪",
        description=(
            "在 GitLab 仓库中追踪与问题相关的代码变更。查 MR、查提交、搜代码，"
            "定位近期哪些代码改动可能引发了生产问题。"
        ),
        path=str(SKILLS_DIR / "code_investigation.md"),
        agents=None,
    ),
    # feishu_knowledge skill：在飞书 Wiki 中检索架构文档、运维手册、历史案例等知识信息。
    SkillSpec(
        name="飞书知识检索",
        description=(
            "在飞书 Wiki 中检索与问题相关的知识文档（架构文档、运维手册、历史案例等）。"
            "支持目录浏览、批量预览和全文精读，快速定位所需信息。"
        ),
        path=str(SKILLS_DIR / "feishu_knowledge.md"),
        agents=None,
    ),
    SkillSpec(
        name="服务拓扑分析",
        description=(
            "系统化使用服务拓扑工具链分析服务依赖关系和调用链路问题。"
            "从全景拓扑出发，逐层下钻到服务间接口、组件实体级别，定位上下游调用异常。"
        ),
        path=str(SKILLS_DIR / "topology_analysis.md"),
        agents=None,
    ),
    SkillSpec(
        name="CPU Profiling 分析",
        description=(
            "使用 Pyroscope Profiling 工具链分析服务 CPU 热点函数。"
            "先用摘要接口快速定位 Top N 热点，按需深入调用栈或做差异对比。"
        ),
        path=str(SKILLS_DIR / "profiling_analysis.md"),
        agents=None,
    ),
    SkillSpec(
        name="SOP 优化与生成",
        description=(
            "优化或生成 LLM 可执行的 SOP 文档。接收原始 SOP（飞书链接或纯文本）或从零开始，"
            "结合目标 Agent 可用的工具列表，输出符合标准结构的、可被 LLM 一步步执行的 SOP。"
        ),
        path=str(SKILLS_DIR / "sop_optimization.md"),
        agents=None,
    ),
]

# ---------------------------------------------------------------------------
# 按 agent 解析 skills + 构建 get_skill_procedure 所需 dict
# ---------------------------------------------------------------------------


def get_skill_specs_for_agent(
    agent_id: str | None,
    *,
    path_must_exist: bool = True,
) -> list[SkillSpec]:
    """返回某个 Agent 可以使用的 skill 列表。

    ``agent_id`` 是当前 endpoint/Agent 标识，例如 ``custom-debug-agent``。
    ``path_must_exist=True`` 时，只返回对应 Markdown 文件真实存在的 skill。

    规则：``SkillSpec.agents`` 为 ``None`` 表示对所有 Agent 开放；
    否则只有当 ``agent_id`` 出现在 ``agents`` 列表中时才返回。
    """
    result: list[SkillSpec] = []
    for spec in REGISTERED_SKILLS:
        # 指定了允许使用的 Agent，但当前 Agent 不在名单中时，跳过该 skill。
        if spec.agents is not None and agent_id not in spec.agents:
            continue
        # 过滤掉注册信息存在、但对应 Markdown 文件已经不存在的 skill。
        if path_must_exist and not Path(spec.path).is_file():
            continue
        result.append(spec)
    return result


def build_skills_registry_dict(specs: list[SkillSpec]) -> dict[str, Path]:
    """把 SkillSpec 列表转换成 ``skill 名称 -> 文件路径`` 的字典。

    这个字典会传给 ``make_get_skill_procedure_tool``，工具收到 skill 名称后，
    就能根据映射找到对应的 Markdown 文件。
    """
    return {s.name: Path(s.path) for s in specs}


# ---------------------------------------------------------------------------
# 便捷索引：按名称快速查找已注册 skill
# ---------------------------------------------------------------------------

_SKILL_BY_NAME: dict[str, SkillSpec] = {s.name: s for s in REGISTERED_SKILLS}

FIND_BEST_SOP_SKILL_SPEC = _SKILL_BY_NAME["寻找最匹配的 SOP 文档"]
FIND_BEST_SOP_SKILL_PATH = SKILLS_DIR / "find_best_sop.md"

APM_ANALYSIS_SKILL_SPEC = _SKILL_BY_NAME["APM 指标分析"]
APM_ANALYSIS_SKILL_PATH = SKILLS_DIR / "apm_analysis.md"

LOG_ANALYSIS_SKILL_SPEC = _SKILL_BY_NAME["日志分析"]
LOG_ANALYSIS_SKILL_PATH = SKILLS_DIR / "log_analysis.md"

CHANGE_CORRELATION_SKILL_SPEC = _SKILL_BY_NAME["变更关联分析"]
CHANGE_CORRELATION_SKILL_PATH = SKILLS_DIR / "change_correlation.md"

CODE_INVESTIGATION_SKILL_SPEC = _SKILL_BY_NAME["代码追踪"]
CODE_INVESTIGATION_SKILL_PATH = SKILLS_DIR / "code_investigation.md"

FEISHU_KNOWLEDGE_SKILL_SPEC = _SKILL_BY_NAME["飞书知识检索"]
FEISHU_KNOWLEDGE_SKILL_PATH = SKILLS_DIR / "feishu_knowledge.md"

TOPOLOGY_ANALYSIS_SKILL_SPEC = _SKILL_BY_NAME["服务拓扑分析"]
TOPOLOGY_ANALYSIS_SKILL_PATH = SKILLS_DIR / "topology_analysis.md"

PROFILING_ANALYSIS_SKILL_SPEC = _SKILL_BY_NAME["CPU Profiling 分析"]
PROFILING_ANALYSIS_SKILL_PATH = SKILLS_DIR / "profiling_analysis.md"

SOP_OPTIMIZATION_SKILL_SPEC = _SKILL_BY_NAME["SOP 优化与生成"]
SOP_OPTIMIZATION_SKILL_PATH = SKILLS_DIR / "sop_optimization.md"

# 巡检指令 Harness 内联使用，不通过 get_skill_procedure 暴露给通用 Agent
INSPECTION_INSTRUCTION_SKILL_PATH = SKILLS_DIR / "inspection_instruction.md"

# Agent Harness 内联使用，引导 AI 生成完整 agent 配置
AGENT_HARNESS_SKILL_PATH = SKILLS_DIR / "agent_harness.md"

# Experiment Harness 内联使用，引导 AI 生成 / 编辑评测实验配置
EXPERIMENT_HARNESS_SKILL_PATH = SKILLS_DIR / "experiment_harness.md"

ALL_DOMAIN_SKILL_SPECS = list(REGISTERED_SKILLS)
ALL_DOMAIN_SKILL_PATHS = build_skills_registry_dict(REGISTERED_SKILLS)

__all__ = [
    "SKILLS_DIR",
    "REGISTERED_SKILLS",
    "get_skill_specs_for_agent",
    "build_skills_registry_dict",
    "FIND_BEST_SOP_SKILL_PATH",
    "FIND_BEST_SOP_SKILL_SPEC",
    "APM_ANALYSIS_SKILL_PATH",
    "APM_ANALYSIS_SKILL_SPEC",
    "LOG_ANALYSIS_SKILL_PATH",
    "LOG_ANALYSIS_SKILL_SPEC",
    "CHANGE_CORRELATION_SKILL_PATH",
    "CHANGE_CORRELATION_SKILL_SPEC",
    "CODE_INVESTIGATION_SKILL_PATH",
    "CODE_INVESTIGATION_SKILL_SPEC",
    "FEISHU_KNOWLEDGE_SKILL_PATH",
    "FEISHU_KNOWLEDGE_SKILL_SPEC",
    "TOPOLOGY_ANALYSIS_SKILL_PATH",
    "TOPOLOGY_ANALYSIS_SKILL_SPEC",
    "PROFILING_ANALYSIS_SKILL_PATH",
    "PROFILING_ANALYSIS_SKILL_SPEC",
    "SOP_OPTIMIZATION_SKILL_PATH",
    "SOP_OPTIMIZATION_SKILL_SPEC",
    "INSPECTION_INSTRUCTION_SKILL_PATH",
    "AGENT_HARNESS_SKILL_PATH",
    "EXPERIMENT_HARNESS_SKILL_PATH",
    "ALL_DOMAIN_SKILL_SPECS",
    "ALL_DOMAIN_SKILL_PATHS",
]
