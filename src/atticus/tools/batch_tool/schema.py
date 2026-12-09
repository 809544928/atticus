"""Pydantic models for batch_tool_call tool input validation."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator


class ToolCallSpec(BaseModel):
    """A single tool invocation specification."""

    tool: str = Field(description="Tool name to invoke (must be in the agent's allowed tool list)")
    args: dict = Field(default_factory=dict, description="Arguments to pass to the tool")


class BatchToolCallInput(BaseModel):
    """Input schema for the batch_tool_call tool.

    Two mutually-exclusive modes:

    - **Explicit**: provide ``calls`` directly.
    - **Templated**: provide ``tool`` + ``from_file`` + ``args_template``; the
      executor reads NDJSON rows from ``from_file`` and renders one call per
      row by substituting ``${field|filter:arg}`` expressions in
      ``args_template``.
    """

    # Explicit mode
    calls: list[ToolCallSpec] | None = Field(
        default=None,
        description="Explicit list of tool calls (mutually exclusive with templated mode)",
    )

    # Templated mode
    tool: str | None = Field(
        default=None,
        description="Templated mode: tool name to invoke once per row in from_file",
    )
    from_file: str | None = Field(
        default=None,
        description=(
            "Templated mode: virtual path to NDJSON file whose rows drive the batch. "
            "Each line becomes one call. Must start with /large_tool_results/."
        ),
    )
    args_template: dict | None = Field(
        default=None,
        description=(
            "Templated mode: args dict whose string values may contain "
            "${field} or ${field|filter:arg:arg|filter:arg} expressions referencing row fields "
            "(use `|` to chain filters and `:` to separate filter args). "
            "Literal (non-${}) values pass through unchanged."
        ),
    )

    # Common
    output_file: str = Field(
        default="",
        description=(
            'Virtual path for the NDJSON results file, e.g. "/large_tool_results/my-results.ndjson". '
            "Must start with /large_tool_results/. If empty, an auto-generated name is used."
        ),
    )
    append: bool = Field(
        default=False,
        description="If true, append results to an existing file (useful for pagination). If false, overwrite.",
    )
    mode: Literal["concurrent", "sequential"] = Field(
        default="concurrent",
        description=(
            'Execution mode. "concurrent" (default) runs calls in parallel with retry; '
            '"sequential" runs calls strictly one-by-one in order (use for paginated APIs that forbid concurrency).'
        ),
    )
    result_path: str | None = Field(
        default=None,
        description=(
            "Optional dotted path applied to each call's result to extract the payload. "
            'Example: "result.body.list". '
            "If the extracted value is a list, write one NDJSON row per item (auto-flattens "
            "paginated wrappers). If a dict/scalar, write one row with the value under `item`. "
            "If the path is missing, write an error row. "
            "When omitted, the full raw result is written under `result` as before."
        ),
    )

    @model_validator(mode="after")
    def _validate_mode(self) -> "BatchToolCallInput":
        explicit = self.calls is not None
        templated = any(v is not None for v in (self.tool, self.from_file, self.args_template))

        if explicit and templated:
            raise ValueError(
                "batch_tool_call: cannot mix explicit 'calls' with templated "
                "'tool'/'from_file'/'args_template' — choose one mode."
            )
        if not explicit and not templated:
            raise ValueError(
                "batch_tool_call: must provide either 'calls' (explicit mode) or "
                "'tool'+'from_file'+'args_template' (templated mode)."
            )
        if templated:
            missing = [
                k
                for k, v in (
                    ("tool", self.tool),
                    ("from_file", self.from_file),
                    ("args_template", self.args_template),
                )
                if v is None
            ]
            if missing:
                raise ValueError(
                    f"batch_tool_call: templated mode requires all of tool/from_file/args_template; "
                    f"missing: {', '.join(missing)}"
                )
        if explicit and len(self.calls or []) == 0:
            raise ValueError("batch_tool_call: 'calls' must contain at least one entry")
        return self
