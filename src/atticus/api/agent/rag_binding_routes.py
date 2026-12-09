"""Phase 2.5: atticus 页面"绑定企微机器人"按钮的后端 thin proxy。

将企微机器人凭证 + Atticus agent 路由信息，一次性转发给 rag `/api/bot-agent/*`；
这是 Atticus 页面运营心智模型的"一站式"——不需要跳到 rag 后台先建凭证再回来挂路由。

- 前端凭 chidori 登录态调用（`get_current_user`），后端补 `applicant=current_user.mail` 后转发。
- rag 侧 `/api/bot-agent/*` 已启用**用户态 cookie 鉴权**（与 atticus admin 同一套登录
  cookie）。本 proxy 会把进来的请求 cookie **原样透传**给 rag（``_extract_cookie`` →
  ``RagClient(..., cookie=...)``）；否则 rag 会把缺 cookie 的调用拦成登录/401 响应，
  atticus 侧表现为 ``rag error ... biz_code=None``。用户身份审计信息在 rag 那边落成
  `applicant` 字段。
- agent 存在性预检：拒绝对不存在的 Atticus agent 建路由，防止死引用。

响应约定：
- 所有 endpoint 一律返回 HTTP 200，业务成败通过 ``status.code`` 表达（对齐 atticus
  项目 `{status:{code,detail}, body:{...}}` 全局响应契约，前端 `@yqg/resource`
  层会根据 ``status.code != 0`` 触发 reject）。
"""

import logging
from typing import Any, Optional

from fastapi import APIRouter, Depends, Path, Request
from pydantic import BaseModel, Field

from atticus.infra.agent_config_store import AgentConfigStore
from atticus.infra.auth import CurrentUser, get_current_user
from atticus.infra.rag_client import (
    RagClient,
    RagClientError,
    WechatBotCredentials,
    build_default_client,
)
from atticus.models.common_schemas import BizCode, StatusInfo

_ATTICUS_PROVIDER = "atticus"
# rag 侧 category_bot_config.category（占位符）。所有 atticus agent 共用同一 category，
# 靠 bot_code 区分。rag 运维需要在 category_registry 表里预注册这个值一次；
# 之后无需按 agent 配置化。
_ATTICUS_CATEGORY = "atticus"
_AGENT_NAME_PATH_DESC = "Atticus agent 唯一名称"

# 1:1 冲突用一个专门的业务码，前端能精确识别（而不是靠 detail 关键字模糊匹配）。
# 数值段与 common_schemas.BizCode 里 10020~10030 的语义域对齐（"业务前置校验失败"类）。
BIZ_CODE_AGENT_BOT_ALREADY_BOUND = 10030
# rag 服务本身不可达 / rag 5xx / 未配置 rag_endpoint：前端可据此触发"服务暂不可用"降级 UI。
BIZ_CODE_RAG_UNAVAILABLE = 10031

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/atticus/agent/config", tags=["agent-rag-binding"])

_MAX_AGENT_NAME_LEN = 128
_MAX_BOT_CODE_LEN = 128


# ────────────────────────── 请求 / 响应模型 ──────────────────────────


class BindWechatBotRequest(BaseModel):
    """
    企微凭证 + 可选 bot_code。所有字段的详细语义见 rag 侧
    {@code CategoryBotConfigRecord}。category 在 atticus 侧固化为常量
    ``_ATTICUS_CATEGORY``，不再作为请求字段。
    """

    token: str = Field(..., min_length=1, description="企微 token")
    encoding_aes_key: str = Field(..., min_length=1, description="企微 encodingAesKey")
    corp_id: str = Field(
        default="",
        description="企微 corpID（可选）。入向消息解密不需要 corpID，"
        "前端一般传空字符串；仅当运营需要下发消息时才必需。",
    )
    bot_code: Optional[str] = Field(
        default=None,
        description="rag 侧 category_bot_config.bot_code，同时是回调 URL 的 path 参数。"
        "缺省 atticus_{agent_name}。",
    )


class UnbindWechatBotRequest(BaseModel):
    bot_code: str = Field(..., min_length=1)
    delete_bot: bool = Field(
        default=False,
        description="false（默认）=仅解 agent 绑定，凭证保留；true=连凭证一起删。",
    )


