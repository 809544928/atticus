"""从 prompt_template/domain_knowledge 目录加载领域知识文档；解析业务配置中的 domain_knowledge（文本或飞书 URL）。"""

from __future__ import annotations

import logging
from pathlib import Path

logger = logging.getLogger(__name__)

_DOMAIN_KNOWLEDGE_DIR: Path | None = None


def _is_feishu_wiki_url(s: str) -> bool:
    """判断字符串是否为飞书 wiki 地址。"""
    if not s or not isinstance(s, str):
        return False
    return "feishu.cn/wiki/" in s.strip()


def get_domain_knowledge_dir() -> Path:
    """返回 domain_knowledge 目录的绝对路径（与 renderer.py 同级的 domain_knowledge 子目录）。"""
    global _DOMAIN_KNOWLEDGE_DIR
    if _DOMAIN_KNOWLEDGE_DIR is None:
        _DOMAIN_KNOWLEDGE_DIR = Path(__file__).resolve().parent / "domain_knowledge"
    return _DOMAIN_KNOWLEDGE_DIR


def load_domain_knowledge(*filenames: str) -> str | None:
    """按文件名从 domain_knowledge 目录读取内容；可传多个文件名，返回第一个成功读取的全文。"""
    base = get_domain_knowledge_dir()
    for name in filenames:
        path = base / name
        if path.is_file():
            try:
                return path.read_text(encoding="utf-8")
            except Exception as e:
                logger.debug("Skip domain_knowledge %s: %s", path, e)
    return None


async def resolve_domain_knowledge_content(domain_knowledge: str | None) -> str | None:
    """解析 domain_knowledge：若为飞书 wiki 地址则拉取正文并返回；否则返回原文本。

    用于在 custom agent 使用前将「文本或飞书地址」统一成可注入 prompt 的文本。
    """
    if not domain_knowledge or not domain_knowledge.strip():
        return None
    s = domain_knowledge.strip()
    if not _is_feishu_wiki_url(s):
        return s
    try:
        from atticus.tools.feishu_mcp.blocks import ImagePart, TextPart
        from atticus.tools.feishu_mcp.tools import _node_token_from_wiki_link, get_client

        node_token = _node_token_from_wiki_link(s)
        if not node_token:
            logger.warning("resolve_domain_knowledge: invalid feishu wiki link, use as plain text: %s", s[:80])
            return s
        client = get_client()
        parts = await client.get_wiki_content(node_token)
        if parts:
            segments: list[str] = []
            for p in parts:
                if isinstance(p, TextPart):
                    segments.append(p.text)
                elif isinstance(p, ImagePart):
                    segments.append("[图片]")
            return "\n\n".join(segments) if segments else None
        logger.warning("resolve_domain_knowledge: feishu returned empty for %s", s[:80])
        return None
    except Exception as e:
        logger.warning("resolve_domain_knowledge: failed to fetch feishu %s: %s", s[:80], e)
        return None
