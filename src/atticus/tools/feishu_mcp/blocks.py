"""Feishu document block parsing to Markdown."""

import asyncio
import logging
from dataclasses import dataclass
from typing import Any, Optional, TYPE_CHECKING, Union

if TYPE_CHECKING:
    from atticus.tools.feishu_mcp.client import FeishuMCPClient

logger = logging.getLogger(__name__)


# ============================================================================
# Content Part Types
# ============================================================================

@dataclass
class TextPart:
    """A text segment of document content (Markdown)."""
    text: str


@dataclass
class ImagePart:
    """A raw image from the document."""
    data: bytes
    format: str  # "png", "jpg", etc.


ContentPart = Union[TextPart, ImagePart]


# ============================================================================
# Block Type Constants (Feishu DocX API)
# Reference: https://open.feishu.cn/document/server-docs/docs/docs/docx-v1/document-block/list
# ============================================================================

# Document structure
BLOCK_TYPE_PAGE = 1
BLOCK_TYPE_TEXT = 2

# Headings (1-9 levels)
BLOCK_TYPE_HEADING1 = 3
BLOCK_TYPE_HEADING2 = 4
BLOCK_TYPE_HEADING3 = 5
BLOCK_TYPE_HEADING4 = 6
BLOCK_TYPE_HEADING5 = 7
BLOCK_TYPE_HEADING6 = 8
BLOCK_TYPE_HEADING7 = 9
BLOCK_TYPE_HEADING8 = 10
BLOCK_TYPE_HEADING9 = 11

# Lists
BLOCK_TYPE_BULLET = 12
BLOCK_TYPE_ORDERED = 13

# Special content
BLOCK_TYPE_CODE = 14
BLOCK_TYPE_QUOTE = 15
BLOCK_TYPE_EQUATION = 16
BLOCK_TYPE_TODO = 17

# Layout and structure
BLOCK_TYPE_BITABLE = 18
BLOCK_TYPE_CALLOUT = 19
BLOCK_TYPE_CHAT_CARD = 20
BLOCK_TYPE_DIAGRAM = 21
BLOCK_TYPE_DIVIDER = 22

# File types
BLOCK_TYPE_FILE = 23
BLOCK_TYPE_GRID = 24
BLOCK_TYPE_GRID_COLUMN = 25

# Media
BLOCK_TYPE_IFRAME = 26
BLOCK_TYPE_IMAGE = 27

# Interactive
BLOCK_TYPE_ISV = 28
BLOCK_TYPE_MINDNOTE = 29
BLOCK_TYPE_SHEET = 30

# Tables
BLOCK_TYPE_TABLE = 31
BLOCK_TYPE_TABLE_CELL = 32

# Synced blocks
BLOCK_TYPE_VIEW = 33
BLOCK_TYPE_UNDEFINED = 34

# Quote container
BLOCK_TYPE_QUOTE_CONTAINER = 35

# Task/OKR
BLOCK_TYPE_TASK = 36
BLOCK_TYPE_OKR = 37
BLOCK_TYPE_OKR_OBJECTIVE = 38
BLOCK_TYPE_OKR_KEY_RESULT = 39
BLOCK_TYPE_OKR_PROGRESS = 40

# Additional content types
BLOCK_TYPE_ADD_ONS = 41
BLOCK_TYPE_JIRA_ISSUE = 42
BLOCK_TYPE_WIKI_CATALOG = 43
BLOCK_TYPE_BOARD = 44
BLOCK_TYPE_AGENDA = 45
BLOCK_TYPE_AGENDA_ITEM = 46
BLOCK_TYPE_AGENDA_ITEM_TITLE = 47
BLOCK_TYPE_TABLE_OF_CONTENTS = 48
BLOCK_TYPE_SYNC_REFERENCE = 49


