"""Schemas for common API services."""

from pydantic import BaseModel

# ---------- Business Error Codes ----------


class BizCode:
    """Centralized business error codes."""

    SUCCESS = 0
    PARAM_ERROR = 10001
    INTERNAL_ERROR = 10002
    CONVERSATION_IN_PROGRESS = 10003  # 上次对话未完成，不允许发起新对话
    RATE_LIMITED = 10004  # per-agent 并发已达上限
    ENDPOINT_DEPRECATED = 10010  # 旧接口已弃用 / 调用方需迁移
    PERMISSION_DENIED = 10020  # 用户无权调用该接口 / 不在白名单


class StatusInfo(BaseModel):
    code: int = BizCode.SUCCESS
    detail: str = ""
    serverResponseTime: int = 0

    @classmethod
    def success(cls) -> "StatusInfo":
        return cls(code=BizCode.SUCCESS)

    @classmethod
    def error(cls, detail: str, code: int = BizCode.PARAM_ERROR) -> "StatusInfo":
        return cls(code=code, detail=detail)
