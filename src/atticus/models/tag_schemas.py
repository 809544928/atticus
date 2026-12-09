"""值班组标签相关请求体 schema。"""

from typing import Optional

from pydantic import BaseModel, Field


class GroupTagsBody(BaseModel):
    """PUT /atticus/alert-analysis/group-tags/{group_id} 请求体（覆盖式）。"""

    business_line: Optional[str] = Field(
        None, description="业务线（单选，业务必填，须在枚举内）"
    )
    tags: list[str] = Field(default_factory=list, description="自由标签列表（覆盖写入）")
