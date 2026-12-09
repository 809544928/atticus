"""Unit tests for ``atticus.infra.rag_client``.

用 httpx.MockTransport（httpx 自带，无需引入 respx）覆盖：
- 成功（payload 不含 providerConfig；该字段已在 rag 侧移除）
- 业务码非 0 → RagClientError.biz_code
- HTTP 5xx → RagClientError.http_status
- 网络异常 → RagClientError
- unbind 默认 delete_bot=false / 显式 true
"""

from __future__ import annotations

from typing import Callable

import httpx
import pytest

from atticus.infra import rag_client as rag_client_mod
from atticus.infra.rag_client import (
    BindResult,
    RagClient,
    RagClientError,
    WechatBotCredentials,
)

RAG_BASE = "http://rag.test.internal"


@pytest.fixture
def creds() -> WechatBotCredentials:
    return WechatBotCredentials(corp_id="cid", token="tk", encoding_aes_key="k")


def _make_client_with_transport(
    handler: Callable[[httpx.Request], httpx.Response], monkeypatch
) -> RagClient:
    """把 rag_client 内 `httpx.AsyncClient(...)` 换成走 MockTransport 的实例。

    通过 monkeypatch 替换 httpx.AsyncClient 类为一个 lambda 工厂，
    统一注入 transport；这样 rag_client 里的 `async with httpx.AsyncClient(timeout=...)` 无需改动。
    """
    transport = httpx.MockTransport(handler)
    real = httpx.AsyncClient  # 存原始类，避免递归

    def factory(*args, **kwargs):
        kwargs.setdefault("transport", transport)
        return real(*args, **kwargs)

    monkeypatch.setattr(rag_client_mod.httpx, "AsyncClient", factory)
    return RagClient(base_url=RAG_BASE)


@pytest.mark.asyncio
async def test_bind_success_returns_body(creds, monkeypatch):
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["body"] = request.content.decode()
        return httpx.Response(
            200,
            json={
                "status": {"code": 0, "msg": "success"},
                "body": {
                    "record": {
                        "id": 1,
                        "botCode": "atticus_agent_x",
                        "provider": "atticus",
                        "agentIdentifier": "agent_x",
                    },
                    "callbackUrl": "http://rag.internal:8080/api/wechat-bot/qa/atticus_agent_x",
                },
            },
        )

    client = _make_client_with_transport(handler, monkeypatch)
    result = await client.bind_wechat_bot(
        bot_code="atticus_agent_x",
        category="atticus_agent",
        credentials=creds,
        agent_identifier="agent_x",
        applicant="me@x",
    )

    assert isinstance(result, BindResult)
    assert result.bot_code == "atticus_agent_x"
    assert "atticus_agent_x" in result.callback_url
    assert captured["url"].endswith("/api/bot-agent/bind")

    payload = captured["body"]
    for token in (
        '"botCode"',
        '"botType"',
        '"WECHAT"',
        '"category"',
        '"provider"',
        '"atticus"',
        '"agentIdentifier"',
        '"agent_x"',
        '"applicant"',
        '"me@x"',
    ):
        assert token in payload, f"missing {token} in bind payload"
    # providerConfig 字段 rag 侧已移除，client payload 里不应再出现。
    assert '"providerConfig"' not in payload


@pytest.mark.asyncio
async def test_bind_biz_code_non_zero_raises(creds, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "status": {"code": 10001, "msg": "category not exist"},
                "body": None,
            },
        )

    client = _make_client_with_transport(handler, monkeypatch)
    with pytest.raises(RagClientError) as exc_info:
        await client.bind_wechat_bot(
            bot_code="b",
            category="unknown_cat",
            credentials=creds,
            agent_identifier="agent_x",
            applicant="me@x",
        )
    assert exc_info.value.biz_code == 10001
    assert "category not exist" in str(exc_info.value)


@pytest.mark.asyncio
async def test_bind_http_5xx_raises(creds, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="rag temporarily unavailable")

    client = _make_client_with_transport(handler, monkeypatch)
    with pytest.raises(RagClientError) as exc_info:
        await client.bind_wechat_bot(
            bot_code="b",
            category="c",
            credentials=creds,
            agent_identifier="a",
            applicant="me@x",
        )
    assert exc_info.value.http_status == 503


