"""API routes for business-level queries (biz names, feedback, etc.)."""

import logging

from fastapi import APIRouter
from pydantic import BaseModel, Field

from atticus.infra.agent_config_store import AgentConfigStore
from atticus.infra.database import RequestLogStore
from atticus.models.common_schemas import StatusInfo

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/atticus/biz", tags=["biz"])


# ---------- Response / Request models ----------


class ListBizNamesBody(BaseModel):
    data: list[str] = Field(default_factory=list)


class ListBizNamesResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: ListBizNamesBody = Field(default_factory=ListBizNamesBody)


class FeedbackRequest(BaseModel):
    traceId: str = Field(..., description="Trace ID of the request to give feedback on")
    feedback: str = Field(
        "useful",
        description=(
            "Feedback type. 取值:"
            " 'useful'(有用) / 'not_useful'(无用) / 'none' 或空字符串(取消反馈)"
        ),
    )


class FeedbackResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)


# ---------- Endpoints ----------


@router.get("/listBizNames", response_model=ListBizNamesResponse)
async def list_biz_names() -> ListBizNamesResponse:
    """Return all agent_name values from agent_config collection."""
    try:
        store = AgentConfigStore()
        configs = await store.list_configs(limit=500)
        names = sorted({c["agent_name"] for c in configs if c.get("agent_name")})

        return ListBizNamesResponse(
            status=StatusInfo.success(),
            body=ListBizNamesBody(data=names),
        )
    except Exception as e:
        logger.error("Failed to list biz names: %s", e, exc_info=True)
        return ListBizNamesResponse(
            status=StatusInfo.error(str(e)),
        )


_ALLOWED_FEEDBACK_VALUES = {"useful", "not_useful", "none", ""}


@router.post("/feedback", response_model=FeedbackResponse)
async def submit_feedback(req: FeedbackRequest) -> FeedbackResponse:
    """Record user feedback for a specific trace.

    Allowed feedback values: useful / not_useful / none(or empty, 取消反馈).
    """
    normalized = (req.feedback or "").strip().lower()
    if normalized not in _ALLOWED_FEEDBACK_VALUES:
        return FeedbackResponse(
            status=StatusInfo.error(
                "feedback 取值非法，允许: useful / not_useful / none"
            ),
        )
    try:
        store = RequestLogStore()
        ok = await store.update_feedback(trace_id=req.traceId, feedback=normalized)
        if not ok:
            return FeedbackResponse(status=StatusInfo.error("Trace not found"))
        return FeedbackResponse(status=StatusInfo.success())
    except Exception as e:
        logger.error("Failed to submit feedback: %s", e, exc_info=True)
        return FeedbackResponse(status=StatusInfo.error(str(e)))
