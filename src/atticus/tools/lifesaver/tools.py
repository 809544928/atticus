"""LangChain tools exposed to the Experiment Harness assistant.

These wrappers let the harness LLM probe atticus-lifesaver while talking
to the user, so it can produce an EXPERIMENT_PATCH that references real
datasources / kinds / models — never made up.

Scope:
- Read-only or stateless (validate_experiment_spec doesn't write).
- Each tool returns a JSON-serialised string for clean chat rendering.
- Errors are surfaced as ``status: error`` instead of raising.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Optional

from pydantic import BaseModel, Field

from atticus.infra.request_context import get_request_context
from atticus.tools.adapters.langchain import to_langchain_list
from atticus.tools.base import ToolDef
from atticus.tools.lifesaver.client import LifesaverApiError, get_lifesaver_client

logger = logging.getLogger(__name__)


# ── Response helpers ──────────────────────────────────────────────────
def _ok(payload: Any) -> str:
    return json.dumps({"status": "ok", "data": payload}, ensure_ascii=False)


def _err(message: str, *, code: str = "error") -> str:
    return json.dumps({"status": "error", "code": code, "message": message}, ensure_ascii=False)


def _read_cookie() -> str:
    """Pull upstream_cookie from request_context (chat.py injects it)."""
    ctx = get_request_context()
    if ctx and isinstance(ctx.context, dict):
        return str(ctx.context.get("upstream_cookie") or "").strip()
    return ""


# ── 1) get_experiment_options ────────────────────────────────────────


class GetExperimentOptionsInput(BaseModel):
    """List dropdown options and datasource sampling guides served by lifesaver."""


async def _get_experiment_options() -> str:
    client = get_lifesaver_client()
    cookie = _read_cookie()
    try:
        body = await client.get_options(cookie=cookie or None)
    except LifesaverApiError as e:
        return _err(str(e), code="lifesaver_error")
    return _ok(body)


# ── 2) try_sample_preview ────────────────────────────────────────────


class TimeRangeInput(BaseModel):
    start: str = Field(..., description="ISO-8601 start, e.g. 2026-01-01T00:00:00Z")
    end: str = Field(..., description="ISO-8601 end, e.g. 2026-01-02T00:00:00Z")


class MetadataFilterInput(BaseModel):
    key: str = Field(..., description="Metadata field name, e.g. 'agent_name', 'totalCost'")
    operator: str = Field(
        default="eq", description="eq / ne / gt / lt / gte / lte / contains / not_contains"
    )
    value: Any = Field(..., description="Value to compare against")


class TrySamplePreviewInput(BaseModel):
    """Profile records from a datasource using the given filter set."""

    datasource: str = Field(
        ..., description="Datasource name from get_experiment_options.datasources"
    )
    include_tags: list[str] = Field(default_factory=list)
    exclude_tags: list[str] = Field(default_factory=list)
    metadata_filters: list[MetadataFilterInput] = Field(default_factory=list)
    time_range: Optional[TimeRangeInput] = Field(
        default=None,
        description="Optional ISO-8601 window; defaults to last 7 days",
    )


async def _try_sample_preview(
    datasource: str,
    include_tags: Optional[list[str]] = None,
    exclude_tags: Optional[list[str]] = None,
    metadata_filters: Optional[list[Any]] = None,
    time_range: Optional[Any] = None,
) -> str:
    client = get_lifesaver_client()
    payload: dict[str, Any] = {
        "datasource": datasource,
        "include_tags": list(include_tags or []),
        "exclude_tags": list(exclude_tags or []),
        "metadata_filters": [
            m if isinstance(m, dict) else m.model_dump(mode="json")
            for m in (metadata_filters or [])
        ],
    }
    if time_range:
        # Empty dict {} is intentionally treated as "not provided" → lifesaver default 7-day window.
        payload["time_range"] = (
            time_range if isinstance(time_range, dict) else time_range.model_dump(mode="json")
        )
    cookie = _read_cookie()
    try:
        body = await client.try_sample(payload, cookie=cookie or None)
    except LifesaverApiError as e:
        return _err(str(e), code="lifesaver_error")
    return _ok(body)


# ── 3) dry_run_evaluator ─────────────────────────────────────────────


class DryRunEvaluatorInput(BaseModel):
    """Three-step evaluator preview: load → select → execute."""

    datasource: str = Field(..., description="Datasource name")
    evaluator: dict[str, Any] = Field(
        ...,
        description="Inline evaluator config (kind/target/criterion/score_schema/...) — same shape as a single EvaluatorSpec",
    )
    query: dict[str, Any] = Field(
        default_factory=dict, description="SampleQuery: time_range, include_tags, etc."
    )
    record_id: Optional[str] = Field(
        default=None, description="Optional record_id to load directly instead of sampling"
    )


async def _dry_run_evaluator(
    datasource: str,
    evaluator: dict[str, Any],
    query: Optional[dict[str, Any]] = None,
    record_id: Optional[str] = None,
) -> str:
    client = get_lifesaver_client()
    payload: dict[str, Any] = {
        "datasource": datasource,
        "evaluator": evaluator or {},
        "query": query or {},
    }
    if record_id:
        payload["record_id"] = record_id
    cookie = _read_cookie()
    try:
        body = await client.dry_run_evaluator(payload, cookie=cookie or None)
    except LifesaverApiError as e:
        return _err(str(e), code="lifesaver_error")
    return _ok(body)


# ── 4) list_existing_experiments ─────────────────────────────────────


class ListExistingExperimentsInput(BaseModel):
    """List existing experiments. Use ONLY when the user explicitly references another experiment."""

    keyword: str = Field(
        ...,
        min_length=1,
        description="Required search keyword (name / id substring); refuses empty.",
    )
    datasource: Optional[str] = Field(default=None, description="Optional datasource filter")
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=10, ge=1, le=20)


async def _list_existing_experiments(
    keyword: str,
    datasource: Optional[str] = None,
    page: int = 1,
    page_size: int = 10,
) -> str:
    if not keyword or not keyword.strip():
        return _err(
            "keyword is required: only call this tool when the user explicitly references another experiment",
            code="invalid_args",
        )
    client = get_lifesaver_client()
    cookie = _read_cookie()
    try:
        body = await client.list_experiments(
            keyword=keyword.strip(),
            datasource=datasource,
            page=page,
            page_size=page_size,
            cookie=cookie or None,
        )
    except LifesaverApiError as e:
        return _err(str(e), code="lifesaver_error")
    return _ok(body)


# ── 5) validate_experiment_spec ──────────────────────────────────────


class ValidateExperimentSpecInput(BaseModel):
    """Round-trip validate an ExperimentSpec via the lifesaver /validate endpoint."""

    spec: dict[str, Any] = Field(
        ...,
        description="Full ExperimentSpec payload (datasource / sampler / evaluators / ...)",
    )


async def _validate_experiment_spec(spec: dict[str, Any]) -> str:
    client = get_lifesaver_client()
    cookie = _read_cookie()
    try:
        body = await client.validate_spec(spec or {}, cookie=cookie or None)
    except LifesaverApiError as e:
        return _err(str(e), code="lifesaver_error")
    return _ok(body)


# ── ToolDef registration ─────────────────────────────────────────────


def get_experiment_harness_tool_defs() -> list[ToolDef]:
    return [
        ToolDef(
            name="get_experiment_options",
            description=(
                "List dropdown options served by lifesaver: available datasources with "
                "description / sampling_guide / tag_guide / metadata_fields / supported "
                "targets and known fields, evaluator kinds, score data types, agreement "
                "methods, model options, and schema_guides for sampler / evaluators / "
                "calibrator_sampling_rule / agreement rules. Call this BEFORE choosing "
                "datasource, sampler tags, metadata_filters, evaluator target, evaluator kind, "
                "score_schema, calibrator strategy, agreement method, or model. tag_guide "
                "explains how tags are generated; real candidate tag values come from "
                "try_sample_preview.tag_facets."
            ),
            parameters=GetExperimentOptionsInput,
            handler=_get_experiment_options,
            concurrency_hint="read-only, safe to parallelize",
        ),
        ToolDef(
            name="try_sample_preview",
            description=(
                "Profile records matching the given filters. Returns matched_count, up to a "
                "few sample_records, tag_facets, metadata_facets, and warnings. Use this to "
                "discover real tags/metadata distributions and to confirm whether the sampler "
                "is too broad or too narrow. Call BEFORE finalising spec.sampler. Time range "
                "defaults to last 7 days."
            ),
            parameters=TrySamplePreviewInput,
            handler=_try_sample_preview,
            concurrency_hint="read-only",
        ),
        ToolDef(
            name="dry_run_evaluator",
            description=(
                "Three-step preview of an evaluator: load a record, run selectors, execute "
                "the evaluator. Use this BEFORE adding a new evaluator to spec.evaluators, "
                "so the prompt / score schema actually runs."
            ),
            parameters=DryRunEvaluatorInput,
            handler=_dry_run_evaluator,
            concurrency_hint="read-only",
        ),
        ToolDef(
            name="list_existing_experiments",
            description=(
                "Search existing experiments by keyword. ONLY call this when the user "
                "explicitly says 'reference experiment X' or 'similar to experiment Y' — "
                "never proactively. Empty keyword is rejected."
            ),
            parameters=ListExistingExperimentsInput,
            handler=_list_existing_experiments,
            concurrency_hint="read-only",
        ),
        ToolDef(
            name="validate_experiment_spec",
            description=(
                "Round-trip-validate an ExperimentSpec via the lifesaver /validate endpoint. "
                "Call this at the END of the harness flow once the user signals they're "
                "ready to save, to surface schema / consistency errors before they hit save."
            ),
            parameters=ValidateExperimentSpecInput,
            handler=_validate_experiment_spec,
            concurrency_hint="read-only",
        ),
    ]


async def build_experiment_harness_tools() -> list[Any]:
    """Build LangChain StructuredTool list for the Experiment Harness coordinator."""
    return to_langchain_list(get_experiment_harness_tool_defs())
