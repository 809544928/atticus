"""GitLab API client for Code Analysis subagent.

Resolves instance from project URL, then calls GitLab REST API (files, tree, search, MR, commits).
Fallback: clone repo and run ripgrep locally (gitlab_clone_and_grep).

Optimizations:
- Connection pooling: shared httpx.AsyncClient per instance
- Retry with exponential backoff for transient failures
"""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import tempfile
from typing import Any, Optional
from urllib.parse import quote, urlparse

import httpx

from atticus.infra.config import dynamic_settings
from atticus.tools.retry import TRANSIENT_EXCEPTIONS, with_retry

logger = logging.getLogger(__name__)

# -----------------------------------------------------------------------------
# Config parsing
# -----------------------------------------------------------------------------
def _parse_instances() -> list[dict[str, str]]:
    raw = getattr(dynamic_settings, "gitlab_instances", None)
    if not raw or not str(raw).strip():
        return []
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
        return list(data) if isinstance(data, list) else []
    except (json.JSONDecodeError, TypeError):
        logger.warning("gitlab_instances: invalid JSON, skipping")
        return []


def _normalize_base_url(url: str) -> str:
    return url.rstrip("/")


def resolve_instance_and_project(project_url: str) -> tuple[dict[str, str], str]:
    """From full project URL (e.g. https://gitlab.com/group/repo), return (instance_config, project_path).

    project_path is the path used as project ID in API (e.g. group/repo or group%2Fsubgroup%2Frepo for encoding).
    """
    parsed = urlparse(project_url)
    origin = f"{parsed.scheme or 'https'}://{parsed.netloc}".rstrip("/")
    path = (parsed.path or "").strip().lstrip("/")
    if not path:
        raise ValueError("无效的项目地址")
    # path may be "group/repo" or "group/subgroup/repo"
    instances = _parse_instances()
    for inst in instances:
        base = _normalize_base_url(inst.get("url") or "")
        token = inst.get("private_token") or inst.get("token") or ""
        if not base or not token:
            continue
        if origin == base or origin.rstrip("/") == base:
            return inst, path
    raise ValueError("该 GitLab 地址未配置，无法访问")


def _error_json(reason: str, detail: str = "") -> str:
    return json.dumps({"error": reason, "detail": detail}, ensure_ascii=False)


