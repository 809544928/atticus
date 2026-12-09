"""Tests for batch_tool_call tool — executor logic, retry, NDJSON output."""

from __future__ import annotations

import asyncio
import json
import os
import tempfile

import pytest

from atticus.tools.batch_tool.executor import BatchToolExecutor
from atticus.tools.batch_tool.schema import BatchToolCallInput, ToolCallSpec
from atticus.tools.batch_tool.template import (
    TemplateError,
    render_template,
    render_value,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

class _MockTool:
    """Minimal mock of a LangChain StructuredTool for testing."""

    def __init__(self, name: str, result=None, error: Exception | None = None, delay: float = 0):
        self.name = name
        self._result = result or {"status": "ok", "data": f"result-for-{name}"}
        self._error = error
        self._delay = delay
        self.call_count = 0

    async def ainvoke(self, args: dict):
        self.call_count += 1
        if self._delay:
            await asyncio.sleep(self._delay)
        if self._error:
            raise self._error
        return json.dumps(self._result)


def _make_executor(tmpdir: str, tools: list[_MockTool]) -> BatchToolExecutor:
    tool_map = {t.name: t for t in tools}
    return BatchToolExecutor(
        session_dir=tmpdir,
        tools=tool_map,
        allowed_tools=set(tool_map.keys()),
    )


def _read_ndjson(path: str) -> list[dict]:
    rows = []
    with open(path, "r") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestBatchToolExecutor:
    """Core executor tests."""

    @pytest.mark.asyncio
    async def test_basic_batch_success(self, tmp_path):
        tool = _MockTool("my_tool", result={"value": 42})
        executor = _make_executor(str(tmp_path), [tool])

        calls = [ToolCallSpec(tool="my_tool", args={"x": i}) for i in range(5)]
        summary = await executor.execute_batch(
            calls, output_file="/large_tool_results/test.ndjson"
        )

        assert summary["total"] == 5
        assert summary["succeeded"] == 5
        assert summary["failed"] == 0
        assert summary["output_file"] == "/large_tool_results/test.ndjson"
        assert summary["total_rows_in_file"] == 5

        disk_path = os.path.join(str(tmp_path), "test.ndjson")
        rows = _read_ndjson(disk_path)
        assert len(rows) == 5
        assert all(r["status"] == "ok" for r in rows)
        assert all(r["tool"] == "my_tool" for r in rows)
        assert tool.call_count == 5

    @pytest.mark.asyncio
    async def test_append_mode(self, tmp_path):
        tool = _MockTool("my_tool")
        executor = _make_executor(str(tmp_path), [tool])

        calls_1 = [ToolCallSpec(tool="my_tool", args={"page": 1, "i": i}) for i in range(3)]
        summary_1 = await executor.execute_batch(
            calls_1, output_file="/large_tool_results/append.ndjson", append=False
        )
        assert summary_1["total_rows_in_file"] == 3

        calls_2 = [ToolCallSpec(tool="my_tool", args={"page": 2, "i": i}) for i in range(4)]
        summary_2 = await executor.execute_batch(
            calls_2, output_file="/large_tool_results/append.ndjson", append=True
        )
        assert summary_2["total_rows_in_file"] == 7

        disk_path = os.path.join(str(tmp_path), "append.ndjson")
        rows = _read_ndjson(disk_path)
        assert len(rows) == 7

    @pytest.mark.asyncio
    async def test_overwrite_mode(self, tmp_path):
        tool = _MockTool("my_tool")
        executor = _make_executor(str(tmp_path), [tool])

        calls_1 = [ToolCallSpec(tool="my_tool", args={"batch": 1})]
        await executor.execute_batch(
            calls_1, output_file="/large_tool_results/overwrite.ndjson"
        )

        calls_2 = [ToolCallSpec(tool="my_tool", args={"batch": 2})]
        summary = await executor.execute_batch(
            calls_2, output_file="/large_tool_results/overwrite.ndjson", append=False
        )
        assert summary["total_rows_in_file"] == 1

        disk_path = os.path.join(str(tmp_path), "overwrite.ndjson")
        rows = _read_ndjson(disk_path)
        assert len(rows) == 1
        assert rows[0]["args"]["batch"] == 2

    @pytest.mark.asyncio
    async def test_unauthorized_tool_rejected(self, tmp_path):
        tool = _MockTool("allowed_tool")
        executor = _make_executor(str(tmp_path), [tool])

        calls = [ToolCallSpec(tool="unauthorized_tool", args={})]
        summary = await executor.execute_batch(calls, output_file="/large_tool_results/x.ndjson")

        assert summary["failed"] == 1
        assert "Unauthorized" in summary["error"]

    @pytest.mark.asyncio
    async def test_batch_size_limit(self, tmp_path):
        tool = _MockTool("my_tool")
        executor = _make_executor(str(tmp_path), [tool])

        calls = [ToolCallSpec(tool="my_tool", args={}) for _ in range(501)]
        summary = await executor.execute_batch(calls, output_file="/large_tool_results/x.ndjson")

        assert summary["failed"] == 501
        assert "exceeds maximum" in summary["error"]

    @pytest.mark.asyncio
    async def test_invalid_output_path_rejected(self, tmp_path):
        tool = _MockTool("my_tool")
        executor = _make_executor(str(tmp_path), [tool])

        calls = [ToolCallSpec(tool="my_tool", args={})]
        with pytest.raises(ValueError, match="must start with"):
            await executor.execute_batch(calls, output_file="/etc/passwd")

    @pytest.mark.asyncio
    async def test_auto_generated_filename(self, tmp_path):
        tool = _MockTool("my_tool")
        executor = _make_executor(str(tmp_path), [tool])

        calls = [ToolCallSpec(tool="my_tool", args={"x": 1})]
        summary = await executor.execute_batch(calls, output_file="")

        assert summary["output_file"].startswith("/large_tool_results/batch_")
        assert summary["output_file"].endswith(".ndjson")
        assert summary["succeeded"] == 1

    @pytest.mark.asyncio
    async def test_partial_failure_with_retry(self, tmp_path):
        """Tool fails on first call but succeeds on retry."""
        call_count = 0

        class _FlakyTool:
            name = "flaky"

            async def ainvoke(self, args):
                nonlocal call_count
                call_count += 1
                if call_count <= 1:
                    raise ConnectionError("transient failure")
                return json.dumps({"recovered": True})

        executor = BatchToolExecutor(
            session_dir=str(tmp_path),
            tools={"flaky": _FlakyTool()},
            allowed_tools={"flaky"},
        )

        calls = [ToolCallSpec(tool="flaky", args={})]
        summary = await executor.execute_batch(
            calls, output_file="/large_tool_results/flaky.ndjson"
        )

        assert summary["succeeded"] == 1
        assert summary["failed"] == 0

    @pytest.mark.asyncio
    async def test_summary_includes_sample_rows(self, tmp_path):
        """The returned summary must inline a `sample` of the first few NDJSON
        rows so the agent learns the row schema without a follow-up read_file
        or a duplicate direct tool call to "peek" at response shape.
        """
        tool = _MockTool("t", result={"body": {"list": [{"a": 1}, {"a": 2}, {"a": 3}]}})
        executor = _make_executor(str(tmp_path), [tool])

        # With result_path: rows are exploded items.
        summary = await executor.execute_batch(
            [ToolCallSpec(tool="t", args={})],
            output_file="/large_tool_results/sample.ndjson",
            result_path="body.list",
        )
        assert "sample" in summary
        assert isinstance(summary["sample"], list)
        assert len(summary["sample"]) >= 1
        # Sample shows the exploded item shape, not the full result.
        assert summary["sample"][0].get("item") == {"a": 1}

        # Without result_path: rows are the legacy {batch_idx, args, result, ...} shape.
        summary2 = await executor.execute_batch(
            [ToolCallSpec(tool="t", args={"x": 9})],
            output_file="/large_tool_results/sample2.ndjson",
        )
        assert "sample" in summary2
        assert "result" in summary2["sample"][0]

    @pytest.mark.asyncio
    async def test_sample_truncates_oversized_string_values(self, tmp_path):
        """A 100KB string in a row must not bloat the summary."""
        big = "x" * 100_000
        tool = _MockTool("t", result={"big": big})
        executor = _make_executor(str(tmp_path), [tool])

        summary = await executor.execute_batch(
            [ToolCallSpec(tool="t", args={})],
            output_file="/large_tool_results/big.ndjson",
        )
        rendered = json.dumps(summary)
        # Original payload is ≥100KB; summary must be vastly smaller.
        assert len(rendered) < 20_000, f"summary too big: {len(rendered)} bytes"
        # Truncation marker is present somewhere in the sample.
        assert "truncated" in rendered

    @pytest.mark.asyncio
    async def test_disk_path_matches_filesystem_backend_routing(self, tmp_path):
        """Regression: virtual `/large_tool_results/<rel>` must resolve to
        `{session_dir}/<rel>` on disk, NOT `{session_dir}/large_tool_results/<rel>`.

        The agent's CompositeBackend routes `/large_tool_results/` to a
        FilesystemBackend(root_dir=session_dir), stripping the prefix. So a
        file the agent reads via `/large_tool_results/foo/bar.ndjson` lives
        at `{session_dir}/foo/bar.ndjson`. Writing it to
        `{session_dir}/large_tool_results/foo/bar.ndjson` (an extra layer)
        is invisible to the agent.
        """
        tool = _MockTool("t", result={"v": 1})
        executor = _make_executor(str(tmp_path), [tool])

        calls = [ToolCallSpec(tool="t", args={})]
        summary = await executor.execute_batch(
            calls, output_file="/large_tool_results/nested/dir/result.ndjson"
        )

        assert summary["output_file"] == "/large_tool_results/nested/dir/result.ndjson"
        # Where the FilesystemBackend would look for it:
        expected_disk = os.path.join(str(tmp_path), "nested", "dir", "result.ndjson")
        assert os.path.exists(expected_disk), (
            f"file not at expected disk path {expected_disk}; "
            f"contents of tmp_path={os.listdir(str(tmp_path))}"
        )
        # And NOT at the doubly-nested location:
        wrong_disk = os.path.join(
            str(tmp_path), "large_tool_results", "nested", "dir", "result.ndjson"
        )
        assert not os.path.exists(wrong_disk)

    @pytest.mark.asyncio
    async def test_ndjson_row_format(self, tmp_path):
        tool = _MockTool("verify", result={"match": True, "host": "example.com"})
        executor = _make_executor(str(tmp_path), [tool])

        calls = [ToolCallSpec(tool="verify", args={"host": "example.com", "env": "test"})]
        await executor.execute_batch(
            calls, output_file="/large_tool_results/format.ndjson"
        )

        disk_path = os.path.join(str(tmp_path), "format.ndjson")
        rows = _read_ndjson(disk_path)
        row = rows[0]
        assert row["idx"] == 0
        assert row["tool"] == "verify"
        assert row["args"] == {"host": "example.com", "env": "test"}
        assert row["status"] == "ok"
        assert row["result"] == {"match": True, "host": "example.com"}
        assert "latency_ms" in row
        assert isinstance(row["latency_ms"], int)


class TestBatchToolCallInput:
    """Schema validation tests."""

    def test_valid_input(self):
        inp = BatchToolCallInput(
            calls=[{"tool": "foo", "args": {"x": 1}}],
            output_file="/large_tool_results/test.ndjson",
            append=True,
        )
        assert inp.calls is not None
        assert len(inp.calls) == 1
        assert inp.calls[0].tool == "foo"
        assert inp.append is True

    def test_empty_calls_rejected(self):
        with pytest.raises(Exception):
            BatchToolCallInput(calls=[], output_file="/large_tool_results/test.ndjson")

    def test_default_values(self):
        inp = BatchToolCallInput(calls=[{"tool": "bar", "args": {}}])
        assert inp.output_file == ""
        assert inp.append is False

    def test_templated_mode_valid(self):
        inp = BatchToolCallInput(
            tool="vsVerifyYaml",
            from_file="/large_tool_results/rows.ndjson",
            args_template={"region": "eu", "name": "${orig|split:/:1}"},
        )
        assert inp.calls is None
        assert inp.tool == "vsVerifyYaml"
        assert inp.args_template == {"region": "eu", "name": "${orig|split:/:1}"}

    def test_explicit_and_templated_mix_rejected(self):
        with pytest.raises(Exception):
            BatchToolCallInput(
                calls=[{"tool": "x", "args": {}}],
                tool="x",
                from_file="/large_tool_results/r.ndjson",
                args_template={},
            )

    def test_neither_mode_rejected(self):
        with pytest.raises(Exception):
            BatchToolCallInput(output_file="/large_tool_results/x.ndjson")

    def test_partial_templated_rejected(self):
        with pytest.raises(Exception):
            BatchToolCallInput(tool="x", from_file="/large_tool_results/r.ndjson")

    def test_result_path_optional(self):
        inp = BatchToolCallInput(
            calls=[{"tool": "x", "args": {}}],
            result_path="result.body.list",
        )
        assert inp.result_path == "result.body.list"


# ---------------------------------------------------------------------------
# Template tests
# ---------------------------------------------------------------------------


class TestTemplateRender:
    """Args-template expansion rules."""

    def test_literal_passthrough(self):
        assert render_value("plain", {"x": 1}) == "plain"
        assert render_value(42, {}) == 42
        assert render_value(None, {}) is None
        assert render_value(True, {}) is True

    def test_single_expr_preserves_type(self):
        assert render_value("${n}", {"n": 7}) == 7
        assert render_value("${d}", {"d": {"k": "v"}}) == {"k": "v"}
        assert render_value("${lst}", {"lst": [1, 2]}) == [1, 2]
        assert render_value("${none}", {"none": None}) is None

    def test_mixed_text_coerces_to_str(self):
        assert render_value("ns=${n}", {"n": "default"}) == "ns=default"
        assert render_value("a${x}b${y}c", {"x": 1, "y": 2}) == "a1b2c"

    def test_split_filter(self):
        assert render_value("${vs|split:/:0}", {"vs": "ns/name"}) == "ns"
        assert render_value("${vs|split:/:1}", {"vs": "ns/name"}) == "name"
        assert render_value("${vs|split:/:-1}", {"vs": "ns/name"}) == "name"

    def test_split_filter_out_of_range(self):
        with pytest.raises(TemplateError, match="out of range"):
            render_value("${vs|split:/:5}", {"vs": "ns/name"})

    def test_before_after_filters(self):
        assert render_value("${vs|before:/}", {"vs": "ns/name"}) == "ns"
        assert render_value("${vs|after:/}", {"vs": "ns/name"}) == "name"
        # delimiter not found → whole string preserved
        assert render_value("${vs|before:/}", {"vs": "noslash"}) == "noslash"
        assert render_value("${vs|after:/}", {"vs": "noslash"}) == "noslash"

    def test_default_filter(self):
        assert render_value("${x|default:fallback}", {"x": None}) == "fallback"
        assert render_value("${x|default:fallback}", {"x": ""}) == "fallback"
        assert render_value("${x|default:fallback}", {"x": "real"}) == "real"

    def test_chained_filters(self):
        # split (empty leading segment), then default — order matters
        assert render_value("${vs|split:/:0|default:fallback}", {"vs": "/abs"}) == "fallback"
        assert render_value("${vs|split:/:1|default:fallback}", {"vs": "/abs"}) == "abs"

    def test_missing_field_raises(self):
        with pytest.raises(TemplateError, match="field 'missing'"):
            render_value("${missing}", {"x": 1})

    def test_unknown_filter_raises(self):
        with pytest.raises(TemplateError, match="unknown filter"):
            render_value("${x|nope}", {"x": "a"})

    def test_dot_access_walks_nested_dicts(self):
        """${a.b.c} must walk nested dicts — this is the common shape produced
        by an earlier batch_tool_call with result_path, where business fields
        sit under `item.*`.
        """
        row = {
            "batch_idx": 0,
            "item": {
                "originalVsName": "foo",
                "originalVsNamespace": "ns1",
                "host": "bar.example.com",
            },
        }
        assert render_value("${item.originalVsName}", row) == "foo"
        assert render_value("${item.originalVsNamespace}", row) == "ns1"
        # Combined with filters:
        assert render_value("${item.host|before:.}", row) == "bar"

    def test_dot_access_deep_nesting(self):
        row = {"a": {"b": {"c": {"d": 42}}}}
        assert render_value("${a.b.c.d}", row) == 42

    def test_dot_access_missing_intermediate_raises(self):
        row = {"item": {"foo": "x"}}
        with pytest.raises(TemplateError, match="'item.bar'"):
            render_value("${item.bar}", row)

    def test_literal_key_with_dot_takes_precedence(self):
        """If the row literally has a key containing '.', match it first
        before falling back to dot-walking.
        """
        row = {"a.b": "literal", "a": {"b": "nested"}}
        assert render_value("${a.b}", row) == "literal"

    def test_dot_access_combined_with_chain_filters(self):
        row = {"item": {"original_vs": "ns/foo"}}
        assert render_value("${item.original_vs|split:/:1}", row) == "foo"

    def test_render_template_nested_dict(self):
        out = render_template(
            {
                "literal": "test",
                "name": "${vs|split:/:1}",
                "nested": {"ns": "${vs|split:/:0}"},
                "list": ["${n}", "literal"],
            },
            {"vs": "ns/name", "n": 7},
        )
        assert out == {
            "literal": "test",
            "name": "name",
            "nested": {"ns": "ns"},
            "list": [7, "literal"],
        }


# ---------------------------------------------------------------------------
# result_path tests
# ---------------------------------------------------------------------------


class TestResultPath:
    """`result_path` auto-flattens nested wrappers into one row per item."""

    @pytest.mark.asyncio
    async def test_result_path_explodes_list(self, tmp_path):
        tool = _MockTool(
            "list_tool",
            result={"result": {"body": {"list": [{"host": "a"}, {"host": "b"}, {"host": "c"}]}}},
        )
        executor = _make_executor(str(tmp_path), [tool])

        calls = [ToolCallSpec(tool="list_tool", args={"page": 1})]
        summary = await executor.execute_batch(
            calls,
            output_file="/large_tool_results/explode.ndjson",
            result_path="result.body.list",
        )

        assert summary["succeeded"] == 1
        assert summary["rows_emitted"] == 3
        assert summary["total_rows_in_file"] == 3
        assert summary["result_path"] == "result.body.list"

        disk = os.path.join(str(tmp_path), "explode.ndjson")
        rows = _read_ndjson(disk)
        assert len(rows) == 3
        assert [r["item"] for r in rows] == [{"host": "a"}, {"host": "b"}, {"host": "c"}]
        assert all(r["batch_idx"] == 0 for r in rows)
        assert [r["item_idx"] for r in rows] == [0, 1, 2]
        assert all(r["status"] == "ok" for r in rows)

    @pytest.mark.asyncio
    async def test_result_path_scalar_writes_one_row(self, tmp_path):
        tool = _MockTool("scalar_tool", result={"result": {"body": {"count": 42}}})
        executor = _make_executor(str(tmp_path), [tool])

        calls = [ToolCallSpec(tool="scalar_tool", args={})]
        summary = await executor.execute_batch(
            calls,
            output_file="/large_tool_results/scalar.ndjson",
            result_path="result.body.count",
        )
        assert summary["rows_emitted"] == 1

        disk = os.path.join(str(tmp_path), "scalar.ndjson")
        rows = _read_ndjson(disk)
        assert rows[0]["item"] == 42

    @pytest.mark.asyncio
    async def test_result_path_missing_writes_error_row(self, tmp_path):
        tool = _MockTool("t", result={"different": "shape"})
        executor = _make_executor(str(tmp_path), [tool])

        calls = [ToolCallSpec(tool="t", args={})]
        summary = await executor.execute_batch(
            calls,
            output_file="/large_tool_results/missing.ndjson",
            result_path="result.body.list",
        )

        assert summary["succeeded"] == 1
        disk = os.path.join(str(tmp_path), "missing.ndjson")
        rows = _read_ndjson(disk)
        assert len(rows) == 1
        assert rows[0]["status"] == "error"
        assert "not found" in rows[0]["error"]

    @pytest.mark.asyncio
    async def test_result_path_missing_hint_surfaces_available_lists(self, tmp_path):
        """When result_path misses, the error row must list the actual
        list-like paths so the agent fixes its path in one retry (instead of
        burning rounds probing with direct calls + code_exec).
        """
        tool = _MockTool(
            "t",
            result={"body": {"items": [{"x": 1}, {"x": 2}], "total": 2}},
        )
        executor = _make_executor(str(tmp_path), [tool])

        summary = await executor.execute_batch(
            [ToolCallSpec(tool="t", args={})],
            output_file="/large_tool_results/hint.ndjson",
            result_path="result.body.list",  # wrong: real path is 'body.items'
        )

        sample = summary.get("sample") or []
        assert sample, "summary should still include a sample (error row)"
        err = sample[0].get("error", "")
        assert "result_path 'result.body.list' not found" in err
        # Hint must point the agent at the real path with a length:
        assert "body.items" in err and "len=2" in err

    @pytest.mark.asyncio
    async def test_result_path_empty_list_hint_surfaces_alternatives(self, tmp_path):
        """When result_path resolves to an empty list, surface other non-empty
        list paths — the agent likely picked a sibling key by mistake.
        """
        tool = _MockTool(
            "t",
            result={"body": {"list": [], "items": [{"x": 1}, {"x": 2}, {"x": 3}]}},
        )
        executor = _make_executor(str(tmp_path), [tool])

        summary = await executor.execute_batch(
            [ToolCallSpec(tool="t", args={})],
            output_file="/large_tool_results/empty.ndjson",
            result_path="body.list",
        )

        sample = summary.get("sample") or []
        assert sample
        err = sample[0].get("error", "")
        assert "empty list" in err
        assert "body.items" in err and "len=3" in err

    @pytest.mark.asyncio
    async def test_result_path_multi_call_aggregation(self, tmp_path):
        """Two calls each return 3 items → 6 rows total in one file."""
        tool = _MockTool(
            "page_tool",
            result={"result": {"body": {"list": [{"i": 1}, {"i": 2}, {"i": 3}]}}},
        )
        executor = _make_executor(str(tmp_path), [tool])

        calls = [
            ToolCallSpec(tool="page_tool", args={"page": 1}),
            ToolCallSpec(tool="page_tool", args={"page": 2}),
        ]
        summary = await executor.execute_batch(
            calls,
            output_file="/large_tool_results/agg.ndjson",
            result_path="result.body.list",
        )

        assert summary["rows_emitted"] == 6
        disk = os.path.join(str(tmp_path), "agg.ndjson")
        rows = _read_ndjson(disk)
        assert len(rows) == 6
        batch_idxs = sorted({r["batch_idx"] for r in rows})
        assert batch_idxs == [0, 1]

    @pytest.mark.asyncio
    async def test_no_result_path_keeps_legacy_format(self, tmp_path):
        tool = _MockTool("t", result={"foo": "bar"})
        executor = _make_executor(str(tmp_path), [tool])

        calls = [ToolCallSpec(tool="t", args={"x": 1})]
        summary = await executor.execute_batch(
            calls, output_file="/large_tool_results/legacy.ndjson"
        )
        assert "result_path" not in summary
        assert "rows_emitted" not in summary

        disk = os.path.join(str(tmp_path), "legacy.ndjson")
        rows = _read_ndjson(disk)
        # legacy: each row has `idx` + `result`
        assert "idx" in rows[0]
        assert "result" in rows[0]
        assert rows[0]["result"] == {"foo": "bar"}


# ---------------------------------------------------------------------------
# Templated mode end-to-end
# ---------------------------------------------------------------------------


class TestTemplatedMode:
    """`execute_templated` reads NDJSON rows and renders calls via args_template."""

    @pytest.mark.asyncio
    async def test_templated_basic(self, tmp_path):
        # seed an NDJSON "rows" file the templated batch will iterate over.
        # The virtual path "/large_tool_results/rows.ndjson" resolves to
        # {session_dir}/rows.ndjson per CompositeBackend routing.
        rows_path = os.path.join(str(tmp_path), "rows.ndjson")
        with open(rows_path, "w") as f:
            for original in ["ns1/foo", "ns1/bar", "ns2/baz"]:
                f.write(json.dumps({"original_vs": original}) + "\n")

        observed_args: list[dict] = []

        class _RecordTool:
            name = "yaml_tool"

            async def ainvoke(self, args):
                observed_args.append(args)
                return json.dumps({"ok": True, "name": args["name"]})

        executor = BatchToolExecutor(
            session_dir=str(tmp_path),
            tools={"yaml_tool": _RecordTool()},
            allowed_tools={"yaml_tool"},
        )

        summary = await executor.execute_templated(
            tool="yaml_tool",
            from_file="/large_tool_results/rows.ndjson",
            args_template={
                "region": "eu",
                "ns": "${original_vs|split:/:0}",
                "name": "${original_vs|split:/:1}",
            },
            output_file="/large_tool_results/out.ndjson",
        )

        assert summary["succeeded"] == 3
        assert summary["templated"]["rendered"] == 3
        assert summary["templated"]["rows_in_source"] == 3
        assert observed_args == [
            {"region": "eu", "ns": "ns1", "name": "foo"},
            {"region": "eu", "ns": "ns1", "name": "bar"},
            {"region": "eu", "ns": "ns2", "name": "baz"},
        ]

    @pytest.mark.asyncio
    async def test_templated_missing_file(self, tmp_path):
        executor = BatchToolExecutor(
            session_dir=str(tmp_path),
            tools={"t": _MockTool("t")},
            allowed_tools={"t"},
        )
        summary = await executor.execute_templated(
            tool="t",
            from_file="/large_tool_results/nope.ndjson",
            args_template={},
            output_file="/large_tool_results/out.ndjson",
        )
        assert "error" in summary
        assert "not found" in summary["error"]

    @pytest.mark.asyncio
    async def test_templated_unauthorized_tool(self, tmp_path):
        with open(os.path.join(str(tmp_path), "rows.ndjson"), "w") as f:
            f.write('{"x": 1}\n')

        executor = BatchToolExecutor(
            session_dir=str(tmp_path),
            tools={"allowed": _MockTool("allowed")},
            allowed_tools={"allowed"},
        )
        summary = await executor.execute_templated(
            tool="unauthorized",
            from_file="/large_tool_results/rows.ndjson",
            args_template={},
            output_file="/large_tool_results/out.ndjson",
        )
        assert "Unauthorized" in summary["error"]

    @pytest.mark.asyncio
    async def test_templated_row_error_doesnt_kill_batch(self, tmp_path):
        with open(os.path.join(str(tmp_path), "rows.ndjson"), "w") as f:
            f.write('{"original_vs": "ns/a"}\n')
            f.write('{"different_key": "x"}\n')  # missing original_vs
            f.write('{"original_vs": "ns/c"}\n')

        executor = BatchToolExecutor(
            session_dir=str(tmp_path),
            tools={"yaml_tool": _MockTool("yaml_tool")},
            allowed_tools={"yaml_tool"},
        )
        summary = await executor.execute_templated(
            tool="yaml_tool",
            from_file="/large_tool_results/rows.ndjson",
            args_template={"name": "${original_vs|split:/:1}"},
            output_file="/large_tool_results/out.ndjson",
        )
        assert summary["succeeded"] == 2
        assert summary["templated"]["rendered"] == 2
        assert len(summary["templated"]["template_errors"]) == 1
        assert summary["templated"]["template_errors"][0]["row_idx"] == 1

    @pytest.mark.asyncio
    async def test_templated_with_result_path_chains(self, tmp_path):
        """Templated mode + result_path: each rendered call's result is also flattened."""
        with open(os.path.join(str(tmp_path), "rows.ndjson"), "w") as f:
            f.write('{"host": "a"}\n')
            f.write('{"host": "b"}\n')

        class _FanOutTool:
            name = "fan"

            async def ainvoke(self, args):
                # each call returns 2 inner items
                return json.dumps(
                    {
                        "data": {
                            "items": [
                                {"host": args["host"], "k": "x"},
                                {"host": args["host"], "k": "y"},
                            ]
                        }
                    }
                )

        executor = BatchToolExecutor(
            session_dir=str(tmp_path),
            tools={"fan": _FanOutTool()},
            allowed_tools={"fan"},
        )
        summary = await executor.execute_templated(
            tool="fan",
            from_file="/large_tool_results/rows.ndjson",
            args_template={"host": "${host}"},
            output_file="/large_tool_results/out.ndjson",
            result_path="data.items",
        )
        assert summary["rows_emitted"] == 4  # 2 calls × 2 items
        disk = os.path.join(str(tmp_path), "out.ndjson")
        rows = _read_ndjson(disk)
        hosts = [r["item"]["host"] for r in rows]
        assert hosts.count("a") == 2
        assert hosts.count("b") == 2