class BindWechatBotBody(BaseModel):
    bot_code: Optional[str] = None
    callback_url: Optional[str] = Field(
        default=None,
        description="供运营复制到企微机器人后台的 callback URL；未连通企微时消息进不来。",
    )
    record: Optional[dict[str, Any]] = Field(
        default=None,
        description="rag 侧写回的完整 category_bot_config 记录。",
    )


class BindWechatBotResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: Optional[BindWechatBotBody] = None


class UnbindWechatBotBody(BaseModel):
    ok: bool = False


class UnbindWechatBotResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: Optional[UnbindWechatBotBody] = None


class ListWechatBotBindingsBody(BaseModel):
    # 字段名刻意用 ``bindings`` 而非 ``list``——后者会与内建 ``list`` 冲突，
    # Pydantic 求值 ``list[dict[str, Any]]`` 时会拿到 FieldInfo 抛 TypeError。
    bindings: list[dict[str, Any]] = Field(default_factory=list)


class ListWechatBotBindingsResponse(BaseModel):
    status: StatusInfo = Field(default_factory=StatusInfo)
    body: Optional[ListWechatBotBindingsBody] = None


# ────────────────────────── 内部工具 ──────────────────────────


# 与 alert_analysis / mcp_proxy / skill_proxy 一致：优先用前端手动放的
# X-Prod-Admin-Cookie（测试环境跨域时用），否则取浏览器原生 Cookie 头。
_HEADER_UPSTREAM_COOKIE = "X-Prod-Admin-Cookie"


def _extract_cookie(request: Request) -> Optional[str]:
    """取出要透传给 rag 的用户态 cookie；两个来源都没有时返回 None。"""
    return (
        request.headers.get(_HEADER_UPSTREAM_COOKIE)
        or request.headers.get("cookie")
        or request.headers.get("Cookie")
    )


def _default_bot_code(agent_identifier: str) -> str:
    return f"atticus_{agent_identifier}"


def _agent_name_valid(agent_name: str) -> bool:
    name = (agent_name or "").strip()
    return 0 < len(name) <= _MAX_AGENT_NAME_LEN


def _bot_code_valid(bot_code: str) -> bool:
    code = (bot_code or "").strip()
    return 0 < len(code) <= _MAX_BOT_CODE_LEN


def _rag_error_to_biz(e: RagClientError) -> tuple[int, str]:
    """把 rag 侧错误统一映射成 atticus 业务码 + detail。

    - rag 业务码非 0（category/provider 参数问题等） → PARAM_ERROR
    - rag 5xx / 网络失败 / 未配置 rag_endpoint → RAG_UNAVAILABLE
    - rag 4xx（理论上 rag 现在无鉴权，不太该出现）→ INTERNAL_ERROR
    """
    if e.biz_code is not None and e.biz_code != 0:
        return BizCode.PARAM_ERROR, f"rag rejected: {e}"
    if e.http_status is None or e.http_status >= 500:
        return BIZ_CODE_RAG_UNAVAILABLE, f"rag unavailable: {e}"
    return BizCode.INTERNAL_ERROR, f"rag error: {e}"


def _err(code: int, detail: str) -> StatusInfo:
    return StatusInfo.error(detail, code)


async def _resolve_rag_client() -> tuple[Optional[RagClient], Optional[StatusInfo]]:
    """尝试构建 rag client；未配置 rag_endpoint 时不抛异常，而是返回 error status
    让上层 route handler 走标准 `{status, body}` 响应路径（避免走到 FastAPI
    异常 handler 拿到"HTTP 200 但 status.code!=0"之外的响应结构）。
    """
    try:
        return build_default_client(), None
    except RagClientError as e:
        return None, _err(BIZ_CODE_RAG_UNAVAILABLE, f"rag not configured: {e}")


# ────────────────────────── Endpoints ──────────────────────────