# -----------------------------------------------------------------------------
# Client
# -----------------------------------------------------------------------------
class GitLabClient:
    """Async GitLab API client with connection pooling and retry."""

    def __init__(self, base_url: str, private_token: str, timeout: float = 30.0):
        self.base_url = _normalize_base_url(base_url)
        self.private_token = private_token
        self.timeout = timeout
        self._headers = {"PRIVATE-TOKEN": private_token, "Accept": "application/json"}
        # Shared client with connection pooling
        self._client = httpx.AsyncClient(
            timeout=self.timeout,
            limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
        )

    async def close(self) -> None:
        """Close the underlying HTTP client."""
        await self._client.aclose()

    def _url(self, path: str) -> str:
        path = path.lstrip("/")
        return f"{self.base_url}/api/v4/{path}"

    def _project_id_encoded(self, project_path: str) -> str:
        return quote(project_path, safe="")

    @with_retry(max_retries=2)
    async def _get(self, url: str, headers: Optional[dict] = None, params: Optional[dict] = None) -> httpx.Response:
        """Execute GET request with automatic retry on transient failures."""
        req_headers = headers if headers else self._headers
        return await self._client.get(url, headers=req_headers, params=params)

    async def get_file(self, project_path: str, file_path: str, ref: str = "main") -> str:
        """Get raw file content. Returns text or error message."""
        project_id = self._project_id_encoded(project_path)
        file_encoded = quote(file_path, safe="")
        url = self._url(f"projects/{project_id}/repository/files/{file_encoded}/raw?ref={quote(ref, safe='')}")
        try:
            r = await self._get(url, headers={**self._headers, "Accept": "text/plain"})
            if r.status_code != 200:
                return _error_json(f"HTTP {r.status_code}", r.text[:500])
            return r.text
        except TRANSIENT_EXCEPTIONS as e:
            return _error_json("connection_failed", str(e))

    async def list_dir(self, project_path: str, path: str = "", ref: str = "main") -> str:
        """List repository tree (files and dirs). Returns JSON string."""
        project_id = self._project_id_encoded(project_path)
        params: dict[str, Any] = {"ref": ref, "per_page": 100}
        if path:
            params["path"] = path
        url = self._url(f"projects/{project_id}/repository/tree")
        try:
            r = await self._get(url, params=params)
            if r.status_code != 200:
                return _error_json(f"HTTP {r.status_code}", r.text[:500])
            data = r.json()
            return json.dumps(data, ensure_ascii=False, indent=2)
        except TRANSIENT_EXCEPTIONS as e:
            return _error_json("connection_failed", str(e))

    async def search_code(self, project_path: str, query: str, ref: Optional[str] = None) -> str:
        """Search code in project (scope=blobs). Returns JSON string."""
        project_id = self._project_id_encoded(project_path)
        params: dict[str, Any] = {"scope": "blobs", "search": query, "per_page": 50}
        if ref:
            params["ref"] = ref
        url = self._url(f"projects/{project_id}/search")
        try:
            r = await self._get(url, params=params)
            if r.status_code != 200:
                return _error_json(f"HTTP {r.status_code}", r.text[:500])
            data = r.json()
            items = data if isinstance(data, list) else []
            return json.dumps(items[:30], ensure_ascii=False, indent=2)
        except TRANSIENT_EXCEPTIONS as e:
            return _error_json("connection_failed", str(e))

    async def list_merge_requests(
        self, project_path: str, state: str = "opened", per_page: int = 20
    ) -> str:
        """List merge requests. state: opened|closed|merged|all."""
        project_id = self._project_id_encoded(project_path)
        url = self._url(f"projects/{project_id}/merge_requests")
        params = {"state": state, "per_page": per_page}
        try:
            r = await self._get(url, params=params)
            if r.status_code != 200:
                return _error_json(f"HTTP {r.status_code}", r.text[:500])
            return json.dumps(r.json(), ensure_ascii=False, indent=2)
        except TRANSIENT_EXCEPTIONS as e:
            return _error_json("connection_failed", str(e))

    async def get_merge_request(self, project_path: str, mr_iid: int) -> str:
        """Get single MR by IID."""
        project_id = self._project_id_encoded(project_path)
        url = self._url(f"projects/{project_id}/merge_requests/{mr_iid}")
        try:
            r = await self._get(url)
            if r.status_code != 200:
                return _error_json(f"HTTP {r.status_code}", r.text[:500])
            return json.dumps(r.json(), ensure_ascii=False, indent=2)
        except TRANSIENT_EXCEPTIONS as e:
            return _error_json("connection_failed", str(e))

    async def list_mr_commits(self, project_path: str, mr_iid: int) -> str:
        """List commits in a merge request."""
        project_id = self._project_id_encoded(project_path)
        url = self._url(f"projects/{project_id}/merge_requests/{mr_iid}/commits")
        try:
            r = await self._get(url, params={"per_page": 100})
            if r.status_code != 200:
                return _error_json(f"HTTP {r.status_code}", r.text[:500])
            return json.dumps(r.json(), ensure_ascii=False, indent=2)
        except TRANSIENT_EXCEPTIONS as e:
            return _error_json("connection_failed", str(e))

    async def list_commits(
        self,
        project_path: str,
        ref_name: Optional[str] = None,
        path: Optional[str] = None,
        per_page: int = 30,
    ) -> str:
        """List repository commits. ref_name defaults to default branch."""
        project_id = self._project_id_encoded(project_path)
        url = self._url(f"projects/{project_id}/repository/commits")
        params: dict[str, Any] = {"per_page": per_page}
        if ref_name:
            params["ref_name"] = ref_name
        if path:
            params["path"] = path
        try:
            r = await self._get(url, params=params)
            if r.status_code != 200:
                return _error_json(f"HTTP {r.status_code}", r.text[:500])
            return json.dumps(r.json(), ensure_ascii=False, indent=2)
        except TRANSIENT_EXCEPTIONS as e:
            return _error_json("connection_failed", str(e))

    async def get_commit(self, project_path: str, sha: str) -> str:
        """Get single commit with diff stats."""
        project_id = self._project_id_encoded(project_path)
        url = self._url(f"projects/{project_id}/repository/commits/{quote(sha, safe='')}")
        try:
            r = await self._get(url)
            if r.status_code != 200:
                return _error_json(f"HTTP {r.status_code}", r.text[:500])
            return json.dumps(r.json(), ensure_ascii=False, indent=2)
        except TRANSIENT_EXCEPTIONS as e:
            return _error_json("connection_failed", str(e))

    async def compare(
        self,
        project_path: str,
        from_ref: str,
        to_ref: str,
        straight: bool = False,
        max_commits: int = 50,
    ) -> str:
        """Compare two branches/tags/commits. Returns JSON with commits, changed file paths and web_url."""
        project_id = self._project_id_encoded(project_path)
        url = self._url(f"projects/{project_id}/repository/compare")
        params: dict[str, Any] = {
            "from": from_ref,
            "to": to_ref,
            "straight": str(straight).lower(),
        }
        try:
            r = await self._get(url, params=params)
            if r.status_code != 200:
                return _error_json(f"HTTP {r.status_code}", r.text[:500])
            data = r.json()
            commits = data.get("commits") or []
            diffs = data.get("diffs") or []
            truncated = len(commits) > max_commits
            result: dict[str, Any] = {
                "web_url": data.get("web_url", ""),
                "compare_timeout": data.get("compare_timeout", False),
                "commit_count": len(commits),
                "commits_truncated": truncated,
                "commits": [
                    {"short_id": c.get("short_id"), "title": c.get("title")}
                    for c in commits[:max_commits]
                ],
                "changed_files_count": len(diffs),
                "changed_files": [d.get("new_path") for d in diffs],
            }
            return json.dumps(result, ensure_ascii=False, indent=2)
        except TRANSIENT_EXCEPTIONS as e:
            return _error_json("connection_failed", str(e))


