"""Core batch tool-call execution engine with three-phase retry strategy.

Phase 1: Concurrent execution with semaphore limit
Phase 2: Retry failed calls with exponential backoff (still concurrent)
Phase 3: Sequential fallback for remaining failures (handles rate-limit scenarios)

Two output modes:
- ``result_path`` omitted: one NDJSON row per call, full result under ``result``.
- ``result_path`` set:     walks ``result_path`` on each call's result; if the
                           value is a list, writes one row per item under ``item``
                           (auto-flattens paginated wrappers).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import uuid
from typing import Any

from atticus.tools.batch_tool.schema import ToolCallSpec
from atticus.tools.batch_tool.template import (
    TemplateError,
    read_ndjson_rows,
    render_template,
)

logger = logging.getLogger(__name__)

_MAX_BATCH_SIZE = 500
_CONCURRENCY_LIMIT = 5
_PHASE1_TIMEOUT = 30.0
_PHASE3_TIMEOUT = 60.0
_MAX_RETRIES = 2
_RETRY_BACKOFF = (1.0, 3.0)
_BATCH_TOTAL_TIMEOUT = 600.0

_VIRTUAL_PREFIX = "/large_tool_results/"
_SAMPLE_MAX_ROWS = 2
_SAMPLE_MAX_BYTES = 4000  # cap per-row preview to keep summary cheap


def _walk_path(value: Any, dotted: str) -> tuple[bool, Any]:
    """Walk a dotted path on a nested mapping; return (found, value)."""
    cur = value
    for part in dotted.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return False, None
    return True, cur


_HINT_MAX_DEPTH = 5
_HINT_MAX_PATHS = 5


def _find_list_paths(value: Any, max_depth: int = _HINT_MAX_DEPTH) -> list[tuple[str, int]]:
    """Walk a nested mapping and report every list found as ``(dotted_path, len)``.

    Used to build a helpful error hint when the caller's ``result_path``
    misses — instead of just "not found", we tell them where the data
    actually is, ranked by list length descending.
    """
    found: list[tuple[str, int]] = []

    def _walk(v: Any, path: str, depth: int) -> None:
        if depth > max_depth:
            return
        if isinstance(v, list):
            found.append((path or "<root>", len(v)))
            return
        if isinstance(v, dict):
            for k, sub in v.items():
                _walk(sub, f"{path}.{k}" if path else k, depth + 1)

    _walk(value, "", 0)
    return found


def _format_list_path_hint(value: Any) -> str:
    """Format the top-K longest list paths as a human-readable hint string."""
    paths = sorted(_find_list_paths(value), key=lambda x: -x[1])[:_HINT_MAX_PATHS]
    if not paths:
        return "none (result has no nested lists)"
    return ", ".join(f"'{p}' (len={n})" for p, n in paths)


class BatchToolExecutor:
    """Executes a batch of tool calls and writes results to NDJSON on disk."""

    def __init__(
        self,
        session_dir: str,
        tools: dict[str, Any],
        allowed_tools: set[str],
    ):
        self._session_dir = session_dir
        self._tools = tools
        self._allowed_tools = allowed_tools
        self._semaphore = asyncio.Semaphore(_CONCURRENCY_LIMIT)

    # ------------------------------------------------------------------
    # Public entry points
    # ------------------------------------------------------------------

    async def execute_batch(
        self,
        calls: list[ToolCallSpec],
        output_file: str = "",
        append: bool = False,
        mode: str = "concurrent",
        result_path: str | None = None,
    ) -> dict[str, Any]:
        """Run an explicit list of calls and write results as NDJSON.

        See module docstring for ``mode`` and ``result_path`` semantics.
        """
        if len(calls) > _MAX_BATCH_SIZE:
            return {
                "error": f"Batch size {len(calls)} exceeds maximum {_MAX_BATCH_SIZE}",
                "total": len(calls),
                "succeeded": 0,
                "failed": len(calls),
            }

        invalid = [c.tool for c in calls if c.tool not in self._allowed_tools]
        if invalid:
            unique_invalid = sorted(set(invalid))
            return {
                "error": f"Unauthorized tool(s): {', '.join(unique_invalid)}",
                "total": len(calls),
                "succeeded": 0,
                "failed": len(calls),
            }

        disk_path = self._resolve_disk_path(output_file)
        os.makedirs(os.path.dirname(disk_path), exist_ok=True)

        if not append and os.path.exists(disk_path):
            os.remove(disk_path)

        existing_rows = self._count_lines(disk_path) if append else 0

        indexed_calls = list(enumerate(calls))
        results: dict[int, dict] = {}
        rows_written: dict[int, int] = {}
        failed_indices: list[int] = []

        if mode == "sequential":
            await self._execute_sequential_all(
                indexed_calls, results, failed_indices, disk_path, result_path, rows_written
            )
        else:
            await self._execute_concurrent(
                indexed_calls, results, failed_indices, disk_path, _PHASE1_TIMEOUT, result_path, rows_written
            )

            for retry_round in range(_MAX_RETRIES):
                if not failed_indices:
                    break
                backoff = _RETRY_BACKOFF[retry_round] if retry_round < len(_RETRY_BACKOFF) else _RETRY_BACKOFF[-1]
                await asyncio.sleep(backoff)
                retry_calls = [(i, calls[i]) for i in failed_indices]
                failed_indices.clear()
                await self._execute_concurrent(
                    retry_calls, results, failed_indices, disk_path, _PHASE1_TIMEOUT, result_path, rows_written
                )

            if failed_indices:
                sequential_calls = [(i, calls[i]) for i in failed_indices]
                failed_indices.clear()
                for idx, call_spec in sequential_calls:
                    row = await self._execute_one(idx, call_spec, _PHASE3_TIMEOUT)
                    results[idx] = row
                    rows_written[idx] = self._write_call_rows(disk_path, row, result_path)
                    if row["status"] == "error":
                        failed_indices.append(idx)

        succeeded = sum(1 for r in results.values() if r["status"] == "ok")
        failed = sum(1 for r in results.values() if r["status"] == "error")
        new_rows = sum(rows_written.values())
        total_rows = existing_rows + new_rows

        summary: dict[str, Any] = {
            "total": len(calls),
            "succeeded": succeeded,
            "failed": failed,
            "output_file": self._to_virtual_path(disk_path),
            "total_rows_in_file": total_rows,
        }
        if result_path is not None:
            summary["result_path"] = result_path
            summary["rows_emitted"] = new_rows

        if failed > 0:
            summary["failed_calls"] = [
                {"tool": calls[i].tool, "args": calls[i].args, "error": results[i].get("error", "unknown")}
                for i in failed_indices
            ]

        # Inline a head sample of the file so the agent can learn the row
        # schema without a follow-up read_file or duplicate direct tool call.
        sample = self._read_sample(disk_path)
        if sample is not None:
            summary["sample"] = sample

        return summary

    async def execute_templated(
        self,
        tool: str,
        from_file: str,
        args_template: dict,
        output_file: str = "",
        append: bool = False,
        mode: str = "concurrent",
        result_path: str | None = None,
    ) -> dict[str, Any]:
        """Materialize calls from an NDJSON file + args template, then run them."""
        if tool not in self._allowed_tools:
            return {
                "error": f"Unauthorized tool(s): {tool}",
                "total": 0,
                "succeeded": 0,
                "failed": 0,
            }

        if not from_file.startswith(_VIRTUAL_PREFIX):
            return {
                "error": f"from_file must start with '{_VIRTUAL_PREFIX}', got: {from_file}",
                "total": 0,
                "succeeded": 0,
                "failed": 0,
            }

        from_disk = self._resolve_disk_path(from_file)
        if not os.path.exists(from_disk):
            return {
                "error": f"from_file not found: {from_file}",
                "total": 0,
                "succeeded": 0,
                "failed": 0,
            }

        try:
            rows = read_ndjson_rows(from_disk)
        except TemplateError as e:
            return {"error": str(e), "total": 0, "succeeded": 0, "failed": 0}

        if not rows:
            return {
                "error": f"from_file is empty: {from_file}",
                "total": 0,
                "succeeded": 0,
                "failed": 0,
            }

        calls: list[ToolCallSpec] = []
        template_errors: list[dict] = []
        for i, row in enumerate(rows):
            try:
                args = render_template(args_template, row)
            except TemplateError as e:
                template_errors.append({"row_idx": i, "error": str(e)})
                continue
            calls.append(ToolCallSpec(tool=tool, args=args))

        if template_errors and not calls:
            return {
                "error": f"all {len(rows)} rows failed template rendering; first: {template_errors[0]['error']}",
                "total": len(rows),
                "succeeded": 0,
                "failed": len(rows),
                "template_errors": template_errors[:10],
            }

        summary = await self.execute_batch(
            calls=calls,
            output_file=output_file,
            append=append,
            mode=mode,
            result_path=result_path,
        )
        summary["templated"] = {
            "tool": tool,
            "from_file": from_file,
            "rows_in_source": len(rows),
            "rendered": len(calls),
            "template_errors": template_errors[:10],
        }
        return summary

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    async def _execute_sequential_all(
        self,
        indexed_calls: list[tuple[int, ToolCallSpec]],
        results: dict[int, dict],
        failed_indices: list[int],
        disk_path: str,
        result_path: str | None,
        rows_written: dict[int, int],
    ) -> None:
        for idx, spec in indexed_calls:
            row = await self._execute_one(idx, spec, _PHASE3_TIMEOUT)
            if row["status"] == "error":
                for attempt in range(_MAX_RETRIES):
                    backoff = _RETRY_BACKOFF[attempt] if attempt < len(_RETRY_BACKOFF) else _RETRY_BACKOFF[-1]
                    await asyncio.sleep(backoff)
                    row = await self._execute_one(idx, spec, _PHASE3_TIMEOUT)
                    if row["status"] == "ok":
                        break
            results[idx] = row
            rows_written[idx] = self._write_call_rows(disk_path, row, result_path)
            if row["status"] == "error":
                failed_indices.append(idx)

    async def _execute_concurrent(
        self,
        indexed_calls: list[tuple[int, ToolCallSpec]],
        results: dict[int, dict],
        failed_indices: list[int],
        disk_path: str,
        timeout: float,
        result_path: str | None,
        rows_written: dict[int, int],
    ) -> None:
        async def _run(idx: int, spec: ToolCallSpec) -> None:
            async with self._semaphore:
                row = await self._execute_one(idx, spec, timeout)
                results[idx] = row
                rows_written[idx] = self._write_call_rows(disk_path, row, result_path)
                if row["status"] == "error":
                    failed_indices.append(idx)

        await asyncio.gather(*[_run(i, c) for i, c in indexed_calls], return_exceptions=True)

    async def _execute_one(self, idx: int, spec: ToolCallSpec, timeout: float) -> dict[str, Any]:
        start = time.monotonic()
        tool = self._tools.get(spec.tool)
        if tool is None:
            return {
                "idx": idx,
                "tool": spec.tool,
                "args": spec.args,
                "status": "error",
                "error": f"Tool '{spec.tool}' not found",
                "latency_ms": 0,
            }
        try:
            if hasattr(tool, "ainvoke"):
                result = await asyncio.wait_for(tool.ainvoke(spec.args), timeout=timeout)
            else:
                result = await asyncio.wait_for(
                    asyncio.get_event_loop().run_in_executor(None, lambda: tool.invoke(spec.args)),
                    timeout=timeout,
                )
            elapsed_ms = int((time.monotonic() - start) * 1000)

            if isinstance(result, str):
                try:
                    result = json.loads(result)
                except (json.JSONDecodeError, ValueError):
                    pass

            return {
                "idx": idx,
                "tool": spec.tool,
                "args": spec.args,
                "status": "ok",
                "result": result,
                "latency_ms": elapsed_ms,
            }
        except asyncio.TimeoutError:
            elapsed_ms = int((time.monotonic() - start) * 1000)
            return {
                "idx": idx,
                "tool": spec.tool,
                "args": spec.args,
                "status": "error",
                "error": f"timeout after {timeout}s",
                "latency_ms": elapsed_ms,
            }
        except Exception as e:
            elapsed_ms = int((time.monotonic() - start) * 1000)
            logger.warning("batch_tool_call: tool '%s' failed: %s", spec.tool, e)
            return {
                "idx": idx,
                "tool": spec.tool,
                "args": spec.args,
                "status": "error",
                "error": str(e),
                "latency_ms": elapsed_ms,
            }

    # ------------------------------------------------------------------
    # Row writers
    # ------------------------------------------------------------------

    def _write_call_rows(
        self,
        disk_path: str,
        row: dict[str, Any],
        result_path: str | None,
    ) -> int:
        """Persist one call's outcome. Returns number of NDJSON lines written."""
        if result_path is None:
            self._append_row(disk_path, row)
            return 1

        # result_path mode — error rows always written as a single line.
        if row["status"] != "ok":
            err_row = {
                "batch_idx": row["idx"],
                "item_idx": 0,
                "tool": row["tool"],
                "args": row["args"],
                "status": "error",
                "error": row.get("error", "unknown"),
                "latency_ms": row.get("latency_ms", 0),
            }
            self._append_row(disk_path, err_row)
            return 1

        result = row.get("result")
        found, value = _walk_path(result, result_path)
        if not found:
            hint = _format_list_path_hint(result)
            err_row = {
                "batch_idx": row["idx"],
                "item_idx": 0,
                "tool": row["tool"],
                "args": row["args"],
                "status": "error",
                "error": (
                    f"result_path '{result_path}' not found in result. "
                    f"Available list-like paths: {hint}"
                ),
                "latency_ms": row.get("latency_ms", 0),
            }
            self._append_row(disk_path, err_row)
            return 1

        latency = row.get("latency_ms", 0)
        if isinstance(value, list):
            if not value:
                # Empty list at the requested path — likely wrong path. Surface
                # other non-empty list paths so the caller can retry once with
                # the right one, instead of probing.
                hint = _format_list_path_hint(result)
                err_row = {
                    "batch_idx": row["idx"],
                    "item_idx": 0,
                    "tool": row["tool"],
                    "args": row["args"],
                    "status": "error",
                    "error": (
                        f"result_path '{result_path}' resolved to an empty list. "
                        f"Other list-like paths: {hint}"
                    ),
                    "latency_ms": latency,
                }
                self._append_row(disk_path, err_row)
                return 1
            for i, item in enumerate(value):
                self._append_row(
                    disk_path,
                    {
                        "batch_idx": row["idx"],
                        "item_idx": i,
                        "tool": row["tool"],
                        "args": row["args"],
                        "status": "ok",
                        "item": item,
                        "latency_ms": latency,
                    },
                )
            return len(value)

        # Scalar or dict — single row.
        self._append_row(
            disk_path,
            {
                "batch_idx": row["idx"],
                "item_idx": 0,
                "tool": row["tool"],
                "args": row["args"],
                "status": "ok",
                "item": value,
                "latency_ms": latency,
            },
        )
        return 1

    # ------------------------------------------------------------------
    # Path & file utilities
    # ------------------------------------------------------------------

    def _resolve_disk_path(self, output_file: str) -> str:
        """Map a virtual ``/large_tool_results/<rel>`` path to its disk location.

        The agent's CompositeBackend routes ``/large_tool_results/`` to a
        ``FilesystemBackend(root_dir=session_dir, virtual_mode=True)``, which
        strips the route prefix and resolves the remainder under
        ``session_dir``. So the disk file the agent sees as
        ``/large_tool_results/<rel>`` lives at ``{session_dir}/<rel>``.
        """
        if not output_file:
            output_file = f"{_VIRTUAL_PREFIX}batch_{uuid.uuid4().hex[:12]}.ndjson"

        if output_file.startswith(_VIRTUAL_PREFIX):
            relative = output_file[len(_VIRTUAL_PREFIX) :]
        else:
            raise ValueError(
                f"output_file must start with '{_VIRTUAL_PREFIX}', got: {output_file}"
            )

        return os.path.join(self._session_dir, relative)

    def _to_virtual_path(self, disk_path: str) -> str:
        """Inverse of ``_resolve_disk_path``."""
        if disk_path.startswith(self._session_dir):
            relative = disk_path[len(self._session_dir) :].lstrip(os.sep)
            return f"{_VIRTUAL_PREFIX}{relative}"
        return disk_path

    @staticmethod
    def _append_row(disk_path: str, row: dict) -> None:
        with open(disk_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")

    @staticmethod
    def _truncate_strings(value: Any, limit: int) -> Any:
        """Recursively replace string values longer than ``limit`` with a
        truncated preview marker. Lists and dicts are walked in place.
        """
        if isinstance(value, str):
            if len(value) > limit:
                return value[:limit] + f"…<truncated {len(value) - limit} bytes>"
            return value
        if isinstance(value, dict):
            return {k: BatchToolExecutor._truncate_strings(v, limit) for k, v in value.items()}
        if isinstance(value, list):
            return [BatchToolExecutor._truncate_strings(v, limit) for v in value]
        return value

    @staticmethod
    def _read_sample(disk_path: str) -> list[dict] | None:
        """Return the first few rows of an NDJSON file as a list of dicts.

        Gives the LLM the row schema without a follow-up ``read_file`` or a
        duplicate direct tool call to "peek at the response shape". Capped
        by ``_SAMPLE_MAX_ROWS`` total rows and ``_SAMPLE_MAX_BYTES`` per
        string value (walks nested structures so giant blobs inside
        ``result.*`` don't bloat the summary).
        """
        try:
            sample: list[dict] = []
            with open(disk_path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        row = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(row, dict):
                        row = BatchToolExecutor._truncate_strings(row, _SAMPLE_MAX_BYTES)
                    sample.append(row)
                    if len(sample) >= _SAMPLE_MAX_ROWS:
                        break
            return sample or None
        except (FileNotFoundError, OSError):
            return None

    @staticmethod
    def _count_lines(path: str) -> int:
        try:
            with open(path, "r", encoding="utf-8") as f:
                return sum(1 for _ in f)
        except FileNotFoundError:
            return 0
