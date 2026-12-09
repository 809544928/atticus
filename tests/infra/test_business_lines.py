"""Tests for business_lines 校验（业务线必填 + 枚举；自由标签格式）。"""

import pytest

from atticus.infra.business_lines import (
    BUSINESS_LINES,
    TAG_MAX_COUNT,
    BusinessLineValidationError,
    TagValidationError,
    is_valid_business_line,
    validate_business_line,
    validate_tags,
)


def test_enum_is_eleven_unique():
    assert len(BUSINESS_LINES) == 11
    assert len(set(BUSINESS_LINES)) == 11


@pytest.mark.parametrize("line", BUSINESS_LINES)
def test_validate_business_line_accepts_all_enum(line):
    assert validate_business_line(line) == line
    assert is_valid_business_line(line)


def test_validate_business_line_trims_whitespace():
    assert validate_business_line("  风控  ") == "风控"


@pytest.mark.parametrize("value", [None, "", "   "])
def test_validate_business_line_rejects_empty(value):
    with pytest.raises(BusinessLineValidationError, match="必填"):
        validate_business_line(value)


@pytest.mark.parametrize("value", ["不存在的线", "INFRA", "运维 "])  # "运维 " 去空白后合法
def test_validate_business_line_rejects_unknown(value):
    stripped = value.strip()
    if stripped in BUSINESS_LINES:
        assert validate_business_line(value) == stripped
    else:
        with pytest.raises(BusinessLineValidationError, match="非法"):
            validate_business_line(value)


def test_validate_tags_empty_allowed():
    assert validate_tags(None) == []
    assert validate_tags([]) == []


def test_validate_tags_trims_and_dedups():
    assert validate_tags(["  印尼 ", "印尼", "墨西哥"]) == ["印尼", "墨西哥"]


@pytest.mark.parametrize(
    "tags,match",
    [
        ([""], "不能为空"),
        (["x" * 33], "长度"),
        (["bad tag!"], "只能包含"),
        ([f"t{i}" for i in range(TAG_MAX_COUNT + 1)], "数量"),
    ],
)
def test_validate_tags_rejects_invalid(tags, match):
    with pytest.raises(TagValidationError, match=match):
        validate_tags(tags)


def test_validate_tags_accepts_max_count():
    tags = [f"t{i}" for i in range(TAG_MAX_COUNT)]
    assert validate_tags(tags) == tags


@pytest.mark.parametrize("tag", ["风控", "ABC-1", "国内催收", "a/b", "x·y", "tag_1"])
def test_validate_tags_accepts_valid_chars(tag):
    assert validate_tags([tag]) == [tag]
