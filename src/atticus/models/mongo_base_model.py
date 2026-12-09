from datetime import datetime
from typing import Any, Optional, Dict, List

from pydantic import BaseModel, field_validator, Field

from atticus.infra.timezone import utc_to_shanghai


class MongoBaseModel(BaseModel):
    model_config = {
        "from_attributes": True,
        "populate_by_name": True
    }

    @field_validator('timestamp', 'updated_at', 'created_at', check_fields=False)
    @classmethod
    def convert_timestamp_fields(cls, value: Any) -> Any:
        # 只处理 datetime 类型的值
        if isinstance(value, datetime):
            return utc_to_shanghai(value)
        return value


class AgentConfigModel(MongoBaseModel):
    """Model for agent_config collection: unified agent config (system + custom)."""
    id: Optional[Any] = Field(default=None, alias="_id")
    agent_name: str = ""
    agent_type: str = "custom"  # system | custom | langfuse-analyst | chat-agent
    description: str = ""
    feishu_root_link: Optional[str] = None
    metrics_sources: list[Dict[str, Any]] = []
    mcp_servers: list[Dict[str, Any]] = []
    # External skills（用户授权的外部 MCP 的"使用说明书"）。
    # 仅存 ref，运行期按 (item_id, commit_sha) 反查 external_skill_versions 拿元数据 + OSS 内容。
    # 单项 schema: {item_id, commit_sha, name, description, mcp_servers_snapshot}
    external_skills: list[Dict[str, Any]] = []
    prompt: Optional[str] = None  # JSON: {"analysis_guidelines": "...", "domain_knowledge": "..."}
    operators: List[str] = Field(default_factory=list)
    business_line: Optional[str] = None  # 业务线（DB 可空兼容旧数据；保存接口层校验必填 + 枚举）
    tags: List[str] = Field(default_factory=list)  # 自由标签（无标签池，仅格式校验）
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    created_by: Optional[str] = None
    updated_by: Optional[str] = None
    is_deleted: bool = False
