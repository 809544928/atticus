"""Feishu MCP API client for wiki and document operations."""

import asyncio
import logging
import os
import time
from typing import Any, Optional

import httpx

from atticus.infra.config import dynamic_settings
from atticus.tools.feishu_mcp.blocks import (
    BlockParser,
    BLOCK_TYPE_IMAGE,
    BLOCK_TYPE_TABLE,
)

logger = logging.getLogger(__name__)

# Token refresh buffer: refresh 5 minutes before expiry
TOKEN_REFRESH_BUFFER_SECONDS = 300



class FeishuMCPClient:
    """HTTP client for Feishu API operations."""
    
    def __init__(
        self,
        app_id: Optional[str] = None,
        app_secret: Optional[str] = None,
        base_url: Optional[str] = None,
    ):
        # 支持 config 中心(小写 key) 与 Cursor mcp.json env(常用大写 FEISHU_APP_ID)
        self.app_id = (
            app_id
            or dynamic_settings.feishu_app_id
            or os.getenv("FEISHU_APP_ID")
        )
        self.app_secret = (
            app_secret
            or dynamic_settings.feishu_app_secret
            or os.getenv("FEISHU_APP_SECRET")
        )
        self.base_url = base_url or dynamic_settings.feishu_base_url
        self._access_token: Optional[str] = None
        self._token_expires_at: float = 0  # Unix timestamp when token expires
        self._client = httpx.AsyncClient(timeout=30.0)
        self._block_parser = BlockParser(self)

    async def close(self) -> None:
        """Close the HTTP client."""
        await self._client.aclose()

    # =========================================================================
    # Authentication
    # =========================================================================

    def _is_token_valid(self) -> bool:
        """Check if current token is still valid."""
        if not self._access_token:
            return False
        # Refresh if token expires within buffer time
        return time.time() < (self._token_expires_at - TOKEN_REFRESH_BUFFER_SECONDS)

    async def get_tenant_access_token(self) -> str:
        """Get tenant access token for API calls.
        
        Automatically refreshes token if expired or about to expire.
        Feishu tenant_access_token is valid for 2 hours (7200 seconds).
        """
        if self._is_token_valid():
            return self._access_token

        url = f"{self.base_url}/auth/v3/tenant_access_token/internal"
        response = await self._client.post(
            url,
            json={
                "app_id": self.app_id,
                "app_secret": self.app_secret,
            },
        )
        response.raise_for_status()
        data = response.json()
        
        if data.get("code") != 0:
            raise ValueError(f"Failed to get access token: {data.get('msg')}")
        
        self._access_token = data["tenant_access_token"]
        # expire is in seconds (typically 7200 = 2 hours)
        expire_seconds = data.get("expire", 7200)
        self._token_expires_at = time.time() + expire_seconds
        
        logger.debug(f"Got Feishu token (expires in {expire_seconds}s)")
        return self._access_token

    async def _request(
        self,
        method: str,
        endpoint: str,
        **kwargs,
    ) -> dict[str, Any]:
        """Make an authenticated request to Feishu API."""
        token = await self.get_tenant_access_token()
        headers = kwargs.pop("headers", {})
        headers["Authorization"] = f"Bearer {token}"
        
        url = f"{self.base_url}{endpoint}"
        response = await self._client.request(
            method, url, headers=headers, **kwargs
        )
        if not response.is_success:
            body_text = response.text[:500] if response.text else "(empty)"
            logger.warning(
                "Feishu API %s %s returned %s: %s",
                method, endpoint, response.status_code, body_text,
            )
            response.raise_for_status()
        return response.json()

    # =========================================================================
    # Wiki API
    # =========================================================================

    async def get_wiki_nodes(
        self,
        space_id: str,
        parent_node_token: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        """List nodes in a wiki space."""
        params = {}
        if parent_node_token:
            params["parent_node_token"] = parent_node_token
        
        data = await self._request(
            "GET",
            f"/wiki/v2/spaces/{space_id}/nodes",
            params=params if params else None,
        )
        
        if data.get("code") != 0:
            logger.error(f"Get wiki nodes failed: {data.get('msg')}")
            return []
        
        return data.get("data", {}).get("items", [])

    async def get_wiki_node_info(
        self,
        node_token: str,
    ) -> Optional[dict[str, Any]]:
        """Get information about a wiki node."""
        data = await self._request(
            "GET",
            f"/wiki/v2/spaces/get_node",
            params={"token": node_token},
        )
        
        if data.get("code") != 0:
            logger.error(f"Get wiki node info failed: {data.get('msg')}")
            return None
        
        return data.get("data", {}).get("node")

    async def get_space_id_from_node_token(
        self,
        node_token: str,
    ) -> Optional[str]:
        """Get space_id from a node_token.
        
        Args:
            node_token: The wiki node token
            
        Returns:
            The space_id if found, None otherwise
        """
        node_info = await self.get_wiki_node_info(node_token)
        if not node_info:
            return None
        
        # Feishu API returns space_id in the node info
        return node_info.get("space_id")

    async def search_wiki(
        self,
        space_id: str,
        query: str,
        parent_node_token: Optional[str] = None,
        limit: int = 20,
        recursive: bool = True,
    ) -> list[dict[str, Any]]:
        """Search wiki documents by keyword (recursively).
        
        Note: Feishu Wiki API doesn't have a native search endpoint,
        so this method recursively lists all nodes and filters by title locally.
        
        Args:
            space_id: Wiki space ID
            query: Search query string (case-insensitive)
            parent_node_token: Optional parent node to search within
            limit: Maximum number of results (default: 20)
            recursive: If True, search recursively in all subdirectories (default: True)
            
        Returns:
            List of matching documents with metadata
        """
        logger.debug(f"Searching wiki: space={space_id}, query='{query}', recursive={recursive}")
        
        # Recursively collect all nodes
        all_nodes = []
        
        async def collect_nodes(parent_token: Optional[str] = None):
            """Recursively collect all nodes from a parent."""
            nodes = await self.get_wiki_nodes(
                space_id=space_id,
                parent_node_token=parent_token,
            )
            
            for node in nodes:
                all_nodes.append(node)
                # If it's a folder and recursive mode is on, search its children
                if recursive and (node.get("has_child", False) or node.get("node_type") == "folder"):
                    await collect_nodes(node.get("node_token"))
        
        # Start collecting from the specified parent
        await collect_nodes(parent_node_token)
        
        # Filter nodes by query (case-insensitive search in title)
        query_lower = query.lower()
        matching_nodes = [
            node for node in all_nodes
            if query_lower in node.get("title", "").lower()
        ]
        
        # Limit results
        results = matching_nodes[:limit]
        
        logger.debug(
            f"Found {len(results)} matching documents "
            f"(filtered from {len(all_nodes)} total, recursive={recursive})"
        )
        
        return results

    # =========================================================================
    # Document API
    # =========================================================================

    async def get_docx_content(
        self,
        document_id: str,
    ) -> Optional[str]:
        """Get plain text content (legacy method)."""
        try:
            data = await self._request(
                "GET",
                f"/docx/v1/documents/{document_id}/raw_content",
            )
        except httpx.HTTPStatusError as e:
            status = e.response.status_code
            logger.error(
                f"Get docx content failed (status={status}, doc={document_id}): {e!r}"
            )
            return None
        except httpx.RequestError as e:
            logger.error(f"Get docx content request failed (doc={document_id}): {e}")
            return None
        
        if data.get("code") != 0:
            logger.error(f"Get docx content failed: {data.get('msg')}")
            return None
        
        return data.get("data", {}).get("content")

    async def get_docx_blocks(
        self,
        document_id: str,
        page_size: int = 500,
    ) -> list[dict[str, Any]]:
        """Get all blocks from a document using Blocks API.
        
        This returns the full document structure including tables, images, etc.
        """
        logger.debug(f"Fetching document blocks: {document_id}")
        
        all_blocks = []
        page_token = None
        page_count = 0
        
        while True:
            params = {"page_size": page_size}
            if page_token:
                params["page_token"] = page_token
            
            try:
                data = await self._request(
                    "GET",
                    f"/docx/v1/documents/{document_id}/blocks",
                    params=params,
                )
            except httpx.HTTPStatusError as e:
                status = e.response.status_code
                logger.error(
                    f"Get docx blocks failed (status={status}, doc={document_id}, "
                    f"page={page_count + 1}): {e!r}"
                )
                # Common causes: non-docx document type or permission issues.
                break
            except httpx.RequestError as e:
                logger.error(
                    f"Get docx blocks request failed (doc={document_id}, "
                    f"page={page_count + 1}): {e!r}"
                )
                break
            
            if data.get("code") != 0:
                logger.error(f"❌ Get docx blocks failed: {data.get('msg')}")
                break
            
            items = data.get("data", {}).get("items", [])
            all_blocks.extend(items)
            page_count += 1
            
            if not data.get("data", {}).get("has_more", False):
                break
            page_token = data.get("data", {}).get("page_token")
        
        # Count block types for logging
        block_types: dict[int, int] = {}
        for block in all_blocks:
            bt = block.get("block_type", 0)
            block_types[bt] = block_types.get(bt, 0) + 1
        
        image_count = block_types.get(BLOCK_TYPE_IMAGE, 0)
        table_count = block_types.get(BLOCK_TYPE_TABLE, 0)
        
        logger.debug(f"Fetched {len(all_blocks)} blocks ({image_count} images, {table_count} tables)")
        
        return all_blocks

    # =========================================================================
    # Image Processing
    # =========================================================================

    async def _get_image_bytes(
        self, file_token: str
    ) -> tuple[Optional[bytes], Optional[str]]:
        """Get image bytes: try direct download, then batch_get_tmp_download_url on 400.
        Returns (content, content_type) or (None, None). Logs 403 at debug, 400 body at debug.
        """
        token = await self.get_tenant_access_token()
        url = f"{self.base_url}/drive/v1/medias/{file_token}/download"
        response = await self._client.get(
            url,
            headers={"Authorization": f"Bearer {token}"},
            follow_redirects=True,
        )

        if response.status_code == 403:
            logger.debug(
                "No permission to download image %s (403). Response: %s",
                file_token,
                response.text[:500] if response.text else response.status_code,
            )
            return None, None

        if response.status_code == 400:
            logger.debug(
                "Direct download 400 for image %s, trying batch_get_tmp_download_url. Response: %s",
                file_token,
                response.text[:500] if response.text else "",
            )
            # Fallback: get temporary download URL
            tmp_url_endpoint = f"{self.base_url}/drive/v1/medias/batch_get_tmp_download_url"
            tmp_resp = await self._client.get(
                tmp_url_endpoint,
                params={"file_tokens": file_token},
                headers={"Authorization": f"Bearer {token}"},
            )
            if tmp_resp.status_code != 200:
                logger.debug(
                    "batch_get_tmp_download_url failed for %s: %s %s",
                    file_token,
                    tmp_resp.status_code,
                    tmp_resp.text[:500] if tmp_resp.text else "",
                )
                return None, None
            data = tmp_resp.json()
            if data.get("code") != 0:
                logger.debug(
                    "batch_get_tmp_download_url code=%s for %s: %s",
                    data.get("code"),
                    file_token,
                    data.get("msg", ""),
                )
                return None, None
            tmp_infos = (data.get("data") or {}).get("tmp_download_urls") or []
            tmp_info = next((t for t in tmp_infos if t.get("file_token") == file_token), None)
            if not tmp_info:
                logger.debug("No tmp_download_url for file_token %s in response", file_token)
                return None, None
            tmp_download_url = tmp_info.get("tmp_download_url")
            if not tmp_download_url:
                logger.debug("Empty tmp_download_url for file_token %s", file_token)
                return None, None
            # Fetch file from temporary URL (no auth needed)
            file_resp = await self._client.get(tmp_download_url, follow_redirects=True)
            file_resp.raise_for_status()
            content_type = file_resp.headers.get("content-type", "image/png")
            return file_resp.content, content_type

        response.raise_for_status()
        content_type = response.headers.get("content-type", "image/png")
        return response.content, content_type

    async def download_image(
        self,
        file_token: str,
    ) -> tuple[Optional[bytes], str]:
        """Download an image from Feishu and return raw bytes.

        Args:
            file_token: The image file token

        Returns:
            Tuple of (raw_bytes, format). Returns (None, "") on failure.
        """
        try:
            logger.debug(f"Downloading image: {file_token}")

            content, content_type = await self._get_image_bytes(file_token)
            if content is None:
                return None, ""

            ext = (content_type or "image/png").split("/")[-1].split(";")[0]
            if ext not in ["png", "jpg", "jpeg", "gif", "webp"]:
                ext = "png"

            size_kb = len(content) / 1024
            logger.debug(f"Downloaded image: {size_kb:.1f} KB, format: {ext}")

            return content, ext

        except httpx.HTTPStatusError as e:
            logger.debug(
                "Failed to download image %s: %s. Response: %s",
                file_token,
                e,
                e.response.text[:500] if e.response.text else "",
            )
            logger.error(f"Failed to download image {file_token}: {e}")
            return None, ""
        except Exception as e:
            logger.error(f"Failed to download image {file_token}: {e}")
            return None, ""

    # =========================================================================
    # High-level API
    # =========================================================================

    _DOCX_OBJ_TYPES = {"docx", "doc"}

    async def get_wiki_content(
        self,
        node_token: str,
        use_blocks_api: bool = True,
        download_images: bool = False,
    ) -> Optional[list]:
        """Get wiki content as a list of content parts.

        Args:
            node_token: Wiki node token
            use_blocks_api: If True, use Blocks API for rich content
            download_images: If True, download images and return as ImagePart

        Returns:
            List of ContentPart (TextPart | ImagePart), or None on failure.
        """
        from atticus.tools.feishu_mcp.blocks import TextPart

        node_info = await self.get_wiki_node_info(node_token)
        if not node_info:
            return None

        obj_token = node_info.get("obj_token")
        if not obj_token:
            logger.error(f"No obj_token found for node {node_token}")
            return None

        obj_type = (node_info.get("obj_type") or "").lower()
        if obj_type and obj_type not in self._DOCX_OBJ_TYPES:
            logger.info(
                "Node %s is type '%s' (not docx), skipping docx API",
                node_token, obj_type,
            )
            return [TextPart(
                text=f"(此文档类型为 {obj_type}，暂不支持读取。仅支持 docx 类型文档。)"
            )]

        if use_blocks_api:
            try:
                blocks = await self.get_docx_blocks(obj_token)
            except Exception as e:
                logger.warning(f"Blocks API failed for {obj_token}: {e}")
                blocks = []
            if blocks:
                return await self._block_parser.parse_blocks_to_markdown(
                    blocks,
                    download_images=download_images,
                )
            logger.warning("Blocks API failed, falling back to raw_content")

        raw = await self.get_docx_content(obj_token)
        if raw is not None:
            return [TextPart(text=raw)]
        return None

    # =========================================================================
    # Document Write API
    # =========================================================================

    BLOCK_TYPE_TABLE = 31
    BLOCK_TYPE_TABLE_CELL = 32

    async def create_document(
        self,
        title: str,
        folder_token: Optional[str] = None,
    ) -> tuple[str, str]:
        """Create a new empty docx document.

        Args:
            title: Document title (plain text, 1-800 chars).
            folder_token: Optional folder token to place the doc in.

        Returns:
            (document_id, url)
        """
        body: dict[str, Any] = {"title": title}
        if folder_token:
            body["folder_token"] = folder_token

        data = await self._request("POST", "/docx/v1/documents", json=body)
        if data.get("code") != 0:
            raise RuntimeError(f"Create document failed: [{data.get('code')}] {data.get('msg')}")

        doc = data.get("data", {}).get("document", {})
        doc_id = doc.get("document_id", "")
        url = f"{dynamic_settings.feishu_tenant_domain.rstrip('/')}/docx/{doc_id}"
        logger.info("Created document: doc_id=%s, url=%s", doc_id, url)
        return doc_id, url

    async def convert_markdown_to_blocks(
        self,
        markdown: str,
    ) -> tuple[list[dict[str, Any]], list[str]]:
        """Convert Markdown content to Feishu document blocks.

        Uses the official ``/docx/v1/documents/blocks/convert`` API.

        Args:
            markdown: Markdown text to convert.

        Returns:
            (blocks, first_level_block_ids)
        """
        data = await self._request(
            "POST",
            "/docx/v1/documents/blocks/convert",
            json={"content_type": "markdown", "content": markdown},
        )
        if data.get("code") != 0:
            raise RuntimeError(
                f"Convert markdown failed: [{data.get('code')}] {data.get('msg')}"
            )

        result = data.get("data", {})
        blocks = result.get("blocks") or []
        first_ids = result.get("first_level_block_ids") or []
        return blocks, first_ids

    async def insert_blocks(
        self,
        document_id: str,
        blocks: list[dict[str, Any]],
        first_level_block_ids: Optional[list[str]] = None,
    ) -> int:
        """Insert converted blocks into a document (root block).

        - Normal blocks: batched via ``/children`` API.
        - Table blocks: via ``/descendant`` API (supports nested structures).

        Args:
            document_id: Target document ID (also used as root block_id).
            blocks: Block list returned by :meth:`convert_markdown_to_blocks`.
            first_level_block_ids: Ordered first-level block IDs.

        Returns:
            Number of blocks successfully inserted.
        """
        block_map = {b["block_id"]: b for b in blocks if "block_id" in b}

        if first_level_block_ids:
            ordered = [block_map[bid] for bid in first_level_block_ids if bid in block_map]
        else:
            ordered = list(blocks)

        total_inserted = 0
        current_index = 0

        # 把连续的非表格块攒成一批，遇到表格块则先 flush 普通批次再单独处理
        normal_buf: list[dict[str, Any]] = []

        async def flush_normal() -> int:
            nonlocal current_index
            if not normal_buf:
                return 0
            count = await self._insert_children_batched(
                document_id, list(normal_buf), current_index,
            )
            current_index += len(normal_buf)
            normal_buf.clear()
            return count

        for b in ordered:
            if b.get("block_type") == self.BLOCK_TYPE_TABLE_CELL:
                continue
            if b.get("block_type") == self.BLOCK_TYPE_TABLE:
                total_inserted += await flush_normal()
                await asyncio.sleep(0.35)
                count = await self._insert_table_via_descendant(
                    document_id, b, block_map, current_index,
                )
                total_inserted += count
                if count > 0:
                    current_index += 1
            else:
                b.pop("children", None)
                normal_buf.append(b)

        total_inserted += await flush_normal()
        logger.info("Inserted %d blocks into document %s", total_inserted, document_id)
        return total_inserted

    async def _insert_children_batched(
        self,
        document_id: str,
        blocks: list[dict[str, Any]],
        start_index: int,
    ) -> int:
        """Insert normal (non-table) blocks via /children in batches of 20."""
        BATCH_SIZE = 20
        total = 0
        idx = start_index
        for i in range(0, len(blocks), BATCH_SIZE):
            if i > 0:
                await asyncio.sleep(0.35)
            batch = blocks[i : i + BATCH_SIZE]
            try:
                data = await self._request(
                    "POST",
                    f"/docx/v1/documents/{document_id}/blocks/{document_id}/children",
                    json={"children": batch, "index": idx},
                )
            except Exception as exc:
                logger.warning(
                    "Insert children batch HTTP error (index=%d, count=%d): %s, skipping batch",
                    idx, len(batch), exc,
                )
                idx += len(batch)
                continue
            if data.get("code") != 0:
                logger.warning(
                    "Insert children batch failed: [%s] %s, skipping batch",
                    data.get("code"), data.get("msg"),
                )
                idx += len(batch)
                continue
            inserted = data.get("data", {}).get("children") or []
            total += len(inserted)
            idx += len(batch)
        return total

    async def _insert_table_via_descendant(
        self,
        document_id: str,
        table_block: dict[str, Any],
        block_map: dict[str, dict[str, Any]],
        index: int,
    ) -> int:
        """Insert a table block with cell content via /descendant API.

        The /descendant endpoint accepts a flat list of all blocks
        (table + cells + cell children) with parent-child relationships,
        allowing creation of nested structures in one call.
        """
        table_id = table_block.get("block_id", "")
        def _clean_for_descendant(blk_dict: dict[str, Any]) -> dict[str, Any]:
            """Prepare a block for /descendant API per official spec."""
            cleaned = dict(blk_dict)
            cleaned.pop("parent_id", None)
            if "children" not in cleaned:
                cleaned["children"] = []
            bt = cleaned.get("block_type")
            if bt == self.BLOCK_TYPE_TABLE:
                tbl = cleaned.get("table")
                if isinstance(tbl, dict):
                    tbl = dict(tbl)
                    tbl.pop("cells", None)
                    tbl.pop("merge_info", None)
                    prop = tbl.get("property")
                    if isinstance(prop, dict):
                        prop = dict(prop)
                        prop.pop("merge_info", None)
                        tbl["property"] = prop
                    cleaned["table"] = tbl
            elif bt == self.BLOCK_TYPE_TABLE_CELL:
                cleaned["table_cell"] = {}
            return cleaned

        def collect_descendants(bid: str) -> list[dict[str, Any]]:
            """Recursively collect all descendant blocks."""
            result: list[dict[str, Any]] = []
            blk = block_map.get(bid)
            if not blk:
                return result
            child_ids = blk.get("children") or []
            for cid in child_ids:
                child = block_map.get(cid)
                if not child:
                    continue
                result.append(_clean_for_descendant(child))
                result.extend(collect_descendants(cid))
            return result

        descendants = collect_descendants(table_id)
        all_blocks = [_clean_for_descendant(table_block)] + descendants

        payload = {
            "children_id": [table_id],
            "descendants": all_blocks,
            "index": index,
        }
        import json as _json
        logger.debug(
            "descendant payload (table_id=%s, %d descendants): %s",
            table_id, len(descendants),
            _json.dumps(payload, ensure_ascii=False, default=str)[:3000],
        )

        max_retries = 2
        for attempt in range(max_retries + 1):
            try:
                data = await self._request(
                    "POST",
                    f"/docx/v1/documents/{document_id}/blocks/{document_id}/descendant",
                    json=payload,
                )
            except Exception as exc:
                if attempt < max_retries and "500" in str(exc):
                    logger.info("Insert table: 500 error, retrying (%d/%d)", attempt + 1, max_retries)
                    await asyncio.sleep(1)
                    continue
                logger.warning(
                    "Insert table via descendant HTTP error: %s, skipping table",
                    exc,
                )
                return 0
            if data.get("code") != 0:
                logger.warning(
                    "Insert table via descendant failed: [%s] %s, skipping table",
                    data.get("code"), data.get("msg"),
                )
                return 0
            return 1
        return 0

    async def move_doc_to_wiki(
        self,
        space_id: str,
        parent_node_token: str,
        document_id: str,
    ) -> Optional[str]:
        """Move a cloud document into a Wiki space under a parent node.

        This is an async operation on Feishu's side. If the response
        contains ``wiki_token`` directly we return it; otherwise we
        return ``None`` (caller can still use the docx URL).

        Args:
            space_id: Wiki space ID.
            parent_node_token: Parent node token in the wiki tree.
            document_id: The docx document_id to move.

        Returns:
            wiki_token if available, else None.
        """
        data = await self._request(
            "POST",
            f"/wiki/v2/spaces/{space_id}/nodes/move_docs_to_wiki",
            json={
                "parent_wiki_token": parent_node_token,
                "obj_type": "docx",
                "obj_token": document_id,
            },
        )
        if data.get("code") != 0:
            raise RuntimeError(
                f"Move doc to wiki failed: [{data.get('code')}] {data.get('msg')}"
            )

        wiki_token = (data.get("data") or {}).get("wiki_token")
        if wiki_token:
            logger.info(
                "Moved doc %s to wiki: space=%s, parent=%s, wiki_token=%s",
                document_id, space_id, parent_node_token, wiki_token,
            )
            return wiki_token

        # Async move: response carries only task_id — poll until the moved node
        # (with its wiki_token) appears, else caller loses the wiki link and
        # falls back to the raw docx URL.
        task_id = (data.get("data") or {}).get("task_id")
        if not task_id:
            logger.warning(
                "Move doc %s to wiki returned neither wiki_token nor task_id", document_id
            )
            return None
        logger.info(
            "Move doc %s to wiki is async: task_id=%s — polling", document_id, task_id
        )
        return await self._poll_move_task(task_id, document_id)

    async def _poll_move_task(
        self, task_id: str, document_id: str, *, attempts: int = 6, interval: float = 1.0
    ) -> Optional[str]:
        """Poll move_docs_to_wiki task result for the moved node's wiki_token."""
        for i in range(attempts):
            await asyncio.sleep(interval)
            try:
                res = await self._request(
                    "GET", f"/wiki/v2/tasks/{task_id}", params={"task_type": "move"}
                )
            except Exception:  # noqa: BLE001 — poll failure just yields no token
                logger.warning(
                    "Poll move task %s failed (attempt %s)", task_id, i + 1, exc_info=True
                )
                continue
            if res.get("code") != 0:
                continue
            move_result = ((res.get("data") or {}).get("task") or {}).get("move_result") or []
            for item in move_result:
                node = item.get("node") or {}
                token = node.get("wiki_token") or node.get("node_token")
                if node.get("obj_token") == document_id and token:
                    logger.info("Move task %s done: wiki_token=%s", task_id, token)
                    return token
        logger.warning(
            "Move task %s did not yield wiki_token after %s attempts", task_id, attempts
        )
        return None

    async def create_wiki_document(
        self,
        parent_node_token: str,
        title: str,
        markdown_content: str,
    ) -> dict[str, str]:
        """High-level: create a document with Markdown content under a Wiki node.

        Orchestrates the full pipeline:
        1. Create an empty docx document
        2. Convert Markdown → blocks
        3. Insert blocks into the document
        4. Resolve space_id from parent node
        5. Move the document into the Wiki tree

        Args:
            parent_node_token: Wiki parent node token (the target directory).
            title: Document title.
            markdown_content: Full Markdown content to write.

        Returns:
            Dict with keys: document_id, url, wiki_token (may be None),
            blocks_inserted.
        """
        doc_id, doc_url = await self.create_document(title)

        blocks, first_ids = await self.convert_markdown_to_blocks(markdown_content)
        blocks_inserted = await self.insert_blocks(doc_id, blocks, first_ids)

        space_id = await self.get_space_id_from_node_token(parent_node_token)
        if not space_id:
            raise RuntimeError(
                f"Cannot resolve space_id from parent node {parent_node_token}"
            )

        wiki_token = await self.move_doc_to_wiki(space_id, parent_node_token, doc_id)

        wiki_url = (
            f"{dynamic_settings.feishu_tenant_domain.rstrip('/')}/wiki/{wiki_token}"
            if wiki_token else doc_url
        )

        return {
            "document_id": doc_id,
            "url": wiki_url,
            "wiki_token": wiki_token or "",
            "blocks_inserted": str(blocks_inserted),
        }