# Language code mapping for code blocks (Feishu uses numeric codes)
CODE_LANGUAGE_MAP = {
    1: "plaintext",
    2: "abap",
    3: "ada",
    4: "apache",
    5: "apex",
    6: "assembly",
    7: "bash",
    8: "c",
    9: "cpp",
    10: "csharp",
    11: "css",
    12: "coffeescript",
    13: "d",
    14: "dart",
    15: "delphi",
    16: "django",
    17: "dockerfile",
    18: "erlang",
    19: "fortran",
    20: "foxpro",
    21: "go",
    22: "groovy",
    23: "html",
    24: "htmlbars",
    25: "http",
    26: "haskell",
    27: "json",
    28: "java",
    29: "javascript",
    30: "julia",
    31: "kotlin",
    32: "latex",
    33: "lisp",
    34: "lua",
    35: "matlab",
    36: "makefile",
    37: "markdown",
    38: "nginx",
    39: "objectivec",
    40: "php",
    41: "perl",
    42: "powershell",
    43: "prolog",
    44: "protobuf",
    45: "python",
    46: "r",
    47: "ruby",
    48: "rust",
    49: "sas",
    50: "scala",
    51: "scheme",
    52: "scss",
    53: "shell",
    54: "sql",
    55: "swift",
    56: "thrift",
    57: "typescript",
    58: "vbscript",
    59: "visual_basic",
    60: "xml",
    61: "yaml",
}


def extract_text_from_elements(elements: list[dict], preserve_formatting: bool = True) -> str:
    """Extract text content from text elements with optional Markdown formatting.
    
    Args:
        elements: List of text element dictionaries from Feishu API
        preserve_formatting: If True, preserve bold/italic/code/link as Markdown
        
    Returns:
        Text content, optionally with Markdown formatting
    """
    text_parts = []
    
    for elem in elements:
        if "text_run" in elem:
            text_run = elem["text_run"]
            content = text_run.get("content", "")
            
            if preserve_formatting and content.strip():
                style = text_run.get("text_element_style", {})
                
                # Apply formatting in order: code > link > bold/italic
                # Inline code (highest priority - don't nest other formatting)
                if style.get("inline_code"):
                    content = f"`{content}`"
                else:
                    # Link
                    link_info = style.get("link", {})
                    link_url = link_info.get("url", "")
                    
                    # Decode URL-encoded links, preserve full URLs for document references
                    if link_url:
                        from urllib.parse import unquote
                        link_url = unquote(link_url)
                    
                    # Bold and italic
                    is_bold = style.get("bold", False)
                    is_italic = style.get("italic", False)
                    
                    if is_bold and is_italic:
                        content = f"***{content}***"
                    elif is_bold:
                        content = f"**{content}**"
                    elif is_italic:
                        content = f"*{content}*"
                    
                    # Strikethrough
                    if style.get("strikethrough"):
                        content = f"~~{content}~~"
                    
                    # Apply link last (wraps formatted content)
                    if link_url:
                        content = f"[{content}]({link_url})"
            
            text_parts.append(content)
            
        elif "mention_doc" in elem:
            doc = elem["mention_doc"]
            title = doc.get("title", "文档")
            url = doc.get("url", "")
            if url:
                from urllib.parse import unquote
                url = unquote(url)
            text_parts.append(f"[📄 {title}]({url})" if url else f"📄 {title}")
            
        elif "mention_user" in elem:
            user = elem["mention_user"]
            user_id = user.get("user_id", "")
            # Try to get display name if available
            name = user.get("name", user_id)
            text_parts.append(f"@{name}")
            
        elif "equation" in elem:
            equation = elem["equation"]
            content = equation.get("content", "")
            text_parts.append(f"${content}$")
            
        elif "reminder" in elem:
            reminder = elem["reminder"]
            text_parts.append(f"⏰ 提醒: {reminder.get('text', '')}")
            
        elif "file" in elem:
            file_info = elem["file"]
            file_name = file_info.get("file_name", "文件")
            text_parts.append(f"[📎 {file_name}]")
    
    return "".join(text_parts)