@pytest.mark.asyncio
async def test_bind_network_error_raises(creds, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("dns fail")

    client = _make_client_with_transport(handler, monkeypatch)
    with pytest.raises(RagClientError):
        await client.bind_wechat_bot(
            bot_code="b",
            category="c",
            credentials=creds,
            agent_identifier="a",
            applicant="me@x",
        )


@pytest.mark.asyncio
async def test_unbind_defaults_to_delete_bot_false(monkeypatch):
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["body"] = request.content.decode()
        return httpx.Response(200, json={"status": {"code": 0}, "body": True})

    client = _make_client_with_transport(handler, monkeypatch)
    await client.unbind_wechat_bot(bot_code="wechat_bot_a")

    assert captured["url"].endswith("/api/bot-agent/unbind")
    body = captured["body"]
    assert '"botCode": "wechat_bot_a"' in body or '"botCode":"wechat_bot_a"' in body
    assert '"deleteBot": false' in body or '"deleteBot":false' in body


@pytest.mark.asyncio
async def test_unbind_with_delete_flag(monkeypatch):
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = request.content.decode()
        return httpx.Response(200, json={"status": {"code": 0}, "body": True})

    client = _make_client_with_transport(handler, monkeypatch)
    await client.unbind_wechat_bot(bot_code="wechat_bot_a", delete_bot=True)

    body = captured["body"]
    assert '"deleteBot": true' in body or '"deleteBot":true' in body


# ────────────────────────── list_wechat_bots_by_agent ──────────────────────────


@pytest.mark.asyncio
async def test_list_wechat_bots_by_agent_success(monkeypatch):
    """rag body.list 数组 → 返回同名列表，query 带 agentIdentifier / provider。"""
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        return httpx.Response(
            200,
            json={
                "status": {"code": 0},
                "body": {
                    "list": [
                        {
                            "id": 1,
                            "botCode": "atticus_agent_x",
                            "agentIdentifier": "agent_x",
                            "provider": "atticus",
                        }
                    ]
                },
            },
        )

    client = _make_client_with_transport(handler, monkeypatch)
    records = await client.list_wechat_bots_by_agent(agent_identifier="agent_x")

    assert len(records) == 1
    assert records[0]["botCode"] == "atticus_agent_x"
    url = captured["url"]
    assert "/api/bot-agent/list" in url
    assert "agentIdentifier=agent_x" in url
    assert "provider=atticus" in url


@pytest.mark.asyncio
async def test_list_wechat_bots_by_agent_empty(monkeypatch):
    """body.list=[] / body=null / body 不带 list：一律返回空数组。"""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"status": {"code": 0}, "body": {"list": []}},
        )

    client = _make_client_with_transport(handler, monkeypatch)
    assert await client.list_wechat_bots_by_agent(agent_identifier="agent_x") == []


@pytest.mark.asyncio
async def test_list_wechat_bots_by_agent_rag_5xx_raises(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="rag temporarily unavailable")

    client = _make_client_with_transport(handler, monkeypatch)
    with pytest.raises(RagClientError) as exc_info:
        await client.list_wechat_bots_by_agent(agent_identifier="agent_x")
    assert exc_info.value.http_status == 503


@pytest.mark.asyncio
async def test_list_wechat_bots_body_is_naked_array(monkeypatch):
    """兼容 rag 侧返回 body 直接是数组的写法（防御性）。"""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "status": {"code": 0},
                "body": [{"botCode": "b1"}, {"botCode": "b2"}],
            },
        )

    client = _make_client_with_transport(handler, monkeypatch)
    records = await client.list_wechat_bots_by_agent(agent_identifier="a")
    assert [r["botCode"] for r in records] == ["b1", "b2"]


# ────────────────────────── cookie 透传 ──────────────────────────


@pytest.mark.asyncio
async def test_cookie_forwarded_as_header_when_provided(creds, monkeypatch):
    """传了 cookie → 请求头带 Cookie；覆盖 GET(list) 与 POST(bind) 两条路径。"""
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["cookie"] = request.headers.get("cookie")
        return httpx.Response(200, json={"status": {"code": 0}, "body": {"list": []}})

    client = _make_client_with_transport(handler, monkeypatch)

    await client.list_wechat_bots_by_agent(agent_identifier="a", cookie="YQG_UNITE_TOKEN_TEST=abc")
    assert captured["cookie"] == "YQG_UNITE_TOKEN_TEST=abc"

    await client.bind_wechat_bot(
        bot_code="b",
        category="c",
        credentials=creds,
        agent_identifier="a",
        applicant="me@x",
        cookie="YQG_UNITE_TOKEN_TEST=abc",
    )
    assert captured["cookie"] == "YQG_UNITE_TOKEN_TEST=abc"


@pytest.mark.asyncio
async def test_no_cookie_header_when_omitted_or_blank(monkeypatch):
    """不传 / 传空白 cookie → 不发 Cookie 头（保持旧版无鉴权行为）。"""
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["cookie"] = request.headers.get("cookie")
        return httpx.Response(200, json={"status": {"code": 0}, "body": {"list": []}})

    client = _make_client_with_transport(handler, monkeypatch)

    await client.list_wechat_bots_by_agent(agent_identifier="a")
    assert captured["cookie"] is None

    await client.list_wechat_bots_by_agent(agent_identifier="a", cookie="   ")
    assert captured["cookie"] is None


# ────────────────────────── corp_id="" 透传 ──────────────────────────


@pytest.mark.asyncio
async def test_bind_with_empty_corp_id_passes_through(monkeypatch):
    """corp_id="" 时 payload.botConfig.corpID 也是 ""，不做过滤。"""
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = request.content.decode()
        return httpx.Response(
            200,
            json={
                "status": {"code": 0},
                "body": {"record": {"botCode": "b"}, "callbackUrl": ""},
            },
        )

    client = _make_client_with_transport(handler, monkeypatch)
    await client.bind_wechat_bot(
        bot_code="b",
        category="c",
        credentials=WechatBotCredentials(token="tk", encoding_aes_key="k"),
        agent_identifier="a",
        applicant="me@x",
    )
    body = captured["body"]
    assert '"corpID": ""' in body or '"corpID":""' in body