@router.post(
    "/{agent_name}/rag-bind",
    response_model=BindWechatBotResponse,
    summary="绑定企微机器人到该 Atticus agent（一站式：写凭证 + 挂路由）",
)
async def bind_rag(
    req: BindWechatBotRequest,
    request: Request,
    agent_name: str = Path(..., description=_AGENT_NAME_PATH_DESC),
    current_user: CurrentUser = Depends(get_current_user),
) -> BindWechatBotResponse:
    if not _agent_name_valid(agent_name):
        return BindWechatBotResponse(
            status=_err(BizCode.PARAM_ERROR, f"invalid agent_name: {agent_name!r}")
        )

    store = AgentConfigStore()
    # MongoDB 未配置时 get_config() 会静默返回 None，若不预先区分就会把
    # 「基础设施未配置」误报成「agent 不存在」，让运营排查方向跑偏。
    # 与同项目 get_agent_sop_config 保持一致：优先给出 INTERNAL_ERROR。
    if store.db is None:
        return BindWechatBotResponse(
            status=_err(BizCode.INTERNAL_ERROR, "Atticus MongoDB 未配置，无法校验 agent")
        )
    agent_doc = await store.get_config(agent_name)
    if not agent_doc:
        return BindWechatBotResponse(
            status=_err(BizCode.PARAM_ERROR, f"agent '{agent_name}' 不存在")
        )

    bot_code = (req.bot_code or _default_bot_code(agent_name)).strip()
    if not _bot_code_valid(bot_code):
        return BindWechatBotResponse(
            status=_err(
                BizCode.PARAM_ERROR,
                f"invalid bot_code: {bot_code!r} (must be non-empty, len ≤ {_MAX_BOT_CODE_LEN})",
            )
        )

    rag, err = await _resolve_rag_client()
    if err is not None or rag is None:
        return BindWechatBotResponse(
            status=err or _err(BIZ_CODE_RAG_UNAVAILABLE, "rag unavailable")
        )

    cookie = _extract_cookie(request)

    # 1:1 预检：同一 agent 不允许绑定多个企微机器人。UI 层已隐藏"绑定"按钮，
    # 这里再拦一次防运营直接 curl 绕过。rag list 抖动时降级放行（rag 侧
    # `bot_code` UNIQUE 兜底 + `agent_identifier` 单值语义），不把 list 拉挂
    # 时的一次抖动放大成"所有绑定操作都 500"。
    try:
        existing = await rag.list_wechat_bots_by_agent(
            agent_identifier=agent_name, provider=_ATTICUS_PROVIDER, cookie=cookie
        )
    except RagClientError as e:
        logger.warning(
            "rag list precheck failed, skip 1:1 guard: agent=%s biz_code=%s http=%s err=%s",
            agent_name,
            e.biz_code,
            e.http_status,
            e,
        )
    else:
        if existing:
            existing_codes = [str(r.get("botCode", "")) for r in existing if r.get("botCode")]
            return BindWechatBotResponse(
                status=_err(
                    BIZ_CODE_AGENT_BOT_ALREADY_BOUND,
                    (
                        f"agent '{agent_name}' 已绑定企业微信机器人"
                        f"（botCode={existing_codes}），请先解绑后再绑定"
                    ),
                )
            )

    creds = WechatBotCredentials(
        corp_id=req.corp_id.strip(),
        token=req.token.strip(),
        encoding_aes_key=req.encoding_aes_key.strip(),
    )

    try:
        result = await rag.bind_wechat_bot(
            bot_code=bot_code,
            category=_ATTICUS_CATEGORY,
            credentials=creds,
            agent_identifier=agent_name,
            applicant=current_user.mail,
            provider=_ATTICUS_PROVIDER,
            cookie=cookie,
        )
    except RagClientError as e:
        logger.warning(
            "rag bind_wechat_bot failed: agent=%s bot=%s biz_code=%s http=%s err=%s",
            agent_name,
            bot_code,
            e.biz_code,
            e.http_status,
            e,
        )
        code, detail = _rag_error_to_biz(e)
        return BindWechatBotResponse(status=_err(code, detail))

    logger.info(
        "rag bind_wechat_bot ok: agent=%s bot=%s applicant=%s",
        agent_name,
        bot_code,
        current_user.mail,
    )
    return BindWechatBotResponse(
        status=StatusInfo.success(),
        body=BindWechatBotBody(
            bot_code=result.bot_code or bot_code,
            callback_url=result.callback_url,
            record=result.record,
        ),
    )