class BlockParser:
    """Parse Feishu document blocks to Markdown format."""
    
    def __init__(self, client: "FeishuMCPClient"):
        self.client = client
    
    async def parse_blocks_to_markdown(
        self,
        blocks: list[dict[str, Any]],
        download_images: bool = True,
    ) -> list[ContentPart]:
        """Parse Feishu blocks into a list of content parts.

        Returns an ordered list of TextPart and ImagePart that preserves
        the original document layout.

        Args:
            blocks: List of block dictionaries from Feishu API
            download_images: If True, download images and return as ImagePart
        """
        logger.debug(f"Parsing {len(blocks)} blocks")

        block_map = {b["block_id"]: b for b in blocks}

        # Phase 1: Download all images in parallel
        image_blocks: list[tuple[str, dict]] = []
        for block in blocks:
            if block.get("block_type") == BLOCK_TYPE_IMAGE:
                image_blocks.append((block["block_id"], block))

        image_results: dict[str, ContentPart] = {}
        if image_blocks and download_images:
            logger.debug(f"Downloading {len(image_blocks)} images in parallel")

            async def process_image(block_id: str, block: dict) -> tuple[str, ContentPart]:
                part = await self._parse_image_block(block, download_images)
                return block_id, part

            results = await asyncio.gather(*[
                process_image(bid, blk) for bid, blk in image_blocks
            ])
            image_results = dict(results)
            logger.debug(f"Downloaded {len(image_blocks)} images")

        # Phase 2: Build parts list in document order
        parts: list[ContentPart] = []
        processed_blocks: set[str] = set()

        for block in blocks:
            block_id = block["block_id"]
            if block_id in processed_blocks:
                continue

            block_type = block.get("block_type", 0)

            if block_type == BLOCK_TYPE_TABLE_CELL:
                continue

            if block_type == BLOCK_TYPE_IMAGE:
                processed_blocks.add(block_id)
                if block_id in image_results:
                    parts.append(image_results[block_id])
                else:
                    parts.append(await self._parse_image_block(block, download_images))
                continue

            content = await self._parse_single_block(
                block, block_map, processed_blocks
            )
            if content:
                parts.append(TextPart(text=content))

        logger.debug(f"Parsing complete: {len(parts)} parts")
        return parts
    
    async def _parse_single_block(
        self,
        block: dict,
        block_map: dict,
        processed_blocks: set,
    ) -> Optional[str]:
        """Parse a single non-image block to Markdown text."""
        block_id = block["block_id"]
        block_type = block.get("block_type", 0)
        processed_blocks.add(block_id)

        if block_type == BLOCK_TYPE_TEXT:
            text_data = block.get("text", {})
            elements = text_data.get("elements", [])
            return extract_text_from_elements(elements)

        if block_type in range(BLOCK_TYPE_HEADING1, BLOCK_TYPE_HEADING9 + 1):
            level = block_type - BLOCK_TYPE_HEADING1 + 1
            heading_data = block.get(f"heading{level}", {})
            elements = heading_data.get("elements", [])
            text = extract_text_from_elements(elements)
            return f"{'#' * level} {text}"

        if block_type == BLOCK_TYPE_BULLET:
            bullet_data = block.get("bullet", {})
            elements = bullet_data.get("elements", [])
            text = extract_text_from_elements(elements)
            return f"- {text}"

        if block_type == BLOCK_TYPE_ORDERED:
            ordered_data = block.get("ordered", {})
            elements = ordered_data.get("elements", [])
            text = extract_text_from_elements(elements)
            return f"1. {text}"

        if block_type == BLOCK_TYPE_CODE:
            code_data = block.get("code", {})
            elements = code_data.get("elements", [])
            text = extract_text_from_elements(elements, preserve_formatting=False)
            language_code = code_data.get("style", {}).get("language", 1)
            lang = CODE_LANGUAGE_MAP.get(language_code, "")
            return f"```{lang}\n{text}\n```"

        if block_type == BLOCK_TYPE_QUOTE:
            quote_data = block.get("quote", {})
            elements = quote_data.get("elements", [])
            text = extract_text_from_elements(elements)
            return f"> {text}"

        if block_type == BLOCK_TYPE_QUOTE_CONTAINER:
            return await self._parse_quote_container(block, block_map, processed_blocks)

        if block_type == BLOCK_TYPE_EQUATION:
            equation_data = block.get("equation", {})
            content = equation_data.get("content", "")
            return f"$$\n{content}\n$$"

        if block_type == BLOCK_TYPE_TODO:
            todo_data = block.get("todo", {})
            elements = todo_data.get("elements", [])
            text = extract_text_from_elements(elements)
            done = todo_data.get("style", {}).get("done", False)
            checkbox = "[x]" if done else "[ ]"
            return f"- {checkbox} {text}"

        if block_type == BLOCK_TYPE_DIVIDER:
            return "---"

        if block_type == BLOCK_TYPE_IMAGE:
            return None
        
        # Table
        if block_type == BLOCK_TYPE_TABLE:
            return await self._parse_table_block(block, block_map, processed_blocks)
        
        # Callout (highlighted block)
        if block_type == BLOCK_TYPE_CALLOUT:
            return await self._parse_callout_block(block, block_map, processed_blocks)
        
        # Grid layout (columns)
        if block_type == BLOCK_TYPE_GRID:
            return await self._parse_grid_block(block, block_map, processed_blocks)
        
        # Skip grid column - processed with grid
        if block_type == BLOCK_TYPE_GRID_COLUMN:
            return None
        
        # File attachment
        if block_type == BLOCK_TYPE_FILE:
            return self._parse_file_block(block)
        
        # Iframe (embedded content)
        if block_type == BLOCK_TYPE_IFRAME:
            return self._parse_iframe_block(block)
        
        # Bitable (database view)
        if block_type == BLOCK_TYPE_BITABLE:
            return self._parse_bitable_block(block)
        
        # Sheet (spreadsheet)
        if block_type == BLOCK_TYPE_SHEET:
            return self._parse_sheet_block(block)
        
        # Diagram (draw.io, etc.)
        if block_type == BLOCK_TYPE_DIAGRAM:
            return "[📊 图表/流程图 - 请在飞书中查看]"
        
        # Mindnote (mind map)
        if block_type == BLOCK_TYPE_MINDNOTE:
            return "[🧠 思维导图 - 请在飞书中查看]"
        
        # Chat card
        if block_type == BLOCK_TYPE_CHAT_CARD:
            return self._parse_chat_card_block(block)
        
        # Table of contents
        if block_type == BLOCK_TYPE_TABLE_OF_CONTENTS:
            return "[📑 目录 - 自动生成]"
        
        # Wiki catalog
        if block_type == BLOCK_TYPE_WIKI_CATALOG:
            return "[📚 Wiki 目录]"
        
        # Task
        if block_type == BLOCK_TYPE_TASK:
            return self._parse_task_block(block)
        
        # OKR related - but first check if it's actually an add_ons block with mermaid
        # Feishu uses block_type 40 for both OKR_PROGRESS and add_ons (mermaid diagrams)
        if block_type in (BLOCK_TYPE_OKR, BLOCK_TYPE_OKR_OBJECTIVE, 
                          BLOCK_TYPE_OKR_KEY_RESULT, BLOCK_TYPE_OKR_PROGRESS):
            # Check if this is actually an add_ons block (contains mermaid, etc.)
            if "add_ons" in block:
                return self._parse_add_ons_block(block)
            return self._parse_okr_block(block)
        
        # Agenda
        if block_type in (BLOCK_TYPE_AGENDA, BLOCK_TYPE_AGENDA_ITEM, 
                          BLOCK_TYPE_AGENDA_ITEM_TITLE):
            return self._parse_agenda_block(block, block_type)
        
        # Jira issue
        if block_type == BLOCK_TYPE_JIRA_ISSUE:
            return self._parse_jira_block(block)
        
        # Board
        if block_type == BLOCK_TYPE_BOARD:
            return "[📋 看板 - 请在飞书中查看]"
        
        # Synced block reference
        if block_type == BLOCK_TYPE_SYNC_REFERENCE:
            return "[🔗 同步块引用]"
        
        # ISV (third-party integration)
        if block_type == BLOCK_TYPE_ISV:
            return "[🔌 第三方应用]"
        
        # Add-ons
        if block_type == BLOCK_TYPE_ADD_ONS:
            return "[➕ 插件内容]"
        
        # View (synced reference)
        if block_type == BLOCK_TYPE_VIEW:
            return None  # Usually handled by parent
        
        # Page block (document root)
        if block_type == BLOCK_TYPE_PAGE:
            return None  # Skip page block, process children
        
        # Undefined/unknown
        if block_type == BLOCK_TYPE_UNDEFINED:
            return None
        
        # Log unknown block types for future support
        logger.debug(f"Unknown block type {block_type}: {block.get('block_id')}")
        return None
    
    async def _parse_image_block(
        self,
        block: dict,
        download_images: bool,
    ) -> ContentPart:
        """Parse an image block into a ContentPart."""
        image_data = block.get("image", {})
        file_token = image_data.get("token", "")

        if download_images and file_token:
            raw_bytes, fmt = await self.client.download_image(file_token)
            if raw_bytes is not None:
                return ImagePart(data=raw_bytes, format=fmt)

        return TextPart(text=f"[图片: {file_token}]")
    
    async def _parse_table_block(
        self,
        table_block: dict,
        block_map: dict,
        processed_blocks: set,
    ) -> str:
        """Parse a table block into Markdown table format."""
        table_data = table_block.get("table", {})
        
        # Get table dimensions
        row_size = table_data.get("property", {}).get("row_size", 0)
        column_size = table_data.get("property", {}).get("column_size", 0)
        
        if row_size == 0 or column_size == 0:
            return "[空表格]"
        
        # Get cell block IDs (in row-major order)
        cells = table_data.get("cells", [])
        
        # Parse each cell
        table_rows = []
        cell_idx = 0
        
        for row in range(row_size):
            row_cells = []
            for col in range(column_size):
                if cell_idx < len(cells):
                    cell_block_id = cells[cell_idx]
                    cell_block = block_map.get(cell_block_id, {})
                    processed_blocks.add(cell_block_id)
                    
                    # Get cell content
                    cell_content = self._parse_table_cell(cell_block, block_map, processed_blocks)
                    row_cells.append(cell_content)
                    cell_idx += 1
                else:
                    row_cells.append("")
            table_rows.append(row_cells)
        
        # Convert to Markdown table
        if not table_rows:
            return "[空表格]"
        
        md_lines = []
        
        # Header row
        header = table_rows[0]
        md_lines.append("| " + " | ".join(header) + " |")
        md_lines.append("| " + " | ".join(["---"] * len(header)) + " |")
        
        # Data rows
        for row in table_rows[1:]:
            # Pad row if needed
            while len(row) < len(header):
                row.append("")
            md_lines.append("| " + " | ".join(row) + " |")
        
        return "\n".join(md_lines)
    
    def _parse_table_cell(
        self,
        cell_block: dict,
        block_map: dict,
        processed_blocks: set,
    ) -> str:
        """Parse a table cell block to text."""
        # Table cell contains child blocks
        children = cell_block.get("children", [])
        
        cell_texts = []
        for child_id in children:
            child_block = block_map.get(child_id, {})
            processed_blocks.add(child_id)
            
            block_type = child_block.get("block_type", 0)
            
            if block_type == BLOCK_TYPE_TEXT:
                text_data = child_block.get("text", {})
                elements = text_data.get("elements", [])
                text = extract_text_from_elements(elements)
                cell_texts.append(text)
        
        # Join and clean for table cell (no newlines)
        return " ".join(cell_texts).replace("\n", " ").replace("|", "\\|")
    
    # =========================================================================
    # New Block Type Parsers
    # =========================================================================
    
    async def _parse_callout_block(
        self,
        block: dict,
        block_map: dict,
        processed_blocks: set,
    ) -> str:
        """Parse a callout (highlighted) block."""
        callout_data = block.get("callout", {})
        
        # Get callout style/emoji
        background_color = callout_data.get("background_color", 1)
        border_color = callout_data.get("border_color", 1)
        emoji_id = callout_data.get("emoji_id", "")
        
        # Map background colors to callout types
        # 1=grey, 2=brown, 3=orange, 4=yellow, 5=green, 6=blue, 7=purple, 8=pink, 9=red
        color_icons = {
            1: "💡", 2: "📝", 3: "⚠️", 4: "💡",
            5: "✅", 6: "ℹ️", 7: "🔮", 8: "💖", 9: "❗"
        }
        icon = emoji_id or color_icons.get(background_color, "💡")
        
        # Get children content
        children = block.get("children", [])
        child_texts = []
        
        for child_id in children:
            child_block = block_map.get(child_id, {})
            if child_id not in processed_blocks:
                processed_blocks.add(child_id)
                block_type = child_block.get("block_type", 0)
                
                if block_type == BLOCK_TYPE_TEXT:
                    text_data = child_block.get("text", {})
                    elements = text_data.get("elements", [])
                    text = extract_text_from_elements(elements)
                    child_texts.append(text)
        
        content = " ".join(child_texts)
        
        # Format as blockquote with icon
        lines = content.split("\n")
        quoted = "\n".join(f"> {line}" for line in lines)
        return f"> {icon} **提示**\n{quoted}"
    
    async def _parse_quote_container(
        self,
        block: dict,
        block_map: dict,
        processed_blocks: set,
    ) -> str:
        """Parse a quote container (multi-line quote)."""
        children = block.get("children", [])
        quoted_lines = []
        
        for child_id in children:
            child_block = block_map.get(child_id, {})
            if child_id not in processed_blocks:
                processed_blocks.add(child_id)
                block_type = child_block.get("block_type", 0)
                
                if block_type == BLOCK_TYPE_TEXT:
                    text_data = child_block.get("text", {})
                    elements = text_data.get("elements", [])
                    text = extract_text_from_elements(elements)
                    quoted_lines.append(f"> {text}")
                elif block_type == BLOCK_TYPE_QUOTE:
                    quote_data = child_block.get("quote", {})
                    elements = quote_data.get("elements", [])
                    text = extract_text_from_elements(elements)
                    quoted_lines.append(f"> {text}")
        
        return "\n".join(quoted_lines) if quoted_lines else "> (空引用)"
    
    async def _parse_grid_block(
        self,
        block: dict,
        block_map: dict,
        processed_blocks: set,
    ) -> str:
        """Parse a grid (multi-column layout) block."""
        grid_data = block.get("grid", {})
        column_size = grid_data.get("column_size", 2)
        
        children = block.get("children", [])
        columns_content = []
        
        for i, child_id in enumerate(children):
            child_block = block_map.get(child_id, {})
            if child_id not in processed_blocks:
                processed_blocks.add(child_id)
                
                # Each grid column contains its own children
                column_children = child_block.get("children", [])
                column_texts = []
                
                for gc_id in column_children:
                    gc_block = block_map.get(gc_id, {})
                    if gc_id not in processed_blocks:
                        processed_blocks.add(gc_id)
                        block_type = gc_block.get("block_type", 0)
                        
                        if block_type == BLOCK_TYPE_TEXT:
                            text_data = gc_block.get("text", {})
                            elements = text_data.get("elements", [])
                            text = extract_text_from_elements(elements)
                            column_texts.append(text)
                
                col_content = "\n".join(column_texts)
                columns_content.append(f"**[列 {i+1}]**\n{col_content}")
        
        # Join columns with separator
        return "\n\n---\n\n".join(columns_content)
    
    def _parse_file_block(self, block: dict) -> str:
        """Parse a file attachment block."""
        file_data = block.get("file", {})
        file_token = file_data.get("token", "")
        file_name = file_data.get("name", "未命名文件")
        file_size = file_data.get("size", 0)
        
        # Format file size
        if file_size > 1024 * 1024:
            size_str = f"{file_size / (1024*1024):.1f} MB"
        elif file_size > 1024:
            size_str = f"{file_size / 1024:.1f} KB"
        else:
            size_str = f"{file_size} B"
        
        return f"📎 **附件**: [{file_name}](feishu://file/{file_token}) ({size_str})"
    
    def _parse_iframe_block(self, block: dict) -> str:
        """Parse an iframe (embedded content) block."""
        iframe_data = block.get("iframe", {})
        url = iframe_data.get("url", "")
        component_type = iframe_data.get("component", {}).get("type", "")
        
        # Common embed types
        type_labels = {
            "bilibili": "🎬 Bilibili 视频",
            "youtube": "🎬 YouTube 视频",
            "airtable": "📊 Airtable",
            "figma": "🎨 Figma 设计",
            "miro": "📋 Miro 白板",
        }
        
        label = type_labels.get(component_type.lower(), "🔗 嵌入内容")
        
        if url:
            return f"{label}: [{url}]({url})"
        return f"{label}"
    
    def _parse_bitable_block(self, block: dict) -> str:
        """Parse a bitable (database/table) block."""
        bitable_data = block.get("bitable", {})
        token = bitable_data.get("token", "")
        view_type = bitable_data.get("view_type", "")
        
        view_labels = {
            "grid": "表格视图",
            "kanban": "看板视图",
            "form": "表单视图",
            "gallery": "画册视图",
            "gantt": "甘特图",
            "calendar": "日历视图",
        }
        
        view_label = view_labels.get(view_type, "多维表格")
        return f"📊 **{view_label}** (bitable: {token}) - 请在飞书中查看完整数据"
    
    def _parse_sheet_block(self, block: dict) -> str:
        """Parse a sheet (spreadsheet) block."""
        sheet_data = block.get("sheet", {})
        token = sheet_data.get("token", "")
        row_size = sheet_data.get("row_size", 0)
        column_size = sheet_data.get("column_size", 0)
        
        return f"📈 **电子表格** ({row_size}行 × {column_size}列) - 请在飞书中查看"
    
    def _parse_chat_card_block(self, block: dict) -> str:
        """Parse a chat card block."""
        chat_data = block.get("chat_card", {})
        chat_id = chat_data.get("chat_id", "")
        
        return f"💬 **群聊卡片** (chat: {chat_id})"
    
    def _parse_task_block(self, block: dict) -> str:
        """Parse a task block."""
        task_data = block.get("task", {})
        task_id = task_data.get("task_id", "")
        
        return f"✅ **任务** (task: {task_id}) - 请在飞书中查看详情"
    
    def _parse_okr_block(self, block: dict) -> str:
        """Parse OKR related blocks."""
        block_type = block.get("block_type", 0)
        
        if block_type == BLOCK_TYPE_OKR:
            return "🎯 **OKR**"
        elif block_type == BLOCK_TYPE_OKR_OBJECTIVE:
            obj_data = block.get("okr_objective", {})
            content = obj_data.get("content", "")
            return f"🎯 **目标 (O)**: {content}"
        elif block_type == BLOCK_TYPE_OKR_KEY_RESULT:
            kr_data = block.get("okr_key_result", {})
            content = kr_data.get("content", "")
            return f"  📌 **关键结果 (KR)**: {content}"
        elif block_type == BLOCK_TYPE_OKR_PROGRESS:
            progress_data = block.get("okr_progress", {})
            percent = progress_data.get("percent", 0)
            return f"  📊 进度: {percent}%"
        
        return "🎯 OKR 内容"
    
    def _parse_agenda_block(self, block: dict, block_type: int) -> str:
        """Parse agenda related blocks."""
        if block_type == BLOCK_TYPE_AGENDA:
            return "📅 **会议议程**"
        elif block_type == BLOCK_TYPE_AGENDA_ITEM_TITLE:
            title_data = block.get("agenda_item_title", {})
            elements = title_data.get("elements", [])
            text = extract_text_from_elements(elements)
            return f"### {text}"
        elif block_type == BLOCK_TYPE_AGENDA_ITEM:
            return ""  # Content is in children
        
        return "📅 议程项"
    
    def _parse_jira_block(self, block: dict) -> str:
        """Parse a Jira issue block."""
        jira_data = block.get("jira_issue", {})
        issue_key = jira_data.get("key", "")
        summary = jira_data.get("summary", "")
        
        if issue_key:
            return f"🔗 **Jira**: [{issue_key}] {summary}"
        return "🔗 **Jira Issue**"
    
    def _parse_add_ons_block(self, block: dict) -> str:
        """Parse an add_ons block (may contain mermaid diagrams, etc.).
        
        Feishu stores mermaid/flowchart diagrams in add_ons blocks with structure:
        {
            "add_ons": {
                "component_type_id": "blk_631fefbbae02400430b8f9f4",
                "record": "{\"data\":\"graph LR\\n    A --> B\",\"theme\":\"default\",\"view\":\"chart\"}"
            }
        }
        """
        import json as json_module
        
        add_ons_data = block.get("add_ons", {})
        record_str = add_ons_data.get("record", "")
        
        if not record_str:
            return "[➕ 插件内容]"
        
        try:
            record = json_module.loads(record_str)
            data = record.get("data", "")
            view = record.get("view", "")
            theme = record.get("theme", "default")
            
            if data:
                # Check if it looks like mermaid syntax
                data_lower = data.lower()
                is_mermaid = any(kw in data_lower for kw in [
                    "graph ", "flowchart ", "sequencediagram", "classDiagram",
                    "statediagram", "erdiagram", "gantt", "pie ", "journey"
                ])
                
                if is_mermaid:
                    # Return as mermaid code block
                    return f"```mermaid\n{data}\n```"
                else:
                    # Unknown format, return as plain code
                    return f"```\n{data}\n```"
            
        except json_module.JSONDecodeError:
            logger.warning(f"Failed to parse add_ons record: {record_str[:100]}...")
        
        return "[➕ 插件内容]"

