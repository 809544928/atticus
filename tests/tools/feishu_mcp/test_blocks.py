"""Tests for Feishu document block parsing."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from atticus.tools.feishu_mcp.blocks import (
    BLOCK_TYPE_BULLET,
    BLOCK_TYPE_CODE,
    BLOCK_TYPE_DIVIDER,
    BLOCK_TYPE_EQUATION,
    BLOCK_TYPE_HEADING1,
    BLOCK_TYPE_HEADING2,
    BLOCK_TYPE_HEADING3,
    BLOCK_TYPE_IMAGE,
    BLOCK_TYPE_ORDERED,
    BLOCK_TYPE_PAGE,
    BLOCK_TYPE_QUOTE,
    BLOCK_TYPE_TABLE,
    BLOCK_TYPE_TABLE_CELL,
    BLOCK_TYPE_TEXT,
    BLOCK_TYPE_TODO,
    CODE_LANGUAGE_MAP,
    BlockParser,
    ImagePart,
    TextPart,
    extract_text_from_elements,
)


def _parts_to_str(parts):
    """Convert list[ContentPart] to a single string for assertion convenience."""
    texts = []
    for p in parts:
        if isinstance(p, TextPart):
            texts.append(p.text)
        elif isinstance(p, ImagePart):
            texts.append("[IMAGE]")
    return "\n\n".join(texts)


class TestBlockTypeConstants:
    """Tests for block type constants."""

    def test_text_block_type(self):
        """Test TEXT block type value."""
        assert BLOCK_TYPE_TEXT == 2

    def test_heading_block_types(self):
        """Test heading block types are sequential."""
        assert BLOCK_TYPE_HEADING1 == 3
        assert BLOCK_TYPE_HEADING2 == 4
        assert BLOCK_TYPE_HEADING3 == 5

    def test_list_block_types(self):
        """Test list block types."""
        assert BLOCK_TYPE_BULLET == 12
        assert BLOCK_TYPE_ORDERED == 13

    def test_code_block_type(self):
        """Test CODE block type."""
        assert BLOCK_TYPE_CODE == 14

    def test_quote_block_type(self):
        """Test QUOTE block type."""
        assert BLOCK_TYPE_QUOTE == 15

    def test_todo_block_type(self):
        """Test TODO block type."""
        assert BLOCK_TYPE_TODO == 17

    def test_divider_block_type(self):
        """Test DIVIDER block type."""
        assert BLOCK_TYPE_DIVIDER == 22

    def test_image_block_type(self):
        """Test IMAGE block type."""
        assert BLOCK_TYPE_IMAGE == 27

    def test_table_block_types(self):
        """Test TABLE block types."""
        assert BLOCK_TYPE_TABLE == 31
        assert BLOCK_TYPE_TABLE_CELL == 32


class TestCodeLanguageMap:
    """Tests for code language mapping."""

    def test_common_languages_mapped(self):
        """Test that common programming languages are mapped."""
        assert CODE_LANGUAGE_MAP.get(45) == "python"
        assert CODE_LANGUAGE_MAP.get(29) == "javascript"
        assert CODE_LANGUAGE_MAP.get(57) == "typescript"
        assert CODE_LANGUAGE_MAP.get(21) == "go"
        assert CODE_LANGUAGE_MAP.get(28) == "java"
        assert CODE_LANGUAGE_MAP.get(48) == "rust"

    def test_plaintext_mapping(self):
        """Test plaintext mapping."""
        assert CODE_LANGUAGE_MAP.get(1) == "plaintext"

    def test_shell_and_bash_mapping(self):
        """Test shell/bash mapping."""
        assert CODE_LANGUAGE_MAP.get(7) == "bash"
        assert CODE_LANGUAGE_MAP.get(53) == "shell"

    def test_data_format_languages(self):
        """Test data format languages."""
        assert CODE_LANGUAGE_MAP.get(27) == "json"
        assert CODE_LANGUAGE_MAP.get(60) == "xml"
        assert CODE_LANGUAGE_MAP.get(61) == "yaml"


class TestExtractTextFromElements:
    """Tests for extract_text_from_elements function."""

    def test_simple_text_run(self):
        """Test extracting simple text."""
        elements = [
            {"text_run": {"content": "Hello World"}}
        ]
        result = extract_text_from_elements(elements)
        assert result == "Hello World"

    def test_multiple_text_runs(self):
        """Test extracting multiple text runs."""
        elements = [
            {"text_run": {"content": "Hello "}},
            {"text_run": {"content": "World"}},
        ]
        result = extract_text_from_elements(elements)
        assert result == "Hello World"

    def test_bold_formatting(self):
        """Test bold text formatting."""
        elements = [
            {
                "text_run": {
                    "content": "Bold Text",
                    "text_element_style": {"bold": True}
                }
            }
        ]
        result = extract_text_from_elements(elements, preserve_formatting=True)
        assert result == "**Bold Text**"

    def test_italic_formatting(self):
        """Test italic text formatting."""
        elements = [
            {
                "text_run": {
                    "content": "Italic Text",
                    "text_element_style": {"italic": True}
                }
            }
        ]
        result = extract_text_from_elements(elements, preserve_formatting=True)
        assert result == "*Italic Text*"

    def test_bold_italic_formatting(self):
        """Test bold and italic text formatting."""
        elements = [
            {
                "text_run": {
                    "content": "Bold Italic",
                    "text_element_style": {"bold": True, "italic": True}
                }
            }
        ]
        result = extract_text_from_elements(elements, preserve_formatting=True)
        assert result == "***Bold Italic***"

    def test_inline_code_formatting(self):
        """Test inline code formatting."""
        elements = [
            {
                "text_run": {
                    "content": "code",
                    "text_element_style": {"inline_code": True}
                }
            }
        ]
        result = extract_text_from_elements(elements, preserve_formatting=True)
        assert result == "`code`"

    def test_strikethrough_formatting(self):
        """Test strikethrough text formatting."""
        elements = [
            {
                "text_run": {
                    "content": "deleted",
                    "text_element_style": {"strikethrough": True}
                }
            }
        ]
        result = extract_text_from_elements(elements, preserve_formatting=True)
        assert result == "~~deleted~~"

    def test_link_formatting(self):
        """Test link formatting."""
        elements = [
            {
                "text_run": {
                    "content": "Link Text",
                    "text_element_style": {
                        "link": {"url": "https://example.com"}
                    }
                }
            }
        ]
        result = extract_text_from_elements(elements, preserve_formatting=True)
        assert result == "[Link Text](https://example.com)"

    def test_mention_doc(self):
        """Test document mention."""
        elements = [
            {
                "mention_doc": {
                    "title": "My Document",
                    "url": "https://example.feishu.cn/wiki/doc-token-123"
                }
            }
        ]
        result = extract_text_from_elements(elements)
        assert "My Document" in result
        assert "doc-token-123" in result

    def test_mention_user(self):
        """Test user mention."""
        elements = [
            {
                "mention_user": {
                    "user_id": "user123",
                    "name": "John Doe"
                }
            }
        ]
        result = extract_text_from_elements(elements)
        assert "@John Doe" in result

    def test_equation_element(self):
        """Test equation element."""
        elements = [
            {
                "equation": {
                    "content": "E = mc^2"
                }
            }
        ]
        result = extract_text_from_elements(elements)
        assert "$E = mc^2$" in result

    def test_reminder_element(self):
        """Test reminder element."""
        elements = [
            {
                "reminder": {
                    "text": "Meeting at 3pm"
                }
            }
        ]
        result = extract_text_from_elements(elements)
        assert "提醒" in result
        assert "Meeting at 3pm" in result

    def test_file_element(self):
        """Test file element."""
        elements = [
            {
                "file": {
                    "file_name": "document.pdf"
                }
            }
        ]
        result = extract_text_from_elements(elements)
        assert "document.pdf" in result

    def test_preserve_formatting_false(self):
        """Test with preserve_formatting=False."""
        elements = [
            {
                "text_run": {
                    "content": "Bold Text",
                    "text_element_style": {"bold": True}
                }
            }
        ]
        result = extract_text_from_elements(elements, preserve_formatting=False)
        assert result == "Bold Text"
        assert "**" not in result


class TestBlockParser:
    """Tests for BlockParser class."""

    @pytest.fixture
    def mock_client(self):
        """Create a mock FeishuMCPClient."""
        client = MagicMock()
        client.download_image = AsyncMock(return_value=(b"fake_image_bytes", "png"))
        return client

    @pytest.fixture
    def parser(self, mock_client):
        """Create a BlockParser with mock client."""
        return BlockParser(client=mock_client)

    @pytest.mark.asyncio
    async def test_parse_text_block(self, parser):
        """Test parsing a text block."""
        blocks = [
            {
                "block_id": "block1",
                "block_type": BLOCK_TYPE_TEXT,
                "text": {
                    "elements": [
                        {"text_run": {"content": "Hello World"}}
                    ]
                }
            }
        ]
        result = await parser.parse_blocks_to_markdown(blocks)
        assert "Hello World" in _parts_to_str(result)

    @pytest.mark.asyncio
    async def test_parse_heading_blocks(self, parser):
        """Test parsing heading blocks."""
        blocks = [
            {
                "block_id": "h1",
                "block_type": BLOCK_TYPE_HEADING1,
                "heading1": {
                    "elements": [{"text_run": {"content": "Heading 1"}}]
                }
            },
            {
                "block_id": "h2",
                "block_type": BLOCK_TYPE_HEADING2,
                "heading2": {
                    "elements": [{"text_run": {"content": "Heading 2"}}]
                }
            },
            {
                "block_id": "h3",
                "block_type": BLOCK_TYPE_HEADING3,
                "heading3": {
                    "elements": [{"text_run": {"content": "Heading 3"}}]
                }
            },
        ]
        result = await parser.parse_blocks_to_markdown(blocks)
        text = _parts_to_str(result)
        assert "# Heading 1" in text
        assert "## Heading 2" in text
        assert "### Heading 3" in text

    @pytest.mark.asyncio
    async def test_parse_bullet_list(self, parser):
        """Test parsing bullet list block."""
        blocks = [
            {
                "block_id": "bullet1",
                "block_type": BLOCK_TYPE_BULLET,
                "bullet": {
                    "elements": [{"text_run": {"content": "List item"}}]
                }
            }
        ]
        result = await parser.parse_blocks_to_markdown(blocks)
        assert "- List item" in _parts_to_str(result)

    @pytest.mark.asyncio
    async def test_parse_ordered_list(self, parser):
        """Test parsing ordered list block."""
        blocks = [
            {
                "block_id": "ordered1",
                "block_type": BLOCK_TYPE_ORDERED,
                "ordered": {
                    "elements": [{"text_run": {"content": "First item"}}]
                }
            }
        ]
        result = await parser.parse_blocks_to_markdown(blocks)
        assert "1. First item" in _parts_to_str(result)

    @pytest.mark.asyncio
    async def test_parse_code_block(self, parser):
        """Test parsing code block."""
        blocks = [
            {
                "block_id": "code1",
                "block_type": BLOCK_TYPE_CODE,
                "code": {
                    "elements": [{"text_run": {"content": "print('hello')"}}],
                    "style": {"language": 45}  # Python
                }
            }
        ]
        result = await parser.parse_blocks_to_markdown(blocks)
        text = _parts_to_str(result)
        assert "```python" in text
        assert "print('hello')" in text
        assert "```" in text

    @pytest.mark.asyncio
    async def test_parse_quote_block(self, parser):
        """Test parsing quote block."""
        blocks = [
            {
                "block_id": "quote1",
                "block_type": BLOCK_TYPE_QUOTE,
                "quote": {
                    "elements": [{"text_run": {"content": "Quote text"}}]
                }
            }
        ]
        result = await parser.parse_blocks_to_markdown(blocks)
        assert "> Quote text" in _parts_to_str(result)

    @pytest.mark.asyncio
    async def test_parse_equation_block(self, parser):
        """Test parsing equation block."""
        blocks = [
            {
                "block_id": "eq1",
                "block_type": BLOCK_TYPE_EQUATION,
                "equation": {
                    "content": "E = mc^2"
                }
            }
        ]
        result = await parser.parse_blocks_to_markdown(blocks)
        text = _parts_to_str(result)
        assert "$$" in text
        assert "E = mc^2" in text

    @pytest.mark.asyncio
    async def test_parse_todo_unchecked(self, parser):
        """Test parsing unchecked todo block."""
        blocks = [
            {
                "block_id": "todo1",
                "block_type": BLOCK_TYPE_TODO,
                "todo": {
                    "elements": [{"text_run": {"content": "Task item"}}],
                    "style": {"done": False}
                }
            }
        ]
        result = await parser.parse_blocks_to_markdown(blocks)
        assert "- [ ] Task item" in _parts_to_str(result)

    @pytest.mark.asyncio
    async def test_parse_todo_checked(self, parser):
        """Test parsing checked todo block."""
        blocks = [
            {
                "block_id": "todo2",
                "block_type": BLOCK_TYPE_TODO,
                "todo": {
                    "elements": [{"text_run": {"content": "Done task"}}],
                    "style": {"done": True}
                }
            }
        ]
        result = await parser.parse_blocks_to_markdown(blocks)
        assert "- [x] Done task" in _parts_to_str(result)

    @pytest.mark.asyncio
    async def test_parse_divider_block(self, parser):
        """Test parsing divider block."""
        blocks = [
            {
                "block_id": "divider1",
                "block_type": BLOCK_TYPE_DIVIDER,
            }
        ]
        result = await parser.parse_blocks_to_markdown(blocks)
        assert "---" in _parts_to_str(result)

    @pytest.mark.asyncio
    async def test_parse_image_block_with_download(self, parser, mock_client):
        """Test parsing image block returns ImagePart when downloaded."""
        blocks = [
            {
                "block_id": "img1",
                "block_type": BLOCK_TYPE_IMAGE,
                "image": {
                    "token": "image-token-123"
                }
            }
        ]
        result = await parser.parse_blocks_to_markdown(
            blocks,
            download_images=True,
        )
        assert len(result) == 1
        assert isinstance(result[0], ImagePart)
        assert result[0].data == b"fake_image_bytes"
        assert result[0].format == "png"

    @pytest.mark.asyncio
    async def test_parse_image_block_without_download(self, parser, mock_client):
        """Test parsing image block without downloading returns placeholder."""
        blocks = [
            {
                "block_id": "img1",
                "block_type": BLOCK_TYPE_IMAGE,
                "image": {
                    "token": "image-token-123"
                }
            }
        ]
        result = await parser.parse_blocks_to_markdown(
            blocks,
            download_images=False,
        )
        assert len(result) == 1
        assert isinstance(result[0], TextPart)
        assert "image-token-123" in result[0].text
        mock_client.download_image.assert_not_called()

    @pytest.mark.asyncio
    async def test_parse_table_block(self, parser):
        """Test parsing table block."""
        blocks = [
            {
                "block_id": "table1",
                "block_type": BLOCK_TYPE_TABLE,
                "table": {
                    "property": {"row_size": 2, "column_size": 2},
                    "cells": ["cell1", "cell2", "cell3", "cell4"]
                }
            },
            {
                "block_id": "cell1",
                "block_type": BLOCK_TYPE_TABLE_CELL,
                "children": ["text1"]
            },
            {
                "block_id": "cell2",
                "block_type": BLOCK_TYPE_TABLE_CELL,
                "children": ["text2"]
            },
            {
                "block_id": "cell3",
                "block_type": BLOCK_TYPE_TABLE_CELL,
                "children": ["text3"]
            },
            {
                "block_id": "cell4",
                "block_type": BLOCK_TYPE_TABLE_CELL,
                "children": ["text4"]
            },
            {
                "block_id": "text1",
                "block_type": BLOCK_TYPE_TEXT,
                "text": {"elements": [{"text_run": {"content": "Header 1"}}]}
            },
            {
                "block_id": "text2",
                "block_type": BLOCK_TYPE_TEXT,
                "text": {"elements": [{"text_run": {"content": "Header 2"}}]}
            },
            {
                "block_id": "text3",
                "block_type": BLOCK_TYPE_TEXT,
                "text": {"elements": [{"text_run": {"content": "Data 1"}}]}
            },
            {
                "block_id": "text4",
                "block_type": BLOCK_TYPE_TEXT,
                "text": {"elements": [{"text_run": {"content": "Data 2"}}]}
            },
        ]
        result = await parser.parse_blocks_to_markdown(blocks)
        text = _parts_to_str(result)
        assert "|" in text
        assert "---" in text
        assert "Header 1" in text
        assert "Data 1" in text

    @pytest.mark.asyncio
    async def test_parse_empty_table(self, parser):
        """Test parsing empty table block."""
        blocks = [
            {
                "block_id": "table1",
                "block_type": BLOCK_TYPE_TABLE,
                "table": {
                    "property": {"row_size": 0, "column_size": 0},
                    "cells": []
                }
            }
        ]
        result = await parser.parse_blocks_to_markdown(blocks)
        assert "空表格" in _parts_to_str(result)

    @pytest.mark.asyncio
    async def test_parse_page_block_skipped(self, parser):
        """Test that page block is skipped."""
        blocks = [
            {
                "block_id": "page1",
                "block_type": BLOCK_TYPE_PAGE,
            },
            {
                "block_id": "text1",
                "block_type": BLOCK_TYPE_TEXT,
                "text": {
                    "elements": [{"text_run": {"content": "Content"}}]
                }
            }
        ]
        result = await parser.parse_blocks_to_markdown(blocks)
        assert "Content" in _parts_to_str(result)

    @pytest.mark.asyncio
    async def test_parse_multiple_blocks(self, parser):
        """Test parsing multiple blocks."""
        blocks = [
            {
                "block_id": "h1",
                "block_type": BLOCK_TYPE_HEADING1,
                "heading1": {
                    "elements": [{"text_run": {"content": "Title"}}]
                }
            },
            {
                "block_id": "text1",
                "block_type": BLOCK_TYPE_TEXT,
                "text": {
                    "elements": [{"text_run": {"content": "Paragraph 1"}}]
                }
            },
            {
                "block_id": "bullet1",
                "block_type": BLOCK_TYPE_BULLET,
                "bullet": {
                    "elements": [{"text_run": {"content": "Item 1"}}]
                }
            },
        ]
        result = await parser.parse_blocks_to_markdown(blocks)
        text = _parts_to_str(result)
        assert "# Title" in text
        assert "Paragraph 1" in text
        assert "- Item 1" in text


class TestBlockParserHelpers:
    """Tests for BlockParser helper methods."""

    @pytest.fixture
    def mock_client(self):
        """Create a mock FeishuMCPClient."""
        return MagicMock()

    @pytest.fixture
    def parser(self, mock_client):
        """Create a BlockParser with mock client."""
        return BlockParser(client=mock_client)

    def test_parse_file_block(self, parser):
        """Test parsing file attachment block."""
        block = {
            "file": {
                "token": "file-token",
                "name": "document.pdf",
                "size": 2 * 1024 * 1024  # 2 MB (must be > 1MB to show MB)
            }
        }
        result = parser._parse_file_block(block)
        assert "document.pdf" in result
        assert "MB" in result

    def test_parse_file_block_small_file(self, parser):
        """Test parsing small file attachment."""
        block = {
            "file": {
                "token": "file-token",
                "name": "small.txt",
                "size": 512  # 512 bytes
            }
        }
        result = parser._parse_file_block(block)
        assert "small.txt" in result
        assert "512" in result

    def test_parse_iframe_block(self, parser):
        """Test parsing iframe block."""
        block = {
            "iframe": {
                "url": "https://youtube.com/watch?v=xxx",
                "component": {"type": "youtube"}
            }
        }
        result = parser._parse_iframe_block(block)
        assert "YouTube" in result
        assert "youtube.com" in result

    def test_parse_bitable_block(self, parser):
        """Test parsing bitable block."""
        block = {
            "bitable": {
                "token": "bitable-token",
                "view_type": "grid"
            }
        }
        result = parser._parse_bitable_block(block)
        assert "表格视图" in result

    def test_parse_sheet_block(self, parser):
        """Test parsing sheet block."""
        block = {
            "sheet": {
                "token": "sheet-token",
                "row_size": 100,
                "column_size": 10
            }
        }
        result = parser._parse_sheet_block(block)
        assert "100行" in result
        assert "10列" in result

    def test_parse_chat_card_block(self, parser):
        """Test parsing chat card block."""
        block = {
            "chat_card": {
                "chat_id": "chat-123"
            }
        }
        result = parser._parse_chat_card_block(block)
        assert "群聊卡片" in result
        assert "chat-123" in result

    def test_parse_task_block(self, parser):
        """Test parsing task block."""
        block = {
            "task": {
                "task_id": "task-456"
            }
        }
        result = parser._parse_task_block(block)
        assert "任务" in result
        assert "task-456" in result

    def test_parse_jira_block(self, parser):
        """Test parsing Jira issue block."""
        block = {
            "jira_issue": {
                "key": "PROJ-123",
                "summary": "Fix bug"
            }
        }
        result = parser._parse_jira_block(block)
        assert "Jira" in result
        assert "PROJ-123" in result
        assert "Fix bug" in result
