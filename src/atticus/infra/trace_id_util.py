import uuid


def generate_uuid(prefix: str, *, suffix: str | None = None) -> str:
    """生成全局唯一的 uuid，带场景前缀（可选后缀）。

    - 仅 prefix：返回 `{prefix}-{uuid4.hex}`，如 chat-a1b2c3d4e5f6...
    - 带 suffix：返回 `{prefix}-{suffix}-{uuid4.hex}`，如 inspection-task123-a1b2c3d4...
    """
    raw = uuid.uuid4().hex
    if suffix is not None:
        return f"{prefix}-{suffix}-{raw}"
    return f"{prefix}-{raw}"


def generate_trace_id() -> str:
    """生成一个新的 trace_id。

    格式：32 个小写十六进制字符 (``uuid4().hex``) —— 正好符合 Langfuse / OTel
    ``TraceId`` 规范 (16 字节 hex)，因此同一个值既可以作为业务 ``trace_id``
    写入 MongoDB，也可以直接用作 Langfuse 的 ``trace_id``，实现跨系统
    同 ID 关联 (Atticus Mongo / InfluxDB ``langfuse_traces`` / Langfuse UI)。
    """
    return uuid.uuid4().hex


def generate_session_id() -> str:
    return generate_uuid(prefix="s")