@router.post(
    "/{agent_name}/rag-unbind",
    response_model=UnbindWechatBotResponse,
    summary="解绑企微机器人对该 agent 的路由（可选连凭证一起删）",
)
async def unbind_rag(
    req: UnbindWechatBotRequest,
    request: Request,
    agent_name: str = Path(..., description=_AGENT_NAME_PATH_DESC),
    current_user: CurrentUser = Depends(get_current_user),
) -> UnbindWechatBotResponse:
    if not _agent_name_valid(agent_name):
        return UnbindWechatBotResponse(
            status=_err(BizCode.PARAM_ERROR, f"invalid agent_name: {agent_name!r}")
        )
    if not _bot_code_valid(req.bot_code):
        return UnbindWechatBotResponse(
            status=_err(
                BizCode.PARAM_ERROR,
                f"invalid bot_code: {req.bot_code!r} (must be non-empty, len ≤ {_MAX_BOT_CODE_LEN})",
            )
        )

    rag, err = await _resolve_rag_client()
    if err is not None or rag is None:
        return UnbindWechatBotResponse(
            status=err or _err(BIZ_CODE_RAG_UNAVAILABLE, "rag unavailable")
        )

    cookie = _extract_cookie(request)

    # 归属校验：拒绝对不属于路径中 agent 的 bot_code 发解绑指令，防止
    # 任何知道 bot_code 的用户借道其他 agent 的路由误解绑 / 恶意解绑。
    # list 抖动时**拒绝**放行（与 bind 的 1:1 预检刻意不同）：解绑是有明确
    # 破坏性副作用的操作，宁可让运营重试也不能让归属校验被"list 挂了"绕过。
    try:
        existing = await rag.list_wechat_bots_by_agent(
            agent_identifier=agent_name, provider=_ATTICUS_PROVIDER, cookie=cookie
        )
    except RagClientError as e:
        logger.warning(
            "rag list precheck failed for unbind, refuse to proceed: agent=%s bot=%s biz_code=%s http=%s err=%s",
            agent_name,
            req.bot_code,
            e.biz_code,
            e.http_status,
            e,
        )
        code, detail = _rag_error_to_biz(e)
        return UnbindWechatBotResponse(status=_err(code, detail))

    if not any(str(r.get("botCode", "")) == req.bot_code for r in existing):
        return UnbindWechatBotResponse(
            status=_err(
                BizCode.PARAM_ERROR,
                (f"bot_code '{req.bot_code}' 未绑定到 agent '{agent_name}'，禁止跨 agent 解绑"),
            )
        )

    try:
        await rag.unbind_wechat_bot(bot_code=req.bot_code, delete_bot=req.delete_bot, cookie=cookie)
    except RagClientError as e:
        logger.warning(
            "rag unbind_wechat_bot failed: agent=%s bot=%s biz_code=%s http=%s err=%s",
            agent_name,
            req.bot_code,
            e.biz_code,
            e.http_status,
            e,
        )
        code, detail = _rag_error_to_biz(e)
        return UnbindWechatBotResponse(status=_err(code, detail))

    logger.info(
        "rag unbind_wechat_bot ok: agent=%s bot=%s delete_bot=%s by=%s",
        agent_name,
        req.bot_code,
        req.delete_bot,
        current_user.mail,
    )
    return UnbindWechatBotResponse(
        status=StatusInfo.success(),
        body=UnbindWechatBotBody(ok=True),
    )


@router.get(
    "/{agent_name}/rag-bindings",
    response_model=ListWechatBotBindingsResponse,
    summary="查询当前 agent 已绑定的企业微信机器人（供编辑页回显）",
)
async def list_rag_bindings(
    request: Request,
    agent_name: str = Path(..., description=_AGENT_NAME_PATH_DESC),
    current_user: CurrentUser = Depends(get_current_user),  # noqa: ARG001 只做鉴权
) -> ListWechatBotBindingsResponse:
    """成功返 ``body.bindings=[<category_bot_config record>, ...]``。"""
    if not _agent_name_valid(agent_name):
        return ListWechatBotBindingsResponse(
            status=_err(BizCode.PARAM_ERROR, f"invalid agent_name: {agent_name!r}")
        )

    rag, err = await _resolve_rag_client()
    if err is not None or rag is None:
        return ListWechatBotBindingsResponse(
            status=err or _err(BIZ_CODE_RAG_UNAVAILABLE, "rag unavailable")
        )

    try:
        records = await rag.list_wechat_bots_by_agent(
            agent_identifier=agent_name,
            provider=_ATTICUS_PROVIDER,
            cookie=_extract_cookie(request),
        )
    except RagClientError as e:
        logger.warning(
            "rag list_wechat_bots_by_agent failed: agent=%s biz_code=%s http=%s err=%s",
            agent_name,
            e.biz_code,
            e.http_status,
            e,
        )
        code, detail = _rag_error_to_biz(e)
        return ListWechatBotBindingsResponse(status=_err(code, detail))

    return ListWechatBotBindingsResponse(
        status=StatusInfo.success(),
        body=ListWechatBotBindingsBody(bindings=records),
    )
