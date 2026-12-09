import base64
import logging
import time
from typing import Optional

from langchain_core.tools import tool

from atticus.tools.feishu_mcp.blocks import ContentPart, ImagePart, TextPart
from atticus.tools.feishu_mcp.client import FeishuMCPClient

logger = logging.getLogger(__name__)

# Global client instance
_client: Optional[FeishuMCPClient] = None

# ---------------------------------------------------------------------------
# Trace-scoped content cache for feishu wiki content
# Key: (trace_id, node_token, download_images)
# Value: (timestamp, list[ContentPart] | None)
# ---------------------------------------------------------------------------
_CONTENT_CACHE: dict[tuple[str, str, bool], tuple[float, list[ContentPart] | None]] = {}
_CACHE_TTL_SECONDS = 300  # 5 min, covers a single agent trace


def _get_current_trace_id() -> Optional[str]:
    """Best-effort retrieval of trace_id from request context."""
    try:
        from atticus.infra.request_context import get_request_context

        ctx = get_request_context()
        return ctx.trace_id if ctx else None
    except Exception:
        return None


def _evict_stale_cache() -> None:
    """Remove entries older than TTL (lazy eviction)."""
    cutoff = time.monotonic() - _CACHE_TTL_SECONDS
    stale = [k for k, (ts, _) in _CONTENT_CACHE.items() if ts < cutoff]
    for k in stale:
        del _CONTENT_CACHE[k]


async def _get_wiki_content_cached(
    node_token: str,
    *,
    download_images: bool,
) -> list[ContentPart] | None:
    """Fetch wiki content with trace-scoped caching.

    Same trace + same node_token + same download_images → return cached result.
    Falls back to direct API call when trace_id is unavailable.
    """
    trace_id = _get_current_trace_id()
    cache_key: tuple[str, str, bool] | None = None

    if trace_id:
        _evict_stale_cache()
        cache_key = (trace_id, node_token, download_images)
        cached = _CONTENT_CACHE.get(cache_key)
        if cached is not None:
            logger.debug("feishu content cache HIT: %s (images=%s)", node_token, download_images)
            return cached[1]

    client = get_client()
    parts = await client.get_wiki_content(
        node_token,
        use_blocks_api=True,
        download_images=download_images,
    )

    if cache_key is not None:
        _CONTENT_CACHE[cache_key] = (time.monotonic(), parts)
        logger.debug("feishu content cache STORE: %s (images=%s)", node_token, download_images)

    return parts


def _node_token_from_wiki_link(wiki_link: str) -> str:
    """从 wiki_link 解析出 node_token。

    支持两种输入：
    - 完整链接：https://xxx.feishu.cn/wiki/BRenwX2hYiwKASke3axcbqtInJd → 取 /wiki/ 后一段
    - 纯 node_token：BRenwX2hYiwKASke3axcbqtInJd → 原样返回

    Args:
        wiki_link: 飞书 wiki 全链接或 node_token 字符串

    Returns:
        解析后的 node_token，若为空或无效则返回空字符串
    """
    if not wiki_link or not isinstance(wiki_link, str):
        return ""
    s = wiki_link.strip()
    if "/wiki/" in s:
        return s.split("/wiki/")[-1].split("?")[0].split("#")[0].strip()
    return s


def get_client() -> FeishuMCPClient:
    """Get or create Feishu client singleton."""
    global _client
    if _client is None:
        _client = FeishuMCPClient()
    return _client


# Default parent node is intentionally not used.
# Callers must provide parent_node_token explicitly.
async def _get_space_id(parent_node_token: Optional[str] = None) -> Optional[str]:
    """Get space_id from parent_node_token if available.

    If parent_node_token is provided (or DEFAULT_PARENT_NODE is set),
    automatically fetch the space_id from the node info.

    Args:
        parent_node_token: The parent node token (uses DEFAULT_PARENT_NODE if not provided)

    Returns:
        The space_id if found, None otherwise
    """
    node_token = parent_node_token
    if not node_token:
        return None

    client = get_client()
    try:
        space_id = await client.get_space_id_from_node_token(node_token)
        if space_id:
            logger.debug(f"Auto-detected space_id={space_id} from node_token={node_token}")
        return space_id
    except Exception as e:
        logger.warning(f"Failed to get space_id from node_token {node_token}: {e}")
        return None


