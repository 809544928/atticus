"""Thin HTTP client for rag `/api/bot-agent/*` endpoints.

Phase 2.5：atticus 页面点"绑定企微机器人"按钮时，后端通过本 client 一次性把
"企微机器人凭证 + Atticus agent 路由" 原子性写入 rag 的 category_bot_config 表。

访问控制说明：
- rag 侧 `/api/bot-agent/**` 现已启用**用户态 cookie 鉴权**（与 atticus admin 页面
  同一套 chidori 登录 cookie）。因此调用方需要把浏览器带进 atticus 的 cookie
  **透传**下来：各方法接受可选 ``cookie`` 参数，非空时写入 ``Cookie`` 请求头。
- 不传 ``cookie`` 时行为同旧版（不发 auth header）——适用于 rag 未启用鉴权、或
  网关/内网边界已兜底的部署；一旦 rag 开了鉴权，缺 cookie 会被拦成登录/401 响应。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Optional

import httpx

from atticus.infra.config import get_config_value

logger = logging.getLogger(__name__)

_DEFAULT_TIMEOUT_SECONDS = 10.0
# HTTP 连接池上限：rag 侧是内网单点，绑定/解绑/查询走的调用量都很低（个位数
# QPS 量级），10 已经绰绰有余；keepalive 5 让常见的"bind → list → 页面刷新
# → list"这种连击复用同一条 TCP 通道。
_MAX_CONNECTIONS = 10
_MAX_KEEPALIVE_CONNECTIONS = 5
_BIND_PATH = "/api/bot-agent/bind"
_UNBIND_PATH = "/api/bot-agent/unbind"
_LIST_PATH = "/api/bot-agent/list"


class RagClientError(Exception):
    """rag 侧返回非成功业务码或 HTTP 错误时抛出。"""

    def __init__(
        self,
        message: str,
        *,
        biz_code: Optional[int] = None,
        http_status: Optional[int] = None,
    ):
        super().__init__(message)
        self.biz_code = biz_code
        self.http_status = http_status


@dataclass
class WechatBotCredentials:
    """企微机器人回调 URL 需要的凭证（从企微后台复制）。

    ``corp_id`` 允许为空字符串：入向消息解密只依赖 ``token`` + ``encoding_aes_key``，
    corpID 主要用于反向下发消息；本次场景是回调解密，前端可不填。
    """

    token: str
    encoding_aes_key: str
    corp_id: str = ""


@dataclass
class BindResult:
    """rag /api/bot-agent/bind 返回的展开结果。"""

    record: dict[str, Any]  # 原样透传 category_bot_config 记录
    callback_url: str  # 供 UI 展示给运营复制到企微机器人后台

    @property
    def bot_code(self) -> str:
        return str(self.record.get("botCode", ""))

    @property
    def id(self) -> Optional[int]:
        return self.record.get("id")


@dataclass
class RagClient:
    """rag /api/bot-agent/* 的薄封装。

    内部持有一个共享的 ``httpx.AsyncClient``（在 ``__post_init__`` 里创建），
    所有 ``_post_json`` / ``_get_json`` 调用复用同一份连接池；避免像原始实现
    那样每次请求都 ``async with httpx.AsyncClient(...)`` 新建 socket。
    对齐项目 ``CLAUDE.md`` 里明确的"dedicated client + 连接池"约定，
    及 ``atticus.tools.alert_api.client`` 的实现范式。
    """

    base_url: str
    timeout_seconds: float = _DEFAULT_TIMEOUT_SECONDS
    _client: httpx.AsyncClient = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._client = httpx.AsyncClient(
            timeout=self.timeout_seconds,
            limits=httpx.Limits(
                max_connections=_MAX_CONNECTIONS,
                max_keepalive_connections=_MAX_KEEPALIVE_CONNECTIONS,
            ),
        )

    async def aclose(self) -> None:
        """显式关闭底层 httpx client；正常在进程退出时无需手动调用（GC 兜底）。"""
        await self._client.aclose()

    async def bind_wechat_bot(
        self,
        *,
        bot_code: str,
        category: str,
        credentials: WechatBotCredentials,
        agent_identifier: str,
        applicant: str,
        provider: str = "atticus",
        cookie: Optional[str] = None,
    ) -> BindResult:
        """调用 rag /api/bot-agent/bind 原子写入企微凭证 + agent 路由。

        ``cookie``：调用方透传的用户态 cookie（rag 已启用 cookie 鉴权），非空时
        写入 ``Cookie`` 请求头。
        """
        payload: dict[str, Any] = {
            "botCode": bot_code,
            "botType": "WECHAT",
            "category": category,
            "botConfig": {
                "corpID": credentials.corp_id,
                "token": credentials.token,
                "encodingAesKey": credentials.encoding_aes_key,
            },
            "provider": provider,
            "agentIdentifier": agent_identifier,
            "applicant": applicant,
        }

        body = await self._post_json(_BIND_PATH, payload, cookie=cookie)
        return BindResult(
            record=body.get("record") or {},
            callback_url=str(body.get("callbackUrl") or ""),
        )

    async def unbind_wechat_bot(
        self,
        *,
        bot_code: str,
        delete_bot: bool = False,
        cookie: Optional[str] = None,
    ) -> None:
        """
        解绑 agent。默认仅置空 agent 字段（保留企微凭证 → 消息回落 opensearch），
        delete_bot=True 则连整条 category_bot_config 记录一起删除。

        ``cookie``：调用方透传的用户态 cookie，非空时写入 ``Cookie`` 请求头。
        """
        payload = {"botCode": bot_code, "deleteBot": delete_bot}
        await self._post_json(_UNBIND_PATH, payload, cookie=cookie)

    async def list_wechat_bots_by_agent(
        self,
        *,
        agent_identifier: str,
        provider: str = "atticus",
        cookie: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        """按 agent 反查已绑定的企微机器人（rag ``GET /api/bot-agent/list``）。

        用于 atticus 编辑页 UI 回显 / bind 前 1:1 冲突预检。

        ``cookie``：调用方透传的用户态 cookie，非空时写入 ``Cookie`` 请求头。

        返回：rag 侧 ``body.list`` 数组（若 body 直接是 list 也兼容）；每项是
        ``category_bot_config`` 记录字典。rag 侧未实现该接口时会抛
        ``RagClientError``，由调用方负责降级。
        """
        params = {"agentIdentifier": agent_identifier, "provider": provider}
        body = await self._get_json(_LIST_PATH, params=params, cookie=cookie)
        # rag 侧惯例是 body 里带 list；防御性兼容裸数组。
        if isinstance(body, dict):
            records = body.get("list", [])
        elif isinstance(body, list):
            records = body
        else:
            records = []
        if not isinstance(records, list):
            return []
        return [r for r in records if isinstance(r, dict)]

    @staticmethod
    def _auth_headers(cookie: Optional[str]) -> Optional[dict[str, str]]:
        """把透传的用户态 cookie 组装成请求头；为空则返回 None（不发 auth 头）。"""
        cookie = (cookie or "").strip()
        return {"Cookie": cookie} if cookie else None

    async def _post_json(
        self,
        path: str,
        payload: dict[str, Any],
        *,
        cookie: Optional[str] = None,
    ) -> dict[str, Any]:
        url = _join_url(self.base_url, path)
        try:
            resp = await self._client.post(url, json=payload, headers=self._auth_headers(cookie))
        except httpx.RequestError as e:
            raise RagClientError(f"rag request failed: {e}", http_status=None) from e
        body = self._decode_response(path, resp)
        return body if isinstance(body, dict) else {}

    async def _get_json(
        self,
        path: str,
        *,
        params: Optional[dict[str, Any]] = None,
        cookie: Optional[str] = None,
    ) -> Any:
        """GET 版本的 rag Response<T> 解包（list 接口用）。"""
        url = _join_url(self.base_url, path)
        try:
            resp = await self._client.get(url, params=params, headers=self._auth_headers(cookie))
        except httpx.RequestError as e:
            raise RagClientError(f"rag request failed: {e}", http_status=None) from e
        return self._decode_response(path, resp)

    @staticmethod
    def _decode_response(path: str, resp: httpx.Response) -> Any:
        if resp.status_code >= 500:
            raise RagClientError(
                f"rag {path} returned HTTP {resp.status_code}: {resp.text[:200]}",
                http_status=resp.status_code,
            )

        try:
            data = resp.json()
        except ValueError as e:
            raise RagClientError(f"rag {path} returned non-JSON body: {resp.text[:200]}") from e

        # rag 的 Response<T> 约定：{ status: { code, msg }, body: ... }
        status = data.get("status") or {}
        code = status.get("code")
        if code != 0:
            raise RagClientError(
                f"rag {path} biz_code={code} msg={status.get('msg')}",
                biz_code=code,
                http_status=resp.status_code,
            )
        # 保留 body 原始类型（list / dict / None），空 body 统一成 {}。
        body = data.get("body")
        return body if body is not None else {}


def _join_url(base: str, path: str) -> str:
    base = base.rstrip("/")
    if not path.startswith("/"):
        path = "/" + path
    return base + path


_singleton_client: Optional[RagClient] = None
_singleton_endpoint: str = ""


def build_default_client() -> RagClient:
    """从 config-center 读 rag_endpoint 构造 client（**进程内 singleton**，
    复用 httpx 连接池）；未配置 ``rag_endpoint`` 时抛 ``RagClientError``。

    endpoint 变化时（配置中心热更）会重建 singleton，旧实例交给 GC；这在生产
    实际发生频率极低，短暂的空 socket 泄露可接受，无需强制 aclose。测试里
    每个用例通过 ``RagClient(base_url=...)`` 直接构造，不走本 singleton。
    """
    global _singleton_client, _singleton_endpoint
    endpoint = str(get_config_value("rag_endpoint", "") or "").strip()
    if not endpoint:
        raise RagClientError("rag_endpoint config is not set; cannot dispatch bot-agent request")
    if _singleton_client is None or _singleton_endpoint != endpoint:
        _singleton_client = RagClient(base_url=endpoint)
        _singleton_endpoint = endpoint
    return _singleton_client
