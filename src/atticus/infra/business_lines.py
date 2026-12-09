"""业务线枚举常量 + 业务线/标签校验（Atticus 自有）。

业务线值域固定为 11 条中文 ``cnName``（所见即所存），来源 ``business-list.md``，
``region`` 维度本次忽略。变更靠改本常量发版，不提供管理 UI / 接口。

自由标签不再维护标签池，仅做格式校验（长度 / 字符 / 数量）。
"""

from __future__ import annotations

import re

# 业务线枚举：存储 & 展示值统一用中文 cnName，顺序与 business-list.md 一致。
BUSINESS_LINES: list[str] = [
    "运维",
    "业务决策中台",
    "ai中台",
    "大数据",
    "内部服务",
    "前端",
    "风控",
    "测试",
    "现金借贷",
    "征信",
    "基础架构",
]

_BUSINESS_LINE_SET = set(BUSINESS_LINES)

# 自由标签格式约束
TAG_MAX_LEN = 32
TAG_MAX_COUNT = 5
_TAG_PATTERN = re.compile(r"^[\w\u4e00-\u9fff\-·/]+$", re.UNICODE)


class BusinessLineValidationError(Exception):
    """业务线非法（缺失 / 不在枚举内），对应 HTTP 422。"""


class TagValidationError(Exception):
    """自由标签格式违规，对应 HTTP 422。"""


def is_valid_business_line(value: str | None) -> bool:
    """业务线是否在枚举内（不含空值判断）。"""
    return value in _BUSINESS_LINE_SET


def validate_business_line(value: str | None) -> str:
    """校验业务线（业务必填）：去首尾空白后必须 ∈ 枚举，否则抛错。"""
    trimmed = (value or "").strip()
    if not trimmed:
        raise BusinessLineValidationError("业务线必填")
    if trimmed not in _BUSINESS_LINE_SET:
        raise BusinessLineValidationError(
            f"业务线非法：{trimmed}（须为 {' | '.join(BUSINESS_LINES)} 之一）"
        )
    return trimmed


def validate_tags(tags: list[str] | None) -> list[str]:
    """校验自由标签：仅格式（长度 / 字符 / 数量），不校验是否在池中。

    - 每项去首尾空白后 1–32 字符，匹配 ``^[\\w\\u4e00-\\u9fff\\-·/]+$``
    - 去重后最多 ``TAG_MAX_COUNT`` 个；允许空数组
    """
    if not tags:
        return []
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in tags:
        name = (raw or "").strip()
        if not name:
            raise TagValidationError("标签不能为空")
        if len(name) > TAG_MAX_LEN:
            raise TagValidationError(f"标签长度不能超过 {TAG_MAX_LEN} 个字符：{name}")
        if not _TAG_PATTERN.match(name):
            raise TagValidationError(f"标签只能包含中英文、数字、- _ · /：{name}")
        if name in seen:
            continue
        seen.add(name)
        cleaned.append(name)
    if len(cleaned) > TAG_MAX_COUNT:
        raise TagValidationError(f"标签数量不能超过 {TAG_MAX_COUNT} 个")
    return cleaned