@tool
async def feishu_list_tree(
    space_id: Optional[str] = None,
    parent_wiki_link: Optional[str] = None,
) -> str:
    """Browse the wiki document tree structure (one level only).

    WHEN TO USE:
    - Starting point: Explore the root directory structure
    - Navigation: Browse subdirectories after finding a folder
    - Discovery: See what's available without knowing specific document names

    LIMITATION: Only lists DIRECT children (one level). For nested folders, call again with folder's wiki_link.

    Args:
        space_id: Wiki space ID (auto-detected from parent_wiki_link if not provided)
        parent_wiki_link: 父节点飞书 wiki 全链接，如 https://xxx.feishu.cn/wiki/xxx（也可直接传 node_token）

    Returns:
        List of documents/folders with their wiki_links for further navigation
    """
    if not parent_wiki_link:
        return "需要指定父节点。请提供 parent_wiki_link（飞书 wiki 全链接或 node_token）"

    parent_node_token = _node_token_from_wiki_link(parent_wiki_link)
    if not parent_node_token:
        return "无法从 parent_wiki_link 解析出 node_token，请检查链接格式（如 https://xxx.feishu.cn/wiki/xxx）"

    if not space_id:
        space_id = await _get_space_id(parent_node_token)
        if not space_id:
            return (
                "无法从父节点获取 Wiki Space ID。请提供 space_id 参数或确保 parent_wiki_link 有效"
            )

    logger.debug(f"Listing wiki tree: space={space_id}, parent={parent_node_token}")

    client = get_client()
    try:
        nodes = await client.get_wiki_nodes(space_id, parent_node_token)

        if not nodes:
            return f"Wiki 空间 {space_id} 下父节点 {parent_node_token} 中未找到文档。"

        lines = ["Wiki 文档结构:\n"]
        for node in nodes:
            title = node.get("title", "无标题")
            node_token = node.get("node_token", "")
            node_type = node.get("node_type", "doc")
            has_child = node.get("has_child", False)

            icon = "[目录]" if node_type == "folder" or has_child else "[文档]"
            lines.append(f"{icon} {title}")
            lines.append(f"   wiki_link: {node_token}")
            if has_child:
                lines.append(
                    f"   (有子节点，使用 feishu_list_tree(parent_wiki_link='{node_token}') 查看)"
                )
            lines.append("")

        return "\n".join(lines)

    except Exception as e:
        logger.error(f"List tree failed: {e}")
        return f"获取文档列表失败: {str(e)}"


@tool
async def feishu_head(
    wiki_link: str,
    max_chars: int = 300,
) -> str:
    """Preview the first N characters of ONE document (quick relevance check).

    WHEN TO USE:
    - Quick check: Determine if a document is relevant before full read
    - Cost-efficient: Saves tokens when scanning multiple documents
    - Fast decision: See document overview without full content

    LIMITATION: Images shown as [图片] placeholders. Use feishu_read_content for full images.
    TIP: For multiple documents, use feishu_head_batch() instead (much faster).

    Args:
        wiki_link: 飞书 wiki 文档全链接，如 https://xxx.feishu.cn/wiki/xxx（也可直接传 node_token）
        max_chars: Maximum characters to return (default 300)

    Returns:
        Document title and first N characters of content
    """
    if max_chars < 0:
        return f"max_chars 不能为负数，当前值: {max_chars}"

    node_token = _node_token_from_wiki_link(wiki_link)
    if not node_token:
        return "无法从 wiki_link 解析出 node_token，请检查链接格式（如 https://xxx.feishu.cn/wiki/xxx）"

    logger.debug(f"Preview wiki content: {node_token} (max {max_chars} chars)")

    try:
        parts = await _get_wiki_content_cached(node_token, download_images=False)

        if not parts:
            return f"无法读取文档 {wiki_link} 的内容"

        content = _content_parts_to_text(parts)
        preview = content[:max_chars]
        if len(content) > max_chars:
            preview += f"\n\n... (共 {len(content)} 字符，使用 feishu_read_content 查看完整内容)"

        return f"文档预览 (wiki_link: {wiki_link})\n{'=' * 40}\n\n{preview}"

    except Exception as e:
        logger.error(f"Head failed: {e}")
        return f"预览文档失败: {str(e)}"


def _content_parts_to_text(parts: list[ContentPart]) -> str:
    """Merge content parts into a plain-text Markdown string (images become placeholders)."""
    texts: list[str] = []
    for p in parts:
        if isinstance(p, TextPart):
            texts.append(p.text)
        elif isinstance(p, ImagePart):
            texts.append("[图片]")
    return "\n\n".join(texts)


