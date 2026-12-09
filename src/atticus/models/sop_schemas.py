"""Schemas for SOP Harness API."""

from typing import Optional

from pydantic import BaseModel, Field

from atticus.models.common_schemas import StatusInfo


# ---------- Write to Feishu ----------

class WriteFeishuRequest(BaseModel):
    """Request body for writing optimized SOP to a new Feishu wiki document."""
    parentWikiLink: str = Field(..., description="目标飞书 wiki 目录链接，新文档将创建在该目录下")
    title: str = Field(..., description="文档标题")
    content: str = Field(..., description="文档正文（Markdown 格式）")


class WriteFeishuBody(BaseModel):
    documentId: str = ""
    url: str = ""
    wikiToken: str = ""


class WriteFeishuResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: WriteFeishuBody = Field(default_factory=WriteFeishuBody)


# ---------- Read from Feishu（优化模式读原 SOP 全文）----------

class ReadFeishuBody(BaseModel):
    markdown: str = ""
    title: str = ""


class ReadFeishuResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: ReadFeishuBody = Field(default_factory=ReadFeishuBody)


# ---------- Get Agent Tools (for SOP context) ----------

class AgentToolInfo(BaseModel):
    """Summary of a single tool available to an agent."""
    name: str = ""
    description: str = ""
    source: str = ""  # builtin | mcp:<server_name>
    parameters: dict = Field(default_factory=dict)  # 参数名→{type,required,description}，供 SOP 自检校验参数名


class AgentToolsBody(BaseModel):
    agentName: str = ""
    tools: list[AgentToolInfo] = Field(default_factory=list)
    mcpServers: list[str] = Field(default_factory=list)
    feishuRootLink: Optional[str] = None


class AgentToolsResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: AgentToolsBody = Field(default_factory=AgentToolsBody)
