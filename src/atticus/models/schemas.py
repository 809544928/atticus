"""API request/response schemas."""

from datetime import datetime
from typing import Any, List, Literal, Optional

from pydantic import BaseModel, Field

# ============================================================================
# Shared (data source / MCP)
# ============================================================================


class ColumnSchema(BaseModel):
    """Database column schema."""

    name: str = Field(..., description="Column name")
    type: str = Field(..., description="Column data type (e.g., bigint, varchar, datetime)")
    # description / columns 上的 description 都允许为空，AI 渐进填写或用户手动模式下
    # 还没补齐时不应阻塞保存。
    description: str = Field(default="", description="Column description")
    is_primary_key: bool = Field(default=False, description="Whether this is a primary key")


class TableSchema(BaseModel):
    """Database table schema."""

    name: str = Field(..., description="Table name")
    description: str = Field(default="", description="Table description")
    columns: list[ColumnSchema] = Field(default_factory=list, description="List of columns")
    database: Optional[str] = Field(None, description="Database name (ClickHouse, Hive, etc.)")
    retention_policy: Optional[str] = Field(None, description="InfluxDB retention policy name")


class MetricSchema(BaseModel):
    """Prometheus/monitoring metric schema."""

    name: str = Field(..., description="Metric name")
    type: str = Field(default="", description="Metric type (counter, gauge, histogram, summary)")
    description: str = Field(default="", description="Metric description")
    labels: list[str] = Field(default_factory=list, description="Metric labels")


class DataSourceConfig(BaseModel):
    """Data source configuration (metadata only, no connection details)."""

    name: str = Field(..., description="Data source name (unique identifier)")
    type: Literal[
        "mysql",
        "postgresql",
        "prometheus",
        "influxdb",
        "clickhouse",
        "mongodb",
        "lindorm",
        "hive",
        "redis",
        "hbase",
    ] = Field(..., description="Data source type")
    description: str = Field(default="", description="Data source description")
    tables: Optional[list[TableSchema]] = Field(
        None, description="Table schemas (for SQL databases)"
    )
    metrics: Optional[list[MetricSchema]] = Field(
        None, description="Metric schemas (for monitoring systems)"
    )


class MCPServerConfigSchema(BaseModel):
    """MCP server configuration."""

    name: str = Field(..., description="MCP server name")
    type: str = Field(default="sse", description="Server type (sse or stdio)")
    url: Optional[str] = Field(None, description="Server URL (for SSE type)")


class ExternalSkillRef(BaseModel):
    """External skill 引用（agent_config.external_skills 单项 schema）。

    设计：``agent_config.external_skills`` 只存 ref + per-(agent, sha) 的校验态。
    正文 + 内容元数据放在 ``external_skill_versions``（per-sha 全局唯一）。
    校验态写在这里，是因为 LLM 校验需要 agent.mcp_servers 上下文：
    同一个 skill 在 agent1 / agent2 下的"MCP 契约"判定可能不同，必须 per-agent 存。

    name / description 是冷冻时刻的快照，供前端不查 OSS 即可渲染列表。
    """

    item_id: str = Field(..., description="ai-hub plaza item id (ps-xxx)")
    commit_sha: str = Field(..., description="锁定的 GitLab commit sha（40 位 hex 或前 7 位）")
    name: str = Field(default="", description="冷冻的 skill name（来自 frontmatter）")
    description: str = Field(default="", description="冷冻的 skill description")
    mcp_servers_snapshot: list[str] = Field(
        default_factory=list,
        description="add 时刻当前 agent.mcp_servers 的 name 列表（历史字段，目前用于审计与回看，不参与新版校验决策）",
    )
    mcp_tools: list[str] = Field(
        default_factory=list,
        description="frontmatter.mcp_tools 抽取的依赖列表快照（add 时锁定，方便前端零查询渲染徽章）",
    )
    body_size: Optional[int] = Field(
        default=None, description="SKILL.md 体积（字节，add 时刻快照）"
    )
    # ── 异步 LLM 校验状态（per-(agent, sha)） ────────────────────────────
    verification_status: str = Field(
        default="verified",
        description=(
            "verifying / verified / rejected；缺省值 verified 兼容历史数据"
            "（功能上线前已存在的 ref 视为已通过）"
        ),
    )
    verification_reason: str = Field(default="", description="rejected 时的失败说明（人类可读）")
    verification_issues: list[dict] = Field(
        default_factory=list,
        description="LLM 详细 issue 列表（{type, line?, evidence,...}），运营复盘用",
    )
    mcp_resolved: list[dict] = Field(
        default_factory=list,
        description="LLM 判定的 tool→server 匹配关系，[{tool, server}]",
    )
    mcp_missing: list[str] = Field(
        default_factory=list,
        description="LLM 判定未在 agent.mcp_servers 中找到提供方的 server 名清单",
    )
    verified_at: Optional[datetime] = Field(default=None, description="最近一次校验完成时间")