def _content_parts_to_multimodal(parts: list[ContentPart]) -> list[dict]:
    """Convert content parts to LangChain multimodal content blocks."""
    blocks: list[dict] = []
    text_buf: list[str] = []

    def flush_text():
        if text_buf:
            blocks.append({"type": "text", "text": "\n\n".join(text_buf)})
            text_buf.clear()

    for p in parts:
        if isinstance(p, TextPart):
            text_buf.append(p.text)
        elif isinstance(p, ImagePart):
            flush_text()
            b64 = base64.b64encode(p.data).decode("ascii")
            mime = f"image/{p.format}"
            blocks.append(
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:{mime};base64,{b64}"},
                }
            )

    flush_text()
    return blocks


@tool
async def feishu_read_content(
    wiki_link: str,
) -> list[dict]:
    """Read FULL content of a Feishu wiki document (complete with images, tables, etc).

    Returns multimodal content blocks: text segments interleaved with raw images
    (base64-encoded). Images appear at their original positions in the document,
    so you can interpret diagrams, screenshots, and charts directly.

    WHEN TO USE:
    - After preview: You've used feishu_head/feishu_head_batch and confirmed relevance
    - Deep analysis: Need complete information including tables, images, code blocks
    - SOP execution: Reading step-by-step procedures or detailed documentation

    TOKEN COST: Returns full document content (can be large). Preview first!

    Rich content support:
    - Text, headings, lists, quotes
    - Tables (converted to Markdown)
    - Code blocks (with syntax highlighting)
    - Images (raw images for direct LLM analysis)
    - Todos, dividers, callouts

    Args:
        wiki_link: 飞书 wiki 文档全链接，如 https://xxx.feishu.cn/wiki/xxx（也可直接传 node_token）

    Returns:
        Multimodal content blocks (list of text and image_url dicts)
    """
    node_token = _node_token_from_wiki_link(wiki_link)
    if not node_token:
        return [
            {
                "type": "text",
                "text": "无法从 wiki_link 解析出 node_token，请检查链接格式（如 https://xxx.feishu.cn/wiki/xxx）",
            }
        ]

    logger.debug(f"Reading wiki: {node_token}")

    client = get_client()
    try:
        parts = await _get_wiki_content_cached(node_token, download_images=True)

        if parts is None:
            logger.warning(
                f"get_wiki_content returned None for {node_token}, "
                "falling back to raw_content via docx API."
            )
            node_info = await client.get_wiki_node_info(node_token)
            if node_info and node_info.get("obj_token"):
                fallback = await client.get_docx_content(node_info["obj_token"])
                if fallback:
                    parts = [TextPart(text=fallback)]

        if parts is None:
            logger.warning(f"No content returned for {node_token}")
            return [
                {
                    "type": "text",
                    "text": f"无法读取文档 {wiki_link} 的内容。可能是权限问题或文档不存在。",
                }
            ]

        all_empty = all(isinstance(p, TextPart) and not p.text.strip() for p in parts)
        if all_empty:
            parts = [TextPart(text="(文档内容为空)")]

        header = TextPart(text=f"文档内容 (wiki_link: {wiki_link})\n{'=' * 50}")
        return _content_parts_to_multimodal([header] + parts)

    except Exception as e:
        logger.error(f"Read content failed: {e}")
        return [{"type": "text", "text": f"读取文档失败: {str(e)}"}]


