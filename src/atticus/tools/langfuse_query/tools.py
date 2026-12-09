"""Langfuse query tools for the Quality-Risk Analyst Agent.

Two analysis tools + one audit-log tool:

- ``langfuse_get_trace``: tRPC ``traces.byIdWithObservationsAndScores``.
  Returns trace metadata + full observations skeleton (server already strips
  observations' large input/output/metadata). Handles small (~85 obs) and
  large (605+ obs) traces identically — the 80 MB public-API failure mode is
  avoided entirely.
- ``langfuse_get_observation``: tRPC ``observations.byId``. Returns a single
  observation with full input/output (trimmed client-side).
- ``record_triage_result``: Lightweight audit tool. The Agent calls this at
  the end of Stage A; we don't mutate anything — the tool-call entry in
  request_logs is the audit trail.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Optional

import httpx
from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from atticus.tools.langfuse_query.client import (
    LangfuseClientError,
    LangfuseTRPCNotConfigured,
    LangfuseTRPCUnauthorized,
    get_langfuse_client,
)

logger = logging.getLogger(__name__)

# Tool payload cap — upstream LLMs generally deal well with <~300KB strings,
# but our observation-heavy payloads (605 obs, ~1.5MB) need guardrailing.
_MAX_TOOL_RESULT_CHARS = 1_500_000


def _truncate(text: str, max_chars: int = _MAX_TOOL_RESULT_CHARS) -> str:
    if len(text) > max_chars:
        return text[:max_chars] + "\n... [tool output truncated]"
    return text


def _to_json(data: Any) -> str:
    try:
        return _truncate(json.dumps(data, ensure_ascii=False, default=str))
    except Exception:
        return _truncate(str(data))


def _error_json(reason: str, detail: str = "") -> str:
    return json.dumps({"error": reason, "detail": detail}, ensure_ascii=False)


# ---------------------------------------------------------------------------
# langfuse_get_trace
# ---------------------------------------------------------------------------


class GetTraceInput(BaseModel):
    trace_id: str = Field(
        ..., description="Langfuse trace ID to fetch (full trace + observations skeleton)."
    )


_OBSERVATION_KEEP_FIELDS = (
    "id",
    "name",
    "type",
    "parentObservationId",
    "startTime",
    "endTime",
    "latency",
    "level",
    "statusMessage",
    "model",
    "usage",
    "calculatedTotalCost",
    "calculatedInputCost",
    "calculatedOutputCost",
)


def _slim_observation(obs: dict[str, Any]) -> dict[str, Any]:
    """Keep only the skeleton fields on an observation (defensive; server already drops most)."""
    if not isinstance(obs, dict):
        return {}
    out: dict[str, Any] = {k: obs.get(k) for k in _OBSERVATION_KEEP_FIELDS if k in obs}
    return out


async def _get_trace(trace_id: str) -> str:
    """Fetch one trace + observations via tRPC. Large traces (>80MB) work here."""
    trace_id = (trace_id or "").strip()
    if not trace_id:
        return _error_json("invalid_input", "trace_id is required")

    client = get_langfuse_client()
    if client is None:
        return _error_json("not_configured", "Langfuse host is not configured")

    try:
        raw = await client.trpc_get_trace_with_observations(trace_id)
    except LangfuseTRPCNotConfigured as e:
        return _error_json("trpc_not_configured", str(e))
    except LangfuseTRPCUnauthorized as e:
        logger.warning("langfuse_get_trace unauthorized: %s", e)
        return _error_json("trpc_unauthorized", str(e))
    except LangfuseClientError as e:
        logger.warning("langfuse_get_trace failed: %s", e)
        return _error_json("trpc_error", str(e))
    except Exception as e:
        logger.exception("langfuse_get_trace unexpected error for trace_id=%s", trace_id)
        return _error_json("unexpected_error", str(e))

    trace = raw.get("trace") or {}
    observations_raw = raw.get("observations") or []
    scores = raw.get("scores") or []

    # Slim observations defensively and sort by start time for stable Agent reasoning.
    observations = [_slim_observation(o) for o in observations_raw if isinstance(o, dict)]
    observations.sort(key=lambda o: o.get("startTime") or "")

    result: dict[str, Any] = {
        "trace": trace,
        "observations_count": len(observations),
        "observations": observations,
        "scores": scores,
    }

    # When very many observations, surface quick top-N indices so the Agent
    # doesn't have to re-sort the whole list (and so the token weight of
    # scanning through 605 JSON objects is less of a trap).
    if len(observations) > 200:

        def _safe_float(v: Any) -> float:
            try:
                return float(v)
            except (TypeError, ValueError):
                return 0.0

        by_latency = sorted(
            observations,
            key=lambda o: _safe_float(o.get("latency")),
            reverse=True,
        )[:10]
        by_cost = sorted(
            observations,
            key=lambda o: _safe_float(o.get("calculatedTotalCost")),
            reverse=True,
        )[:10]
        errors = [o for o in observations if (o.get("level") or "") == "ERROR"][:20]
        result["top_slow_observation_ids"] = [o.get("id") for o in by_latency]
        result["top_cost_observation_ids"] = [o.get("id") for o in by_cost]
        result["error_observation_ids"] = [o.get("id") for o in errors]

    return _to_json(result)


# ---------------------------------------------------------------------------
# langfuse_get_observation
# ---------------------------------------------------------------------------


class GetObservationInput(BaseModel):
    observation_id: str = Field(
        ..., description="Langfuse observation ID to fetch (full input/output, trimmed)."
    )
    trace_id: Optional[str] = Field(
        default=None,
        description="Optional parent trace ID; helps tRPC route the lookup. Pass it when known.",
    )


async def _get_observation(observation_id: str, trace_id: Optional[str] = None) -> str:
    observation_id = (observation_id or "").strip()
    if not observation_id:
        return _error_json("invalid_input", "observation_id is required")

    client = get_langfuse_client()
    if client is None:
        return _error_json("not_configured", "Langfuse host is not configured")

    try:
        obs = await client.trpc_get_observation(observation_id, trace_id=trace_id)
    except LangfuseTRPCNotConfigured as e:
        return _error_json("trpc_not_configured", str(e))
    except LangfuseTRPCUnauthorized as e:
        logger.warning("langfuse_get_observation unauthorized: %s", e)
        return _error_json("trpc_unauthorized", str(e))
    except LangfuseClientError as e:
        logger.warning("langfuse_get_observation failed: %s", e)
        return _error_json("trpc_error", str(e))
    except Exception as e:
        logger.exception("langfuse_get_observation unexpected error for obs=%s", observation_id)
        return _error_json("unexpected_error", str(e))

    return _to_json(obs)


# ---------------------------------------------------------------------------
# langfuse_get_session
# ---------------------------------------------------------------------------


class GetSessionInput(BaseModel):
    session_id: str = Field(
        ..., description="Langfuse session ID to look up (returns session info + trace list)."
    )


_SESSION_TRACE_KEEP_FIELDS = (
    "id",
    "name",
    "userId",
    "timestamp",
    "latency",
    "totalCost",
    "tags",
    "level",
)


async def _get_session(session_id: str) -> str:
    """Fetch one session via Public API, returning session info + slim trace list."""
    session_id = (session_id or "").strip()
    if not session_id:
        return _error_json("invalid_input", "session_id is required")

    client = get_langfuse_client()
    if client is None:
        return _error_json("not_configured", "Langfuse host is not configured")

    try:
        raw = await client.get_session(session_id)
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 404:
            return _error_json("not_found", f"Session {session_id} not found")
        logger.warning("langfuse_get_session failed: %s", e)
        return _error_json("api_error", str(e))
    except Exception as e:
        logger.exception("langfuse_get_session unexpected error for session=%s", session_id)
        return _error_json("unexpected_error", str(e))

    traces_raw = raw.get("traces") or []
    traces_slim = []
    for t in traces_raw:
        if not isinstance(t, dict):
            continue
        slim = {k: t.get(k) for k in _SESSION_TRACE_KEEP_FIELDS if k in t}
        traces_slim.append(slim)
    traces_slim.sort(key=lambda t: t.get("timestamp") or "", reverse=True)

    result: dict[str, Any] = {
        "session_id": raw.get("id") or session_id,
        "created_at": raw.get("createdAt"),
        "trace_count": len(traces_slim),
        "traces": traces_slim,
    }
    return _to_json(result)


# ---------------------------------------------------------------------------
# record_triage_result (audit-only)
# ---------------------------------------------------------------------------


class TriageCaseInput(BaseModel):
    ticket_id: str = Field(..., description="Candidate ticket_id (trace_id or session_id).")
    category: str = Field(
        "",
        description=(
            "静态桶标签，仅作为 Stage A 的去重/选代表锚点，**不是最终业务分类**。"
            "必须从以下枚举选一个（对齐 RiskType）："
            "long_trace / long_tool_call / long_generation / high_cost_trace / high_cost_session / trace_failed。"
            "最终业务根因分类在 Stage C 报告中由 LLM 基于证据重新归纳。"
        ),
    )
    reason: str = Field("", description="One-sentence reason explaining the triage decision.")
    same_category_sample_ids: list[str] = Field(
        default_factory=list,
        description=(
            "只在 worthy_cases 中使用：与该 representative 同类、不再深入分析的其他候选 ticket_id。"
            "这些 case 会在最终报告中作为同类 samples 简要列出。"
        ),
    )


class RecordTriageResultInput(BaseModel):
    worthy_cases: list[TriageCaseInput] = Field(
        default_factory=list,
        description=(
            "每个 category 里只挑一个 representative 放进这里做深度分析；"
            "其余同类候选请放到该 representative 的 same_category_sample_ids。"
        ),
    )
    dropped_cases: list[TriageCaseInput] = Field(
        default_factory=list,
        description="Candidates consciously excluded (duplicates, known issues, clear false positives).",
    )


async def _record_triage_result(
    worthy_cases: list[dict[str, Any]] | None = None,
    dropped_cases: list[dict[str, Any]] | None = None,
) -> str:
    """Echo the triage decision so the tool call is captured in request_log messages.

    This tool has no side effects — its purpose is *only* to produce an
    auditable entry in the Agent's message trace. Downstream code parses the
    request_log messages to extract ``triage_result`` for the scan metadata.
    """
    worthy = list(worthy_cases or [])
    dropped = list(dropped_cases or [])
    summary = {
        "status": "recorded",
        "worthy_count": len(worthy),
        "dropped_count": len(dropped),
        "worthy_cases": worthy,
        "dropped_cases": dropped,
    }
    logger.info(
        "langfuse triage recorded: worthy=%d dropped=%d",
        len(worthy),
        len(dropped),
    )
    return _to_json(summary)


# ---------------------------------------------------------------------------
# StructuredTool wrappers
# ---------------------------------------------------------------------------


langfuse_get_trace = StructuredTool.from_function(
    name="langfuse_get_trace",
    description=(
        "获取一条 Langfuse trace 的元数据与全部 observations 骨架（type/latency/cost/level/parentId 等，"
        "不含 input/output/metadata 大字段，由服务端裁剪）。"
        "用于 Stage A 概览判断：哪些 observation 慢/贵/ERROR，链路结构是否异常。"
        "大 trace（>200 observations）会附带 top_slow_observation_ids / top_cost_observation_ids /"
        " error_observation_ids 速查索引。"
        "\n\n若返回 error.trpc_unauthorized，说明 Langfuse 管理员 session token 已失效，应立即停止并在报告中标注。"
    ),
    func=lambda **kwargs: None,
    coroutine=_get_trace,
    args_schema=GetTraceInput,
)


langfuse_get_observation = StructuredTool.from_function(
    name="langfuse_get_observation",
    description=(
        "获取单条 Langfuse observation 的完整详情（含 input/output/metadata，超过 8000 字符会被截断，"
        "附带 input_truncated / input_original_size 等元数据字段）。"
        "用于 Stage B 深度分析：在 Stage A 的骨架上定位可疑 observation 后，再拉取完整内容。"
        "\n\n参数："
        "\n- observation_id: 必填，要查看的 observation id；"
        "\n- trace_id: 可选，所属 trace id，传入可帮助路由。"
    ),
    func=lambda **kwargs: None,
    coroutine=_get_observation,
    args_schema=GetObservationInput,
)


langfuse_get_session = StructuredTool.from_function(
    name="langfuse_get_session",
    description=(
        "获取一个 Langfuse session 的概要信息及其包含的所有 traces 列表。"
        "返回 session_id、created_at、trace_count 以及每条 trace 的 id/name/userId/timestamp/"
        "latency/totalCost/tags/level 等骨架信息（按时间倒序）。"
        "用于分析高额 Session 时先查看 session 全貌，然后对可疑 trace 使用 langfuse_get_trace 深入。"
        "\n\n参数：session_id — Langfuse session ID。"
    ),
    func=lambda **kwargs: None,
    coroutine=_get_session,
    args_schema=GetSessionInput,
)


record_triage_result = StructuredTool.from_function(
    name="record_triage_result",
    description=(
        "在 Stage A 结束时**必须调用**一次，记录对候选 cases 的分诊结论。"
        "worthy_cases 是需要在 Stage B 深入分析的 case，dropped_cases 是已确定不分析的 case（如重复/已知/指标刚超阈）。"
        "本工具无副作用，作用是在对话轨迹中留下结构化审计数据。"
    ),
    func=lambda **kwargs: None,
    coroutine=_record_triage_result,
    args_schema=RecordTriageResultInput,
)
