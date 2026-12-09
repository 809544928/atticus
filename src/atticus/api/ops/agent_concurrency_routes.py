"""Agent 并发可观测性接口。"""

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from atticus.infra.auth import CurrentUser, get_current_user
from atticus.infra.trace_lifecycle import get_agent_concurrency_snapshot
from atticus.models.common_schemas import StatusInfo

router = APIRouter(prefix="/atticus/ops", tags=["ops"])


class TraceDetail(BaseModel):
    traceId: str
    source: str
    podId: str
    startedAt: int
    status: str = "running"


class AgentConcurrencyItem(BaseModel):
    agentName: str
    running: int
    limit: int
    traces: list[TraceDetail] = []


class AgentConcurrencyBody(BaseModel):
    agents: list[AgentConcurrencyItem]


class AgentConcurrencyResponse(BaseModel):
    status: StatusInfo
    body: AgentConcurrencyBody | None = None


@router.get("/agent-concurrency", response_model=AgentConcurrencyResponse)
async def get_agent_concurrency(
    current_user: CurrentUser = Depends(get_current_user),
) -> AgentConcurrencyResponse:
    """获取各 Agent 当前并发运行数与上限快照。"""
    snapshot = await get_agent_concurrency_snapshot()
    agents = [AgentConcurrencyItem(**item) for item in snapshot]
    return AgentConcurrencyResponse(
        status=StatusInfo.success(),
        body=AgentConcurrencyBody(agents=agents),
    )