@tool
async def feishu_head_batch(
    wiki_links: list[str],
    max_chars: int = 300,
) -> str:
    """Batch preview MULTIPLE documents in parallel (highly efficient).

    WHEN TO USE:
    - Best practice: After feishu_list_tree returns multiple documents
    - Efficient scanning: Preview 3-10 documents simultaneously
    - Quick filtering: Determine which documents to read in full

    LIMITATION: Max 10 documents at once. Images shown as placeholders.
    TIP: ALWAYS prefer this over multiple feishu_head() calls - it's 10x faster!

    Args:
        wiki_links: 飞书 wiki 文档链接列表（全链接或 node_token，最多 10 个）
        max_chars: Maximum characters per document preview (default 300)

    Returns:
        Previews of all documents with their wiki_links for reference

    Example:
        feishu_head_batch(wiki_links=["https://xxx.feishu.cn/wiki/xxx", "token2"])
    """
    if max_chars < 0:
        return f"max_chars 不能为负数，当前值: {max_chars}"

    import asyncio

    node_tokens: list[str] = []
    link_by_token: dict[str, str] = {}
    for w in wiki_links:
        if not w or not isinstance(w, str):
            continue
        token = _node_token_from_wiki_link(w)
        if token and token not in link_by_token:
            node_tokens.append(token)
            link_by_token[token] = w.strip()

    if not node_tokens:
        return "wiki_links 中无有效链接，请提供飞书 wiki 全链接或 node_token"

    if len(node_tokens) > 10:
        logger.warning(f"Too many items ({len(node_tokens)}), limiting to 10")
        node_tokens = node_tokens[:10]
        link_by_token = {t: link_by_token[t] for t in node_tokens}

    logger.debug(f"Batch preview: {len(node_tokens)} documents")

    async def preview_one(token: str) -> tuple[str, str, int]:
        """Preview a single document, return (wiki_link, preview, total_length)."""
        wiki_link = link_by_token.get(token, token)
        try:
            parts = await _get_wiki_content_cached(token, download_images=False)
            if parts:
                content = _content_parts_to_text(parts)
                preview = content[:max_chars]
                if len(content) > max_chars:
                    preview += "..."
                return (wiki_link, preview, len(content))
            return (wiki_link, "(空文档)", 0)
        except Exception as e:
            logger.error(f"Preview failed for {token}: {e}")
            return (wiki_link, f"(读取失败: {e})", 0)

    results = await asyncio.gather(*[preview_one(token) for token in node_tokens])

    lines = [f"批量预览 ({len(results)} 个文档)\n"]

    for i, (wiki_link, preview, total_len) in enumerate(results, 1):
        lines.append(f"{'─' * 50}")
        lines.append(f"[{i}] wiki_link: {wiki_link}")
        if total_len > 0:
            lines.append(f"   (共 {total_len} 字符)")
        lines.append("")
        lines.append(preview)
        lines.append("")

    lines.append(f"{'─' * 50}")
    lines.append('使用 feishu_read_content(wiki_link="...") 查看完整内容')

    return "\n".join(lines)


@tool
async def feishu_create_doc(
    parent_wiki_link: str,
    title: str,
    content: str,
) -> str:
    """Create a new Feishu wiki document with Markdown content under a specified directory.

    🎯 WHEN TO USE:
    - Write inspection/analysis reports to a Feishu wiki directory
    - Save generated content as a Feishu document for team sharing
    - Create documentation under a specific wiki node

    The document is created with **application identity** (tenant_access_token),
    not a personal user account.

    Pipeline: create empty doc → convert Markdown to blocks → insert blocks → move doc to wiki tree.

    Args:
        parent_wiki_link: 目标飞书 wiki 目录全链接，如 https://xxx.feishu.cn/wiki/xxx（也可直接传 node_token）。
                          文档将创建在此目录下。
        title: 文档标题（纯文本，1-800 字符）。
        content: 文档正文（Markdown 格式）。支持标题、列表、代码块、引用、分割线、表格等。
                 图片链接需为公网可访问地址。

    Returns:
        创建结果，包含文档链接；失败时返回错误信息。
    """
    parent_node_token = _node_token_from_wiki_link(parent_wiki_link)
    if not parent_node_token:
        return (
            "❌ 无法从 parent_wiki_link 解析出 node_token，"
            "请检查链接格式（如 https://xxx.feishu.cn/wiki/xxx）"
        )

    if not title or not title.strip():
        return "❌ 文档标题不能为空"

    if not content or not content.strip():
        return "❌ 文档内容不能为空"

    client = get_client()
    try:
        result = await client.create_wiki_document(
            parent_node_token=parent_node_token,
            title=title.strip(),
            markdown_content=content,
        )
        url = result.get("url", "")
        blocks_inserted = result.get("blocks_inserted", "0")
        doc_id = result.get("document_id", "")

        return (
            f"✅ 文档已创建并写入飞书 Wiki 目录\n"
            f"   标题: {title.strip()}\n"
            f"   链接: {url}\n"
            f"   文档 ID: {doc_id}\n"
            f"   写入块数: {blocks_inserted}"
        )
    except Exception as e:
        logger.error("feishu_create_doc failed: %s", e, exc_info=True)
        return f"❌ 创建飞书文档失败: {e}"


# Export feishu tools
feishu_tools = [
    feishu_list_tree,
    feishu_head,
    feishu_head_batch,
    feishu_read_content,
    feishu_create_doc,
]


def get_tool_defs() -> list:
    """Get framework-agnostic tool definitions for feishu tools.

    Note: These tools use the @tool decorator which is already LangChain-native.
    For now, return empty list since they can't be easily converted to ToolDef.
    The feishu_tools list should be used directly for these tools.

    Returns:
        Empty list (use feishu_tools directly instead).
    """
    return []