class BuiltinMCPItem(BaseModel):
    """Built-in MCP server info returned to the frontend."""

    name: str = Field(..., description="MCP 名称，如 component-service")
    description: str = Field(..., description="人类可读描述")
    url_base_path: str = Field(
        ..., description="URL 匹配模式 (host+path)，前端可用于客户端冲突校验"
    )
    enabled: bool = Field(..., description="系统是否已配置该 MCP 的 URL")


# ============================================================================
# Agent config (unified system + custom)
# ============================================================================

# Prompt JSON shape: {"analysis_guidelines": "...", "domain_knowledge": "..."}
AGENT_PROMPT_JSON_KEYS = ("analysis_guidelines", "domain_knowledge")


class AgentConfigCreate(BaseModel):
    """Request model for creating an agent config."""

    model_config = {"populate_by_name": True}
    agent_name: str = Field(..., description="Agent name (unique)")
    agent_type: str = Field(
        "custom",
        description="system | custom | langfuse-analyst | chat-agent",
        alias="agentType",
    )
    description: str = Field(default="", description="Description")
    feishu_root_link: Optional[str] = Field(None, description="Feishu root link")
    metrics_sources: list[DataSourceConfig] = Field(default_factory=list)
    mcp_servers: Any = Field(
        default_factory=list, description="MCP 配置，合法 JSON 直接存储，不解析"
    )
    external_skills: list[ExternalSkillRef] = Field(
        default_factory=list,
        description="外部 skill 引用列表（用户授权的外部 MCP 的使用说明书），见 ExternalSkillRef",
    )
    prompt: Optional[str] = Field(
        None,
        description="JSON string: {analysis_guidelines, domain_knowledge}",
    )
    operators: Optional[List[str]] = Field(
        None, description="可操作成员邮箱列表；不传则自动设为创建人"
    )
    business_line: Optional[str] = Field(
        None, description="业务线（单选，业务必填，须在枚举内）"
    )
    tags: Optional[List[str]] = Field(
        None, description="自由标签（无标签池，仅格式校验）"
    )


class AgentConfigUpdate(BaseModel):
    """Request model for updating an agent config."""

    description: Optional[str] = None
    feishu_root_link: Optional[str] = None
    metrics_sources: Optional[list[DataSourceConfig]] = None
    mcp_servers: Optional[Any] = None
    external_skills: Optional[list[ExternalSkillRef]] = None
    prompt: Optional[str] = None
    operators: Optional[List[str]] = Field(None, description="可操作成员邮箱列表")
    business_line: Optional[str] = Field(
        None, description="业务线（单选，业务必填，须在枚举内）"
    )
    tags: Optional[List[str]] = Field(None, description="自由标签（无标签池，仅格式校验）")


class DisabledMCPInfo(BaseModel):
    """用于前端展示的「已因重复被禁用」的 MCP 信息。"""

    mcp_name: str = Field(..., description="MCP 名称")
    disabled_reason: str = Field("", description="被禁用的原因（人类可读）")
    verified_at: Optional[datetime] = Field(None, description="判定完成时间")


class AgentConfigResponse(BaseModel):
    """Response model for agent config."""

    model_config = {"populate_by_name": True}

    id: Optional[str] = None
    agent_name: str = ""
    agent_type: str = Field("custom", alias="agentType")
    description: str = ""
    feishu_root_link: Optional[str] = None
    metrics_sources: list[DataSourceConfig] = Field(default_factory=list)
    mcp_servers: Any = Field(
        default_factory=list,
        description="MCP 配置，仅返回用户原始输入字段（内部校验元数据已剥离）",
    )
    external_skills: list[ExternalSkillRef] = Field(
        default_factory=list,
        description="外部 skill 引用列表（见 ExternalSkillRef）",
    )
    disabled_mcps: list[DisabledMCPInfo] = Field(
        default_factory=list,
        description="因与内置工具重复被系统自动禁用的 MCP 列表；前端用于渲染失效提示",
    )
    prompt: Optional[str] = None
    operators: List[str] = Field(default_factory=list, description="可操作成员邮箱列表")
    business_line: Optional[str] = Field(None, description="业务线（单选）")
    tags: List[str] = Field(default_factory=list, description="自由标签")
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    created_by: Optional[str] = None
    updated_by: Optional[str] = None
    copyPath: Optional[str] = Field(None, description="e.g. /atticus/agent/{agent_name}/run")
