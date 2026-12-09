"""Integration tests for ``POST /atticus/chat/open-send-mcp``.

通过 FastAPI ``TestClient`` 调用真实路由，但把 ``_run_open_chat_sync`` /
``AgentConfigStore`` / 锁 / 心跳 / RequestLogStore / model routing 全部 mock，
避免依赖 Redis / Mongo / LLM。鉴权用 ``dependency_overrides`` 直接注入 mock 用户。
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from atticus.api.chat import open_chat_mcp
from atticus.api.chat.open_chat import OpenChatCoreResult
from atticus.infra.auth import CurrentUser, get_current_user


@pytest.fixture
def fake_user() -> CurrentUser:
    return CurrentUser(mail="alice@example.com", name="Alice", employee_number="E1")


@pytest.fixture
def app(fake_user):
    app = FastAPI()
    app.include_router(open_chat_mcp.router)
    app.dependency_overrides[get_current_user] = lambda: fake_user
    return app


@pytest.fixture
def client(app):
    return TestClient(app)


@pytest.fixture
def mock_infra(monkeypatch):
    """统一 mock：锁可用、心跳 / RequestLogStore / model 配置 noop。"""
    monkeypatch.setattr(
        open_chat_mcp, "try_acquire_send_lock", AsyncMock(return_value=True)
    )
    monkeypatch.setattr(open_chat_mcp, "register_trace", AsyncMock())
    monkeypatch.setattr(open_chat_mcp, "_resolve_chat_model", lambda src: None)

    log_instance = MagicMock()
    log_instance.log_request = AsyncMock()
    monkeypatch.setattr(
        open_chat_mcp, "RequestLogStore", MagicMock(return_value=log_instance)
    )

    pool = MagicMock()

    async def _submit(*, trace_id, coro_factory, priority):
        asyncio.create_task(coro_factory())

    pool.submit = AsyncMock(side_effect=_submit)
    monkeypatch.setattr(open_chat_mcp, "get_task_pool", lambda: pool)

    return {"log_instance": log_instance, "pool": pool}


class TestOpenSendMcpEarlyReturn:
    """入口校验四条短路径：param_error / agent_not_found / conversation_in_progress。"""

    def test_param_error_when_question_blank(self, client, mock_infra):
        resp = client.post("/atticus/chat/open-send-mcp", json={"question": "  "})
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"]["code"] == 0
        assert body["body"]["blockedReason"] == "param_error"
        assert body["body"]["answered"] is False
        assert body["body"]["answer"]

    def test_agent_not_found_when_explicit_name_missing(self, client, mock_infra):
        store_instance = MagicMock()
        store_instance.db = object()  # truthy 即可
        store_instance.get_config = AsyncMock(return_value=None)
        with patch(
            "atticus.api.chat.open_chat_mcp.AgentConfigStore",
            return_value=store_instance,
        ):
            resp = client.post(
                "/atticus/chat/open-send-mcp",
                json={"question": "hi", "agentName": "nope"},
            )
        body = resp.json()
        assert body["body"]["blockedReason"] == "agent_not_found"
        assert "nope" in body["body"]["answer"]
        # 此路径不应去 acquire 锁
        mock_infra["log_instance"].log_request.assert_not_called()

    def test_conversation_in_progress_when_lock_busy(
        self, client, mock_infra, monkeypatch
    ):
        monkeypatch.setattr(
            open_chat_mcp, "try_acquire_send_lock", AsyncMock(return_value=False)
        )
        resp = client.post(
            "/atticus/chat/open-send-mcp",
            json={"question": "hi", "sessionId": "s-existing"},
        )
        body = resp.json()
        assert body["body"]["blockedReason"] == "conversation_in_progress"
        assert body["body"]["sessionId"] == "s-existing"


class TestOpenSendMcpHappyPath:
    """正常 / 风控直通：core 返回的 ``blocked_reason`` 透传给 response.blockedReason。"""

    def test_normal_returns_answer(self, client, mock_infra, monkeypatch):
        async def _fake_sync(**kwargs):
            return OpenChatCoreResult(
                trace_id=kwargs["trace_id"],
                session_id=kwargs["session_id"],
                final_content="hi",
                blocked_reason=None,
            )

        monkeypatch.setattr(open_chat_mcp, "_run_open_chat_sync", _fake_sync)

        resp = client.post("/atticus/chat/open-send-mcp", json={"question": "hello"})
        body = resp.json()
        assert body["body"]["answered"] is True
        assert body["body"]["answer"] == "hi"
        assert body["body"]["blockedReason"] is None
        assert body["body"]["traceId"]
        assert body["body"]["sessionId"]

    @pytest.mark.parametrize(
        "blocked_reason,final_content",
        [
            ("user_frozen", "账号被冻结"),
            ("agent_disabled", "能力被禁用"),
            ("internal_error", "抱歉，处理过程中出现错误，请稍后重试。"),
        ],
    )
    def test_blocked_reason_pass_through(
        self, client, mock_infra, monkeypatch, blocked_reason, final_content
    ):
        async def _fake_sync(**kwargs):
            return OpenChatCoreResult(
                trace_id=kwargs["trace_id"],
                session_id=kwargs["session_id"],
                final_content=final_content,
                blocked_reason=blocked_reason,
            )

        monkeypatch.setattr(open_chat_mcp, "_run_open_chat_sync", _fake_sync)

        resp = client.post("/atticus/chat/open-send-mcp", json={"question": "hello"})
        body = resp.json()
        assert body["body"]["blockedReason"] == blocked_reason
        assert body["body"]["answer"] == final_content
        assert body["body"]["answered"] is False


class TestOpenSendMcpTimeout:
    """超时降级两部分：

    1. 集成层：core 长时间不返回时，endpoint 在 ``_MCP_TIMEOUT_SECONDS`` 后返回
       ``processing`` 兜底文案 + 原 sessionId。
    2. 隔离单测：验证 ``asyncio.wait_for(asyncio.shield(fut), timeout)`` 在超时
       时 raise ``TimeoutError`` 但内层 future 不被 cancel——这是 endpoint 不
       cancel 后台 task 的契约基础。
    """

    def test_processing_response_when_core_hangs(self, client, mock_infra, monkeypatch):
        monkeypatch.setattr(open_chat_mcp, "_MCP_TIMEOUT_SECONDS", 0.05)

        async def _hang(**kwargs):
            try:
                await asyncio.sleep(5.0)
            except asyncio.CancelledError:
                # TestClient 在请求返回后会拆 event loop 并 cancel 残留 task；
                # 这是 TestClient 本身的行为，不代表 endpoint 主动 cancel future。
                # 真实场景的 future-not-cancelled 契约由下面的隔离单测覆盖。
                raise
            return OpenChatCoreResult(
                trace_id=kwargs["trace_id"],
                session_id=kwargs["session_id"],
                final_content="late",
                blocked_reason=None,
            )

        monkeypatch.setattr(open_chat_mcp, "_run_open_chat_sync", _hang)

        resp = client.post(
            "/atticus/chat/open-send-mcp",
            json={"question": "hello", "sessionId": "s-timeout"},
        )
        body = resp.json()
        assert body["body"]["blockedReason"] == "processing"
        assert body["body"]["answered"] is False
        assert "s-timeout" in body["body"]["answer"]
        assert body["body"]["sessionId"] == "s-timeout"

    @pytest.mark.asyncio
    async def test_shield_preserves_inner_future_on_timeout(self):
        """endpoint 用 ``shield`` 的契约：``wait_for`` 超时 → 内层 future 不被 cancel。"""
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(asyncio.shield(fut), timeout=0.05)
        assert not fut.cancelled()
        assert not fut.done()

        fut.set_result("late")
        assert await fut == "late"
