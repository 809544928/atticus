"""Unit tests for the /atticus/agent/config/{agent}/rag-{bind,unbind,bindings} thin proxy.

响应契约：所有 endpoint 一律 HTTP 200，业务成败通过 ``status.code`` 表达
（对齐 atticus `{status:{code,detail}, body:{...}}` 全局响应格式）。

在这里我们不启动 rag 也不查真实 Mongo：把 `AgentConfigStore.get_config` /
`build_default_client` / `get_current_user` 全部 mock 掉，只跑路由 + 参数解析
+ 转发行为。
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from atticus.api.agent import rag_binding_routes as routes_mod
from atticus.api.agent.rag_binding_routes import (
    BIZ_CODE_AGENT_BOT_ALREADY_BOUND,
    BIZ_CODE_RAG_UNAVAILABLE,
)
from atticus.infra.auth import CurrentUser
from atticus.infra.rag_client import BindResult, RagClient, RagClientError
from atticus.models.common_schemas import BizCode

AGENT_NAME = "agent_x"
CHINESE_AGENT_NAME = "Atticus企微助手"
FAKE_USER = CurrentUser(mail="me@x", name="me", employee_number="E1")


@pytest.fixture
def app() -> FastAPI:
    async def _stub_current_user() -> CurrentUser:
        return FAKE_USER

    app = FastAPI()
    app.include_router(routes_mod.router)
    app.dependency_overrides[routes_mod.get_current_user] = _stub_current_user
    return app


@pytest.fixture
def stub_rag(monkeypatch) -> MagicMock:
    """把 `_resolve_rag_client` 换成返回一个 MagicMock 版 RagClient；
    默认所有方法 stub 到"通过 + 空结果"，让每个用例只覆写自己关心的分支。"""
    client_mock = MagicMock(spec=RagClient)
    client_mock.bind_wechat_bot = AsyncMock(
        return_value=BindResult(
            record={
                "id": 1,
                "botCode": "atticus_agent_x",
                "provider": "atticus",
                "agentIdentifier": AGENT_NAME,
            },
            callback_url="http://rag.internal:8080/api/wechat-bot/qa/atticus_agent_x",
        )
    )
    client_mock.unbind_wechat_bot = AsyncMock(return_value=None)
    # 默认 1:1 预检查到"无已有绑定"——避免历史用例被新加的预检拦截。
    client_mock.list_wechat_bots_by_agent = AsyncMock(return_value=[])

    async def _resolver() -> tuple[RagClient, None]:
        return client_mock, None

    monkeypatch.setattr(routes_mod, "_resolve_rag_client", _resolver)
    return client_mock


@pytest.fixture
def stub_agent_exists(monkeypatch) -> None:
    """AgentConfigStore.get_config 恒定返回一个非空 dict → agent 视为存在。

    ``db`` 属性用一个占位真值，让"MongoDB 未配置"预检不误触发。
    """

    class _Store:
        db = object()

        async def get_config(self, name: str) -> dict[str, Any]:
            return {"agent_name": name}

    monkeypatch.setattr(routes_mod, "AgentConfigStore", _Store)


@pytest.fixture
def stub_agent_missing(monkeypatch) -> None:
    class _Store:
        db = object()

        async def get_config(self, name: str):
            return None

    monkeypatch.setattr(routes_mod, "AgentConfigStore", _Store)


@pytest.fixture
def stub_mongo_missing(monkeypatch) -> None:
    """模拟 MongoDB 未配置：``AgentConfigStore().db is None``。"""

    class _Store:
        db = None

        async def get_config(self, name: str):
            raise AssertionError("should short-circuit before get_config when db is None")

    monkeypatch.setattr(routes_mod, "AgentConfigStore", _Store)


def _default_bind_body() -> dict[str, Any]:
    return {
        "corp_id": "cid",
        "token": "tk",
        "encoding_aes_key": "k",
    }


def _status(json_body: dict[str, Any]) -> dict[str, Any]:
    assert isinstance(json_body, dict), json_body
    return json_body.get("status") or {}


# ────────────────────────── bind ──────────────────────────


def test_bind_happy_path(app, stub_rag, stub_agent_exists):
    with TestClient(app) as client:
        resp = client.post(
            f"/atticus/agent/config/{AGENT_NAME}/rag-bind",
            json=_default_bind_body(),
        )
    assert resp.status_code == 200
    data = resp.json()
    assert _status(data)["code"] == BizCode.SUCCESS
    body = data["body"]
    assert body["bot_code"] == "atticus_agent_x"
    assert body["callback_url"].endswith("/api/wechat-bot/qa/atticus_agent_x")

    # 断言：默认 bot_code = atticus_{agent}；applicant = 登录人邮箱；
    # category 由后端硬固定为 "atticus"（前端不传，无 config 覆写）。
    call = stub_rag.bind_wechat_bot.call_args
    assert call.kwargs["bot_code"] == f"atticus_{AGENT_NAME}"
    assert call.kwargs["agent_identifier"] == AGENT_NAME
    assert call.kwargs["applicant"] == FAKE_USER.mail
    assert call.kwargs["provider"] == "atticus"
    assert call.kwargs["category"] == "atticus"


def test_bind_returns_internal_error_when_mongo_unconfigured(app, stub_rag, stub_mongo_missing):
    """AgentConfigStore.db is None 时，直接返回 INTERNAL_ERROR，
    而不是把「MongoDB 未配置」误报成「agent 不存在」的 PARAM_ERROR。"""
    with TestClient(app) as client:
        resp = client.post(
            f"/atticus/agent/config/{AGENT_NAME}/rag-bind",
            json=_default_bind_body(),
        )
    assert resp.status_code == 200
    data = resp.json()
    assert _status(data)["code"] == BizCode.INTERNAL_ERROR
    assert "MongoDB" in _status(data)["detail"]
    stub_rag.bind_wechat_bot.assert_not_called()


def test_bind_missing_agent_returns_param_error(app, stub_rag, stub_agent_missing):
    with TestClient(app) as client:
        resp = client.post(
            f"/atticus/agent/config/{AGENT_NAME}/rag-bind",
            json=_default_bind_body(),
        )
    assert resp.status_code == 200
    data = resp.json()
    assert _status(data)["code"] == BizCode.PARAM_ERROR
    assert "不存在" in _status(data)["detail"]
    stub_rag.bind_wechat_bot.assert_not_called()


def test_bind_accepts_chinese_agent_name(app, stub_rag, stub_agent_exists):
    expected_bot_code = f"atticus_{CHINESE_AGENT_NAME}"
    stub_rag.bind_wechat_bot = AsyncMock(
        return_value=BindResult(
            record={
                "id": 2,
                "botCode": expected_bot_code,
                "provider": "atticus",
                "agentIdentifier": CHINESE_AGENT_NAME,
            },
            callback_url=f"http://rag.internal:8080/api/wechat-bot/qa/{expected_bot_code}",
        )
    )
    with TestClient(app) as client:
        resp = client.post(
            f"/atticus/agent/config/{CHINESE_AGENT_NAME}/rag-bind",
            json=_default_bind_body(),
        )
    assert resp.status_code == 200
    data = resp.json()
    assert _status(data)["code"] == BizCode.SUCCESS
    call = stub_rag.bind_wechat_bot.call_args
    assert call.kwargs["bot_code"] == expected_bot_code
    assert call.kwargs["agent_identifier"] == CHINESE_AGENT_NAME


def test_bind_invalid_bot_code(app, stub_rag, stub_agent_exists):
    body = _default_bind_body()
    body["bot_code"] = "   "
    with TestClient(app) as client:
        resp = client.post(
            f"/atticus/agent/config/{AGENT_NAME}/rag-bind",
            json=body,
        )
    assert resp.status_code == 200
    data = resp.json()
    assert _status(data)["code"] == BizCode.PARAM_ERROR
    assert "invalid bot_code" in _status(data)["detail"]
    stub_rag.bind_wechat_bot.assert_not_called()


def test_bind_rag_biz_error(app, stub_rag, stub_agent_exists):
    """rag 侧业务码非 0（e.g. category not exist） → PARAM_ERROR。"""
    stub_rag.bind_wechat_bot.side_effect = RagClientError(
        "rag /api/bot-agent/bind biz_code=10001 msg=category not exist",
        biz_code=10001,
        http_status=200,
    )
    with TestClient(app) as client:
        resp = client.post(
            f"/atticus/agent/config/{AGENT_NAME}/rag-bind",
            json=_default_bind_body(),
        )
    assert resp.status_code == 200
    data = resp.json()
    assert _status(data)["code"] == BizCode.PARAM_ERROR
    assert "category not exist" in _status(data)["detail"]


def test_bind_rag_5xx_maps_to_rag_unavailable(app, stub_rag, stub_agent_exists):
    stub_rag.bind_wechat_bot.side_effect = RagClientError(
        "rag /api/bot-agent/bind returned HTTP 503",
        http_status=503,
    )
    with TestClient(app) as client:
        resp = client.post(
            f"/atticus/agent/config/{AGENT_NAME}/rag-bind",
            json=_default_bind_body(),
        )
    assert resp.status_code == 200
    data = resp.json()
    assert _status(data)["code"] == BIZ_CODE_RAG_UNAVAILABLE


# ────────────────────────── unbind ──────────────────────────


def _stub_agent_owns(stub_rag, bot_code: str) -> None:
    """让 rag list 返回一条属于 ``AGENT_NAME`` 的绑定记录，满足 unbind 归属校验。"""
    stub_rag.list_wechat_bots_by_agent = AsyncMock(
        return_value=[{"botCode": bot_code, "agentIdentifier": AGENT_NAME}]
    )


def test_unbind_happy_path(app, stub_rag, stub_agent_exists):
    _stub_agent_owns(stub_rag, "atticus_agent_x")
    with TestClient(app) as client:
        resp = client.post(
            f"/atticus/agent/config/{AGENT_NAME}/rag-unbind",
            json={"bot_code": "atticus_agent_x", "delete_bot": True},
        )
    assert resp.status_code == 200
    data = resp.json()
    assert _status(data)["code"] == BizCode.SUCCESS
    assert data["body"] == {"ok": True}
    call = stub_rag.unbind_wechat_bot.call_args
    assert call.kwargs["bot_code"] == "atticus_agent_x"
    assert call.kwargs["delete_bot"] is True


def test_unbind_default_delete_bot_false(app, stub_rag, stub_agent_exists):
    _stub_agent_owns(stub_rag, "atticus_agent_x")
    with TestClient(app) as client:
        resp = client.post(
            f"/atticus/agent/config/{AGENT_NAME}/rag-unbind",
            json={"bot_code": "atticus_agent_x"},
        )
    assert resp.status_code == 200
    data = resp.json()
    assert _status(data)["code"] == BizCode.SUCCESS
    call = stub_rag.unbind_wechat_bot.call_args
    assert call.kwargs["delete_bot"] is False


def test_unbind_invalid_bot_code(app, stub_rag, stub_agent_exists):
    with TestClient(app) as client:
        resp = client.post(
            f"/atticus/agent/config/{AGENT_NAME}/rag-unbind",
            json={"bot_code": "   "},
        )
    assert resp.status_code == 200
    data = resp.json()
    assert _status(data)["code"] == BizCode.PARAM_ERROR
    stub_rag.unbind_wechat_bot.assert_not_called()


def test_unbind_rejects_cross_agent_bot_code(app, stub_rag, stub_agent_exists):
    """归属校验：即便 bot_code 语法合法，若不在当前 agent 的绑定列表中，
    也拒绝下发解绑指令，避免任何知道 bot_code 的用户借道其他 agent 误解绑。"""
    stub_rag.list_wechat_bots_by_agent = AsyncMock(return_value=[])
    with TestClient(app) as client:
        resp = client.post(
            f"/atticus/agent/config/{AGENT_NAME}/rag-unbind",
            json={"bot_code": "atticus_other_agent", "delete_bot": True},
        )
    assert resp.status_code == 200
    data = resp.json()
    assert _status(data)["code"] == BizCode.PARAM_ERROR
    assert "未绑定" in _status(data)["detail"]
    stub_rag.unbind_wechat_bot.assert_not_called()


def test_unbind_refuses_when_list_precheck_fails(app, stub_rag, stub_agent_exists):
    """rag list 挂时**拒绝**放行（与 bind 的 1:1 预检刻意不同）：
    解绑是破坏性操作，宁可让运营重试，也不能因 list 抖动绕过归属校验。"""
    stub_rag.list_wechat_bots_by_agent = AsyncMock(
        side_effect=RagClientError("rag list timeout", http_status=None)
    )
    with TestClient(app) as client:
        resp = client.post(
            f"/atticus/agent/config/{AGENT_NAME}/rag-unbind",
            json={"bot_code": "atticus_agent_x", "delete_bot": True},
        )
    assert resp.status_code == 200
    data = resp.json()
    assert _status(data)["code"] == BIZ_CODE_RAG_UNAVAILABLE
    stub_rag.unbind_wechat_bot.assert_not_called()


# ────────────────────────── list ──────────────────────────


def test_list_rag_bindings_returns_records(app, stub_rag, stub_agent_exists):
    stub_rag.list_wechat_bots_by_agent = AsyncMock(
        return_value=[
            {
                "id": 42,
                "botCode": "atticus_agent_x",
                "provider": "atticus",
                "agentIdentifier": AGENT_NAME,
            }
        ]
    )
    with TestClient(app) as client:
        resp = client.get(f"/atticus/agent/config/{AGENT_NAME}/rag-bindings")
    assert resp.status_code == 200
    data = resp.json()
    assert _status(data)["code"] == BizCode.SUCCESS
    assert data["body"]["bindings"][0]["botCode"] == "atticus_agent_x"

    call = stub_rag.list_wechat_bots_by_agent.call_args
    assert call.kwargs["agent_identifier"] == AGENT_NAME
    assert call.kwargs["provider"] == "atticus"


def test_list_rag_bindings_accepts_chinese_agent_name(app, stub_rag, stub_agent_exists):
    stub_rag.list_wechat_bots_by_agent = AsyncMock(
        return_value=[
            {
                "id": 43,
                "botCode": f"atticus_{CHINESE_AGENT_NAME}",
                "provider": "atticus",
                "agentIdentifier": CHINESE_AGENT_NAME,
            }
        ]
    )
    with TestClient(app) as client:
        resp = client.get(f"/atticus/agent/config/{CHINESE_AGENT_NAME}/rag-bindings")
    assert resp.status_code == 200
    data = resp.json()
    assert _status(data)["code"] == BizCode.SUCCESS
    assert data["body"]["bindings"][0]["agentIdentifier"] == CHINESE_AGENT_NAME

    call = stub_rag.list_wechat_bots_by_agent.call_args
    assert call.kwargs["agent_identifier"] == CHINESE_AGENT_NAME
    assert call.kwargs["provider"] == "atticus"


def test_list_rag_bindings_empty_returns_empty_list(app, stub_rag, stub_agent_exists):
    stub_rag.list_wechat_bots_by_agent = AsyncMock(return_value=[])
    with TestClient(app) as client:
        resp = client.get(f"/atticus/agent/config/{AGENT_NAME}/rag-bindings")
    assert resp.status_code == 200
    data = resp.json()
    assert _status(data)["code"] == BizCode.SUCCESS
    assert data["body"]["bindings"] == []


def test_list_rag_bindings_rejects_too_long_agent_name(app, stub_rag, stub_agent_exists):
    too_long_name = "a" * 129
    with TestClient(app) as client:
        resp = client.get(f"/atticus/agent/config/{too_long_name}/rag-bindings")
    assert resp.status_code == 200
    data = resp.json()
    assert _status(data)["code"] == BizCode.PARAM_ERROR
    stub_rag.list_wechat_bots_by_agent.assert_not_called()


def test_list_rag_bindings_rag_5xx_maps_to_rag_unavailable(app, stub_rag, stub_agent_exists):
    stub_rag.list_wechat_bots_by_agent = AsyncMock(
        side_effect=RagClientError(
            "rag /api/bot-agent/list returned HTTP 503",
            http_status=503,
        )
    )
    with TestClient(app) as client:
        resp = client.get(f"/atticus/agent/config/{AGENT_NAME}/rag-bindings")
    assert resp.status_code == 200
    data = resp.json()
    assert _status(data)["code"] == BIZ_CODE_RAG_UNAVAILABLE


# ────────────────────────── 1:1 冲突 & 空 corp_id ──────────────────────────


def test_bind_rejects_when_already_bound(app, stub_rag, stub_agent_exists):
    """1:1 预检：list 返非空 → 专门业务码 BIZ_CODE_AGENT_BOT_ALREADY_BOUND，不落到 bind_wechat_bot。"""
    stub_rag.list_wechat_bots_by_agent = AsyncMock(
        return_value=[{"botCode": "atticus_agent_x", "agentIdentifier": AGENT_NAME}]
    )
    with TestClient(app) as client:
        resp = client.post(
            f"/atticus/agent/config/{AGENT_NAME}/rag-bind",
            json=_default_bind_body(),
        )
    assert resp.status_code == 200
    data = resp.json()
    assert _status(data)["code"] == BIZ_CODE_AGENT_BOT_ALREADY_BOUND
    assert "已绑定" in _status(data)["detail"]
    stub_rag.bind_wechat_bot.assert_not_called()


def test_bind_succeeds_when_list_transient_error(app, stub_rag, stub_agent_exists):
    """rag list 抖动（RagClientError）→ 记 warn 后继续 bind，不阻塞。"""
    stub_rag.list_wechat_bots_by_agent = AsyncMock(
        side_effect=RagClientError(
            "transient rag failure",
            http_status=None,
        )
    )
    with TestClient(app) as client:
        resp = client.post(
            f"/atticus/agent/config/{AGENT_NAME}/rag-bind",
            json=_default_bind_body(),
        )
    assert resp.status_code == 200
    data = resp.json()
    assert _status(data)["code"] == BizCode.SUCCESS
    stub_rag.bind_wechat_bot.assert_called_once()


def test_bind_accepts_empty_corp_id(app, stub_rag, stub_agent_exists):
    """body 不带 corp_id → 后端默认 ""，rag_client 收到 corp_id=""。"""
    body = {"token": "tk", "encoding_aes_key": "k"}
    with TestClient(app) as client:
        resp = client.post(
            f"/atticus/agent/config/{AGENT_NAME}/rag-bind",
            json=body,
        )
    assert resp.status_code == 200
    data = resp.json()
    assert _status(data)["code"] == BizCode.SUCCESS
    call = stub_rag.bind_wechat_bot.call_args
    creds = call.kwargs["credentials"]
    assert creds.corp_id == ""
    assert creds.token == "tk"
    assert creds.encoding_aes_key == "k"


def test_bind_accepts_explicit_empty_corp_id(app, stub_rag, stub_agent_exists):
    body = {"corp_id": "", "token": "tk", "encoding_aes_key": "k"}
    with TestClient(app) as client:
        resp = client.post(
            f"/atticus/agent/config/{AGENT_NAME}/rag-bind",
            json=body,
        )
    assert resp.status_code == 200
    data = resp.json()
    assert _status(data)["code"] == BizCode.SUCCESS


def test_bind_rag_not_configured_maps_to_rag_unavailable(app, stub_agent_exists, monkeypatch):
    """未配置 rag_endpoint → _resolve_rag_client 返 error status → RAG_UNAVAILABLE。"""
    from atticus.models.common_schemas import StatusInfo

    async def _resolver():
        return None, StatusInfo.error("rag not configured", BIZ_CODE_RAG_UNAVAILABLE)

    monkeypatch.setattr(routes_mod, "_resolve_rag_client", _resolver)

    with TestClient(app) as client:
        resp = client.post(
            f"/atticus/agent/config/{AGENT_NAME}/rag-bind",
            json=_default_bind_body(),
        )
    assert resp.status_code == 200
    data = resp.json()
    assert _status(data)["code"] == BIZ_CODE_RAG_UNAVAILABLE