# -----------------------------------------------------------------------------
# Clone and grep fallback
# -----------------------------------------------------------------------------
def _build_clone_url(base_url: str, token: str, project_path: str) -> str:
    """Build HTTPS clone URL without embedding credentials."""
    base = _normalize_base_url(base_url)
    parsed = urlparse(base)
    netloc = parsed.netloc or parsed.path
    return f"{parsed.scheme or 'https'}://{netloc}/{project_path}.git"


async def clone_and_grep(
    project_url: str,
    ref: str,
    pattern: str,
    path_prefix: Optional[str] = None,
    max_results: int = 200,
    clone_timeout: float = 120.0,
) -> str:
    """Fallback: clone repo (shallow) to temp dir, run ripgrep, return matches, then cleanup.

    Use when GitLab Search API is unavailable or pattern needs regex. Slower for large repos.
    """
    try:
        inst, project_path = resolve_instance_and_project(project_url)
    except ValueError:
        return _error_json("无法访问该仓库", "该 GitLab 地址未配置")

    base_url = _normalize_base_url(inst.get("url") or "")
    token = inst.get("private_token") or inst.get("token") or ""
    clone_url = _build_clone_url(base_url, token, project_path)

    tmpdir = tempfile.mkdtemp(prefix="atticus_gitlab_clone_")
    try:
        # Shallow clone in thread to avoid blocking
        def _clone() -> None:
            header = f"PRIVATE-TOKEN: {token}" if token else ""
            cmd = [
                "git",
            ]
            if header:
                cmd.extend(["-c", f"http.extraHeader={header}"])
            cmd.extend(
                [
                    "clone",
                    "--depth",
                    "1",
                    "--single-branch",
                    "--branch",
                    ref,
                    clone_url,
                    tmpdir,
                ]
            )
            proc = __import__("subprocess").run(
                cmd,
                capture_output=True,
                text=True,
                timeout=int(clone_timeout),
                cwd=None,
            )
            if proc.returncode != 0:
                err = (proc.stderr or proc.stdout or "").strip()[:500]
                if token:
                    err = err.replace(token, "***")
                raise RuntimeError(f"git clone failed: {err}")

        await asyncio.to_thread(_clone)

        search_dir = tmpdir
        if path_prefix:
            search_dir = __import__("os").path.join(tmpdir, path_prefix.lstrip("/"))
            if not __import__("os").path.isdir(search_dir):
                return _error_json("path_prefix not found", f"Dir {path_prefix!r} does not exist in repo")

        # Prefer ripgrep (rg), fallback to grep -r
        try:
            proc = await asyncio.create_subprocess_exec(
                "rg",
                "-n",
                "-C", "1",
                "--max-count", str(max_results),
                "--no-heading",
                "--color", "never",
                pattern,
                search_dir,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=search_dir,
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=60.0)
        except FileNotFoundError:
            # Fallback: grep -r -n (run inside search_dir)
            proc = await asyncio.create_subprocess_exec(
                "grep",
                "-r",
                "-n",
                "-E",
                pattern,
                ".",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=search_dir,
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=60.0)
            if proc.returncode not in (0, 1):  # 1 = no match
                return _error_json("grep failed", (stderr or stdout).decode(errors="replace")[:500])
            # Trim to max_results lines
            lines = (stdout.decode(errors="replace") or "").strip().split("\n")
            stdout = "\n".join(lines[:max_results]).encode()

        if proc.returncode not in (0, 1):
            return _error_json("rg failed", (stderr or stdout).decode(errors="replace")[:500])

        text = (stdout.decode(errors="replace") or "").strip()
        # Make paths repo-relative: strip tmpdir prefix
        prefix_to_strip = (tmpdir + "/").replace("\\", "/")
        text = "\n".join(
            line.replace(prefix_to_strip, "", 1).lstrip("/") if prefix_to_strip in line else line
            for line in text.split("\n")
        )
        return text or json.dumps({"message": "No matches", "pattern": pattern}, ensure_ascii=False)
    except asyncio.TimeoutError:
        return _error_json("timeout", "Clone or grep exceeded timeout")
    except RuntimeError as e:
        return _error_json("clone_failed", str(e))
    except Exception as e:
        logger.exception("clone_and_grep")
        return _error_json("clone_and_grep", str(e))
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


# -----------------------------------------------------------------------------
# Client factory with caching
# -----------------------------------------------------------------------------
_client_cache: dict[str, GitLabClient] = {}


async def get_client_for_project_url(project_url: str) -> tuple[GitLabClient, str]:
    """Resolve instance and return (GitLabClient, project_path).

    Caches clients per base URL to reuse connections.
    """
    inst, project_path = resolve_instance_and_project(project_url)
    base_url = _normalize_base_url(inst.get("url") or "")
    token = inst.get("private_token") or inst.get("token") or ""

    # Cache key is base URL
    if base_url not in _client_cache:
        _client_cache[base_url] = GitLabClient(base_url=base_url, private_token=token)

    return _client_cache[base_url], project_path
