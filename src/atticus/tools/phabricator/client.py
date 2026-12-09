"""Phabricator Conduit API client.

Provides async methods to query Differential (code review) data:
- get_revision: Revision metadata (title, author, status)
- get_diff: Diff details (file list, diff ID)
- get_raw_diff: Raw diff content (unified diff format)
- get_comments: Inline and discussion comments

Optimizations:
- Connection pooling: shared httpx.AsyncClient per instance
- Retry with exponential backoff for transient failures
- TTL-based caching for revision/diff metadata
- Parallel API calls where possible
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any, Optional

import httpx

from atticus.infra.config import dynamic_settings
from atticus.tools.retry import TRANSIENT_EXCEPTIONS, with_retry

logger = logging.getLogger(__name__)

# -----------------------------------------------------------------------------
# TTL-based caching
# -----------------------------------------------------------------------------
_revision_cache: dict[str, tuple[float, str]] = {}
_CACHE_TTL = 300  # 5 minutes


def _cache_get(cache: dict[str, tuple[float, str]], key: str) -> Optional[str]:
    """Get value from cache if not expired."""
    if key in cache:
        expires, value = cache[key]
        if time.monotonic() < expires:
            return value
        del cache[key]
    return None


def _cache_set(cache: dict[str, tuple[float, str]], key: str, value: str) -> None:
    """Set value in cache with TTL."""
    cache[key] = (time.monotonic() + _CACHE_TTL, value)


# -----------------------------------------------------------------------------
# Config parsing
# -----------------------------------------------------------------------------
def _parse_instance() -> Optional[dict[str, str]]:
    """Parse phabricator_instance config. Returns None if not configured."""
    raw = getattr(dynamic_settings, "phabricator_instance", None)
    if not raw or not str(raw).strip():
        return None
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
        if isinstance(data, dict) and data.get("url") and data.get("token"):
            return data
        return None
    except (json.JSONDecodeError, TypeError):
        logger.warning("phabricator_instance: invalid JSON, skipping")
        return None


def _error_json(reason: str, detail: str = "") -> str:
    return json.dumps({"error": reason, "detail": detail}, ensure_ascii=False)


# -----------------------------------------------------------------------------
# Client
# -----------------------------------------------------------------------------
class PhabricatorClient:
    """Async Phabricator Conduit API client with connection pooling and retry."""

    def __init__(self, base_url: str, api_token: str, timeout: float = 30.0):
        self.base_url = base_url.rstrip("/")
        self.api_token = api_token
        self.timeout = timeout
        # Shared client with connection pooling
        self._client = httpx.AsyncClient(
            timeout=self.timeout,
            limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
        )

    async def close(self) -> None:
        """Close the underlying HTTP client."""
        await self._client.aclose()

    @with_retry(max_retries=2)
    async def _post(self, url: str, data: dict[str, Any]) -> httpx.Response:
        """POST request with automatic retry on transient failures."""
        return await self._client.post(url, data=data)

    async def _call(self, method: str, params: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        """Call Conduit API method with retry. Returns result dict or error dict."""
        url = f"{self.base_url}/api/{method}"
        data: dict[str, Any] = {"api.token": self.api_token}
        if params:
            data.update(params)

        try:
            r = await self._post(url, data)
            result = r.json()
        except TRANSIENT_EXCEPTIONS as e:
            return {"error": "connection_failed", "detail": str(e)}
        except httpx.TimeoutException:
            return {"error": "timeout", "detail": f"Request to {method} timed out"}
        except Exception as e:
            return {"error": "request_failed", "detail": str(e)}

        if result.get("error_code"):
            return {
                "error": result.get("error_code"),
                "detail": result.get("error_info", "Unknown error"),
            }
        return {"result": result.get("result", {})}

    def _parse_revision_id(self, revision_id: str) -> int:
        """Parse revision ID like 'D590487' or '590487' to integer."""
        return int(str(revision_id).lstrip("Dd"))

    async def _get_revision_phid(self, revision_id: str) -> tuple[Optional[str], Optional[str]]:
        """Get revision PHID and diffPHID. Returns (phid, diff_phid) or (None, error_json)."""
        numeric_id = self._parse_revision_id(revision_id)
        rev_resp = await self._call(
            "differential.revision.search",
            {"constraints[ids][0]": numeric_id},
        )

        if "error" in rev_resp:
            return None, _error_json(rev_resp["error"], rev_resp.get("detail", ""))

        rev_data = rev_resp.get("result", {}).get("data", [])
        if not rev_data:
            return None, _error_json("not_found", f"Revision D{numeric_id} not found")

        revision = rev_data[0]
        return revision.get("phid"), revision.get("fields", {}).get("diffPHID")

    async def get_revision(self, revision_id: str) -> str:
        """Get Revision metadata (title, author, status, summary).

        Args:
            revision_id: Revision ID like 'D590487' or '590487'

        Returns:
            JSON string with revision data or error
        """
        numeric_id = self._parse_revision_id(revision_id)
        cache_key = str(numeric_id)

        # Check cache
        cached = _cache_get(_revision_cache, cache_key)
        if cached is not None:
            return cached

        resp = await self._call(
            "differential.revision.search",
            {
                "constraints[ids][0]": numeric_id,
                "attachments[reviewers]": 1,
                "attachments[subscribers]": 1,
            },
        )

        if "error" in resp:
            return _error_json(resp["error"], resp.get("detail", ""))

        result = resp.get("result", {})
        data_list = result.get("data", [])
        if not data_list:
            return _error_json("not_found", f"Revision D{numeric_id} not found")

        revision = data_list[0]
        fields = revision.get("fields", {})
        attachments = revision.get("attachments", {})

        output = {
            "id": revision.get("id"),
            "phid": revision.get("phid"),
            "title": fields.get("title"),
            "status": fields.get("status", {}).get("name"),
            "authorPHID": fields.get("authorPHID"),
            "summary": fields.get("summary"),
            "uri": fields.get("uri"),
            "dateCreated": fields.get("dateCreated"),
            "dateModified": fields.get("dateModified"),
            "diffPHID": fields.get("diffPHID"),
            "repositoryPHID": fields.get("repositoryPHID"),
            "reviewers": attachments.get("reviewers", {}).get("reviewers", []),
        }
        result_json = json.dumps(output, ensure_ascii=False, indent=2)

        # Cache successful response
        _cache_set(_revision_cache, cache_key, result_json)
        return result_json

    async def get_diff(self, revision_id: str) -> str:
        """Get Diff details for a Revision (file list, diff ID).

        Args:
            revision_id: Revision ID like 'D590487' or '590487'

        Returns:
            JSON string with diff data (including diffID needed for get_raw_diff)
        """
        numeric_id = self._parse_revision_id(revision_id)

        # First get the revision to find diffPHID
        rev_resp = await self._call(
            "differential.revision.search",
            {"constraints[ids][0]": numeric_id},
        )

        if "error" in rev_resp:
            return _error_json(rev_resp["error"], rev_resp.get("detail", ""))

        rev_result = rev_resp.get("result", {})
        rev_data = rev_result.get("data", [])
        if not rev_data:
            return _error_json("not_found", f"Revision D{numeric_id} not found")

        diff_phid = rev_data[0].get("fields", {}).get("diffPHID")
        if not diff_phid:
            return _error_json("no_diff", "Revision has no associated diff")

        # Now get the diff details
        diff_resp = await self._call(
            "differential.diff.search",
            {
                "constraints[phids][0]": diff_phid,
                "attachments[commits]": 1,
            },
        )

        if "error" in diff_resp:
            return _error_json(diff_resp["error"], diff_resp.get("detail", ""))

        diff_result = diff_resp.get("result", {})
        diff_data = diff_result.get("data", [])
        if not diff_data:
            return _error_json("diff_not_found", f"Diff {diff_phid} not found")

        diff = diff_data[0]
        diff_fields = diff.get("fields", {})
        attachments = diff.get("attachments", {})

        output = {
            "diffID": diff.get("id"),
            "phid": diff.get("phid"),
            "revisionID": numeric_id,
            "authorPHID": diff_fields.get("authorPHID"),
            "repositoryPHID": diff_fields.get("repositoryPHID"),
            "refs": diff_fields.get("refs", []),
            "dateCreated": diff_fields.get("dateCreated"),
            "dateModified": diff_fields.get("dateModified"),
            "commits": attachments.get("commits", {}).get("commits", []),
        }
        return json.dumps(output, ensure_ascii=False, indent=2)

    async def get_raw_diff(self, diff_id: int) -> str:
        """Get raw diff content (unified diff format).

        Args:
            diff_id: Numeric diff ID (not the D number, get from get_diff result)

        Returns:
            Raw diff text or error JSON
        """
        resp = await self._call("differential.getrawdiff", {"diffID": diff_id})

        if "error" in resp:
            return _error_json(resp["error"], resp.get("detail", ""))

        result = resp.get("result")
        if isinstance(result, str):
            return result
        return _error_json("unexpected_response", "Expected string diff content")

    async def get_comments(self, revision_id: str) -> str:
        """Get comments (inline and discussion) for a Revision.

        Optimized with parallel API calls for inline and discussion comments.

        Args:
            revision_id: Revision ID like 'D590487' or '590487'

        Returns:
            JSON string with comments data
        """
        numeric_id = self._parse_revision_id(revision_id)

        # Step 1: Get revision PHID (required for subsequent calls)
        rev_resp = await self._call(
            "differential.revision.search",
            {"constraints[ids][0]": numeric_id},
        )

        if "error" in rev_resp:
            return _error_json(rev_resp["error"], rev_resp.get("detail", ""))

        rev_result = rev_resp.get("result", {})
        rev_data = rev_result.get("data", [])
        if not rev_data:
            return _error_json("not_found", f"Revision D{numeric_id} not found")

        revision_phid = rev_data[0].get("phid")

        # Step 2+3: Parallel fetch inline and discussion comments
        inline_task = self._call(
            "differential.inline.search",
            {"constraints[revisionPHIDs][0]": revision_phid},
        )
        discussion_task = self._call(
            "transaction.search",
            {
                "objectIdentifier": revision_phid,
                "constraints[types][0]": "comment",
            },
        )

        inline_resp, trans_resp = await asyncio.gather(inline_task, discussion_task)

        # Process inline comments
        inline_comments = []
        if "result" in inline_resp:
            inline_data = inline_resp.get("result", {}).get("data", [])
            for item in inline_data:
                fields = item.get("fields", {})
                inline_comments.append({
                    "id": item.get("id"),
                    "authorPHID": fields.get("authorPHID"),
                    "filePath": fields.get("path"),
                    "lineNumber": fields.get("line"),
                    "lineLength": fields.get("length"),
                    "content": fields.get("content", {}).get("raw", ""),
                    "isDone": fields.get("isDone"),
                    "dateCreated": fields.get("dateCreated"),
                })

        # Process discussion comments
        discussion_comments = []
        if "result" in trans_resp:
            trans_data = trans_resp.get("result", {}).get("data", [])
            for item in trans_data:
                fields = item.get("fields", {})
                comments = fields.get("comments", [])
                for comment in comments:
                    discussion_comments.append({
                        "id": item.get("id"),
                        "authorPHID": fields.get("authorPHID"),
                        "content": comment.get("content", {}).get("raw", ""),
                        "dateCreated": fields.get("dateCreated"),
                    })

        output = {
            "revisionID": numeric_id,
            "inlineComments": inline_comments,
            "discussionComments": discussion_comments,
        }
        return json.dumps(output, ensure_ascii=False, indent=2)


# -----------------------------------------------------------------------------
# Client factory
# -----------------------------------------------------------------------------
_client_instance: Optional[PhabricatorClient] = None


async def get_client() -> Optional[PhabricatorClient]:
    """Get PhabricatorClient singleton if configured, else None."""
    global _client_instance
    if _client_instance is not None:
        return _client_instance

    instance = _parse_instance()
    if not instance:
        return None

    _client_instance = PhabricatorClient(
        base_url=instance["url"],
        api_token=instance["token"],
    )
    return _client_instance
