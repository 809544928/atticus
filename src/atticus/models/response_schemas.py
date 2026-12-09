"""API response wrapper schemas.

Centralized response models used by route handlers.
"""

from pydantic import BaseModel, Field

from atticus.models.common_schemas import StatusInfo
from atticus.models.schemas import AgentConfigResponse, BuiltinMCPItem

# ============================================================================
# Agent config responses
# ============================================================================


class ListAgentConfigsBody(BaseModel):
    data: list[AgentConfigResponse] = Field(default_factory=list)
    total: int = 0


class ListAgentConfigsResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: ListAgentConfigsBody = Field(default_factory=ListAgentConfigsBody)


class SingleAgentConfigBody(BaseModel):
    found: bool = False
    config: AgentConfigResponse | None = None


class SingleAgentConfigResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: SingleAgentConfigBody = Field(default_factory=SingleAgentConfigBody)


class AgentConfigBody(BaseModel):
    data: AgentConfigResponse | None = None
    verify_scheduled: int = Field(
        0,
        description=(
            "本次 save 触发的 external skill 异步校验任务数；前端用来决定是否提示"
            "'稍后刷新页面查看校验结果'"
        ),
    )


class AgentConfigCreateUpdateResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: AgentConfigBody = Field(default_factory=AgentConfigBody)


class DeleteAgentConfigBody(BaseModel):
    success: bool = False
    agent_name: str = ""


class DeleteAgentConfigResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: DeleteAgentConfigBody = Field(default_factory=DeleteAgentConfigBody)


class ReverifyMCPBody(BaseModel):
    scheduled: bool = False
    mcp_name: str = ""


class ReverifyMCPResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: ReverifyMCPBody = Field(default_factory=ReverifyMCPBody)


class AgentTypesBody(BaseModel):
    agentTypes: list[str] = Field(default_factory=list, description="system, custom")


class AgentTypesResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: AgentTypesBody = Field(default_factory=AgentTypesBody)


class BuiltinMCPsBody(BaseModel):
    items: list[BuiltinMCPItem] = Field(default_factory=list)


class BuiltinMCPsResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: BuiltinMCPsBody = Field(default_factory=BuiltinMCPsBody)


class AgentConfigValidationIssue(BaseModel):
    """单条 agent 配置校验结果。"""
    severity: str = Field(..., description="severe / warning / auto_fixed")
    field: str = Field(..., description="问题归属字段")
    code: str = Field(..., description="问题 code，便于前端做精确处理")
    message: str = Field(..., description="给用户看的人类可读描述")
    hint: str | None = None
    patch: dict | None = Field(
        None,
        description="auto_fixed 必带；前端将其 deep merge 到 formData 后再请用户确认",
    )


class AgentConfigValidateBody(BaseModel):
    issues: list[AgentConfigValidationIssue] = Field(default_factory=list)


class AgentConfigValidateResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: AgentConfigValidateBody = Field(default_factory=AgentConfigValidateBody)


class SystemEditorsBody(BaseModel):
    """Employee numbers (工号) who can create/edit system-type agents. Field name 'userIds' kept for API compatibility."""

    model_config = {"populate_by_name": True}
    user_ids: list[str] = Field(default_factory=list, alias="userIds")


class SystemEditorsResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: SystemEditorsBody = Field(default_factory=SystemEditorsBody)


# ============================================================================
# Data source discovery responses
# ============================================================================


class DataSourceItem(BaseModel):
    name: str
    type: str


class ListTypesBody(BaseModel):
    types: list[str] = Field(default_factory=list)


class ListTypesResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: ListTypesBody = Field(default_factory=ListTypesBody)


class ListSourcesBody(BaseModel):
    sources: list[DataSourceItem] = Field(default_factory=list)


class ListSourcesResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: ListSourcesBody = Field(default_factory=ListSourcesBody)


class TableItem(BaseModel):
    name: str


class ListTablesBody(BaseModel):
    tables: list[TableItem] = Field(default_factory=list)


class ListTablesResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: ListTablesBody = Field(default_factory=ListTablesBody)


class ColumnItem(BaseModel):
    name: str
    type: str = ""


class ListColumnsBody(BaseModel):
    columns: list[ColumnItem] = Field(default_factory=list)


class ListColumnsResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: ListColumnsBody = Field(default_factory=ListColumnsBody)


class DiscoverDatabasesRequest(BaseModel):
    datasource_name: str = Field(..., description="Name of the data source")
    datasource_type: str = Field(..., description="Type of the data source")


class DatabaseItem(BaseModel):
    name: str


class ListDatabasesBody(BaseModel):
    databases: list[DatabaseItem] = Field(default_factory=list)


class ListDatabasesResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: ListDatabasesBody = Field(default_factory=ListDatabasesBody)


class DiscoverTablesRequest(BaseModel):
    datasource_name: str = Field(..., description="Name of the data source")
    datasource_type: str = Field(..., description="Type of the data source")
    database: str | None = Field(None, description="Database name (for ClickHouse, Hive, etc.)")


class DiscoverColumnsRequest(BaseModel):
    datasource_name: str = Field(..., description="Name of the data source")
    datasource_type: str = Field(..., description="Type of the data source")
    table_name: str = Field(..., description="Table name")
    retention_policy: str | None = Field(
        None, description="InfluxDB retention policy name (required for influxdb)"
    )


class ValidateQueryRequest(BaseModel):
    db_type: str = Field(..., description="引擎类型，如 ClickHouse / MySQL / Hive / InfluxDB")
    query: str = Field(..., description="待校验的查询语句")
    datasource_name: str | None = Field(
        None, description="数据源名；提供后才跑 Layer3 远程 EXPLAIN(dryrun)，否则只到结构层"
    )


class ValidateQueryBody(BaseModel):
    valid: bool = True
    layer: str = "none"  # 最早失败层：safety|heuristic|structure|dryrun；通过为 none
    errors: list[str] = Field(default_factory=list)


class ValidateQueryResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: ValidateQueryBody = Field(default_factory=ValidateQueryBody)


class RetentionPolicyItem(BaseModel):
    name: str
    duration: str = ""
    is_default: bool = False


class ListRetentionPoliciesRequest(BaseModel):
    datasource_name: str = Field(..., description="Name of the InfluxDB data source")


class ListRetentionPoliciesBody(BaseModel):
    retention_policies: list[RetentionPolicyItem] = Field(default_factory=list)


class ListRetentionPoliciesResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: ListRetentionPoliciesBody = Field(default_factory=ListRetentionPoliciesBody)
