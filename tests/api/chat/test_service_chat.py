"""Integration tests for ``POST /atticus/chat/service-send``.

通过 FastAPI ``TestClient`` 调用真实路由，把锁 / 心跳 / RequestLogStore /
task_pool / model routing 全部 mock，避免依赖 Redis / Mongo / LLM。

**Endpoint 语义**：本 endpoint 已下线 ``X-Atticus-Chat-Token`` / ``chat_service_tokens``
/ ``model_allow`` 白名单，属于**无鉴权**入口——如需限制访问面请在网关或反代层做粗
粒度控制。测试用例因此不再覆盖 token 鉴权分支。

**Patch 目标说明**：``service_send`` handler 本身只保留 endpoint 特有的前置校验
（``externalUserId`` / ``question`` 空值判定、显式 ``agentName`` 存在性预检），随
后调用 ``open_chat._submit_open_chat_send`` 共享 fire-and-forget 骨架。因此：

- 骨架层的 dependency（``try_acquire_send_lock`` / ``release_send_lock`` /
  ``lifecycle_register`` / ``lifecycle_unregister`` / ``RequestLogStore`` /
  ``get_task_pool`` / ``_run_open_chat_core``）**必须** patch 到 ``open_chat``
  模块，因为实际调用点就在那里；patch 到 ``service_chat`` 无效。
- endpoint 层的 dependency（``_resolve_chat_model`` / ``AgentConfigStore``）
  仍 patch 到 ``service_chat`` 模块，handler 直接引用。

覆盖分支：
- 参数：``externalUserId`` Pydantic 缺失 → 422；空白 → param_error；
  ``question`` 空白 → param_error；超长 → 422；``imageUrls`` 字段被忽略
- Agent 存在性预检：显式传入的 ``agentName`` 在 ``AgentConfigStore`` 里查不到 →
  param_error；未显式传时不触发查询
- 模型选择：不传 model 走 ``_resolve_chat_model``；传 model 覆盖默认；
  空白 model 视为未传
- 锁被占 → conversation_in_progress
- lifecycle 拒绝 → rate_limited（同时释放发送锁）
- Happy path：``user_id`` 原样 = ``externalUserId``、``log_request`` / ``submit``
  被调用、``metadata`` 不再带 ``service`` 字段（因为已无 token 身份来源）
"""

from __future__ import annotations

import asyncio
import time
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from atticus.api.chat import open_chat, service_chat


@pytest.fixture
def app() -> FastAPI:
    app = FastAPI()
    app.include_router(service_chat.router)
    return app


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    return TestClient(app)


@pytest.fixture
def mock_infra(monkeypatch):
    """统一 mock：锁可用、lifecycle 通过、log_request / model 配置 noop，
    submit 立刻在后台跑 coro_factory 但不等待。

    骨架层依赖（锁 / lifecycle / log / task_pool / core）patch 到 ``open_chat``
    模块——``service_send_message`` 通过 ``_submit_open_chat_send`` 复用骨架，实际
    调用点就在 ``open_chat``；patch 到 ``service_chat`` 不生效。endpoint 层依赖
    （``_resolve_chat_model`` / ``AgentConfigStore``）仍在 ``service_chat`` handler
    内部直接引用，继续 patch 到 ``service_chat``。
    """
    monkeypatch.setattr(open_chat, "try_acquire_send_lock", AsyncMock(return_value=True))
    monkeypatch.setattr(open_chat, "release_send_lock", AsyncMock(return_value=None))
    monkeypatch.setattr(
        open_chat,
        "lifecycle_register",
        AsyncMock(return_value=(True, 1, 30)),
    )
    monkeypatch.setattr(
        open_chat,
        "lifecycle_unregister",
        AsyncMock(return_value=None),
    )
    monkeypatch.setattr(service_chat, "_resolve_chat_model", lambda src: None)

    monkeypatch.setattr(
        open_chat,
        "_run_open_chat_core",
        AsyncMock(return_value=None),
    )

    log_instance = MagicMock()
    log_instance.log_request = AsyncMock()
    monkeypatch.setattr(open_chat, "RequestLogStore", MagicMock(return_value=log_instance))

    # 默认"AgentConfigStore 中 agent 存在"——explicit 显式传值时不拦截。
    # 想测 agent_not_found 的用例可以在自己内部再 override。
    agent_store_instance = MagicMock()
    agent_store_instance.db = object()
    agent_store_instance.get_config = AsyncMock(return_value={"agent_name": "x"})
    monkeypatch.setattr(
        service_chat,
        "AgentConfigStore",
        MagicMock(return_value=agent_store_instance),
    )

    pool = MagicMock()

    async def _submit(*, trace_id, coro_factory, priority):
        # 立刻起 task 但不 await，避免测试卡在 background 里
        asyncio.create_task(coro_factory())

    pool.submit = AsyncMock(side_effect=_submit)
    monkeypatch.setattr(open_chat, "get_task_pool", lambda: pool)

    return {"log_instance": log_instance, "pool": pool}


class TestParamValidation:
    """参数校验分支。"""

    def test_missing_external_user_id_returns_422(self, client, mock_infra):
        resp = client.post(
            "/atticus/chat/service-send",
            json={"question": "hi"},
        )
        # Pydantic Field(..., min_length=1) 缺失时 FastAPI 抛 422
        assert resp.status_code == 422

    def test_blank_external_user_id_returns_param_error(self, client, mock_infra):
        # 传空白字符串（min_length=1 会挡住空串，但纯空格能过）
        resp = client.post(
            "/atticus/chat/service-send",
            json={"externalUserId": "   ", "question": "hi"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"]["code"] == 10001  # PARAM_ERROR
        assert "externalUserId" in body["status"]["detail"]

    def test_blank_question_returns_param_error(self, client, mock_infra):
        resp = client.post(
            "/atticus/chat/service-send",
            json={"externalUserId": "u1", "question": "   "},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"]["code"] == 10001
        assert "question" in body["status"]["detail"]

    def test_external_user_id_exceeds_max_length_returns_422(self, client, mock_infra):
        resp = client.post(
            "/atticus/chat/service-send",
            json={"externalUserId": "x" * 129, "question": "hi"},
        )
        assert resp.status_code == 422

    def test_image_urls_field_is_ignored_by_schema(self, client, mock_infra):
        """``imageUrls`` 不在 schema 中，Pydantic 默认 forbid=False → 忽略；
        关键是 endpoint 不会把它传下去。通过断言 ``log_request`` 收到的
        ``image_urls`` 为 ``None`` 确保不误传（SSRF 安全策略）。"""
        resp = client.post(
            "/atticus/chat/service-send",
            json={
                "externalUserId": "u1",
                "question": "hi",
                "imageUrls": ["http://evil.example.com/x.png"],
            },
        )
        assert resp.status_code == 200
        assert resp.json()["status"]["code"] == 0

        log_kwargs = mock_infra["log_instance"].log_request.await_args.kwargs
        assert log_kwargs["image_urls"] is None


class TestAgentExistencePrecheck:
    """explicit agentName 预检：显式传值时若 AgentConfigStore 找不到，直接返回 param_error。"""

    def test_explicit_agent_not_found_returns_param_error(self, client, mock_infra, monkeypatch):
        store_instance = MagicMock()
        store_instance.db = object()  # truthy 即可
        store_instance.get_config = AsyncMock(return_value=None)
        monkeypatch.setattr(
            service_chat, "AgentConfigStore", MagicMock(return_value=store_instance)
        )

        resp = client.post(
            "/atticus/chat/service-send",
            json={
                "externalUserId": "u1",
                "question": "hi",
                "agentName": "no-such-agent",
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"]["code"] == 10001  # PARAM_ERROR
        assert "no-such-agent" in body["status"]["detail"]
        # 预检失败：不加锁 / 不落库 / 不 submit
        mock_infra["log_instance"].log_request.assert_not_called()
        mock_infra["pool"].submit.assert_not_called()

    def test_default_agent_skips_existence_check(self, client, mock_infra, monkeypatch):
        """未显式传 agentName 时走隐式默认值，不触发 AgentConfigStore 查询，
        对齐 /open-send-mcp 语义（chat_router 会在 fallback 阶段兜底）。"""
        store_ctor = MagicMock()
        monkeypatch.setattr(service_chat, "AgentConfigStore", store_ctor)

        resp = client.post(
            "/atticus/chat/service-send",
            json={"externalUserId": "u1", "question": "hi"},
        )
        assert resp.status_code == 200
        assert resp.json()["status"]["code"] == 0
        store_ctor.assert_not_called()


class TestConcurrencyControl:
    """锁 / lifecycle 拦截。"""

    def test_lock_busy_returns_conversation_in_progress(self, client, mock_infra, monkeypatch):
        monkeypatch.setattr(open_chat, "try_acquire_send_lock", AsyncMock(return_value=False))
        resp = client.post(
            "/atticus/chat/service-send",
            json={
                "externalUserId": "u1",
                "question": "hi",
                "sessionId": "s-existing",
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"]["code"] == 10003  # CONVERSATION_IN_PROGRESS
        # 拒绝时不应进入 lifecycle / log / submit
        mock_infra["log_instance"].log_request.assert_not_called()
        mock_infra["pool"].submit.assert_not_called()

    def test_lifecycle_reject_returns_rate_limited_and_releases_lock(
        self, client, mock_infra, monkeypatch
    ):
        release_mock = AsyncMock(return_value=None)
        monkeypatch.setattr(open_chat, "release_send_lock", release_mock)
        monkeypatch.setattr(
            open_chat,
            "lifecycle_register",
            AsyncMock(return_value=(False, 30, 30)),
        )
        resp = client.post(
            "/atticus/chat/service-send",
            json={"externalUserId": "u1", "question": "hi"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"]["code"] == 10004  # RATE_LIMITED
        # 锁必须释放
        release_mock.assert_awaited_once()
        # 不应落库 / submit
        mock_infra["log_instance"].log_request.assert_not_called()
        mock_infra["pool"].submit.assert_not_called()


class TestHappyPathAndWiring:
    """正常路径 + user_id / lock_key 透传语义。"""

    def test_happy_path_user_id_and_source_wiring(self, client, mock_infra):
        resp = client.post(
            "/atticus/chat/service-send",
            json={
                "externalUserId": "wechat_user_A",
                "question": "hello",
                "sessionId": "sess-1",
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"]["code"] == 0
        assert body["body"]["sessionId"] == "sess-1"
        assert body["body"]["traceId"]

        log_kwargs = mock_infra["log_instance"].log_request.await_args.kwargs
        # user_id 原样等于 externalUserId
        assert log_kwargs["user_id"] == "wechat_user_A"
        assert log_kwargs["session_id"] == "sess-1"
        assert log_kwargs["source"] == "service_chat"
        assert log_kwargs["ticket_id"] is None
        assert log_kwargs["image_urls"] is None
        # metadata 里不再带 service 字段（endpoint 已无 token 身份来源）；
        # model 也未指定 → metadata 整体为 None
        assert log_kwargs["metadata"] is None

        submit_kwargs = mock_infra["pool"].submit.await_args.kwargs
        assert submit_kwargs["trace_id"] == body["body"]["traceId"]
        assert callable(submit_kwargs["coro_factory"])

    def test_external_user_id_propagated_to_core(self, client, mock_infra, monkeypatch):
        """body 里的 ``externalUserId`` 会**原样**作为 ``user_id`` 传给
        ``_run_open_chat_core``；``check_user_frozen`` 内部拿到的就是这个字符串，
        运营在管理后台按此主键（如企微 userid）冻结即可。"""
        core_mock = AsyncMock(return_value=None)
        monkeypatch.setattr(open_chat, "_run_open_chat_core", core_mock)

        resp = client.post(
            "/atticus/chat/service-send",
            json={
                "externalUserId": "wechat_userid_001",
                "question": "hello",
                "sessionId": "sess-frozen",
            },
        )
        assert resp.status_code == 200
        assert resp.json()["status"]["code"] == 0

        # background task 内部 await _run_open_chat_core(...)，通过 event loop 触发；
        # TestClient 用同步方式返回，asyncio.create_task 起的 coroutine 可能还未 run。
        # pump 一下等 background task 完成（≤ 0.5s 内必然完成，因为 core_mock 是 no-op）。
        for _ in range(50):
            if core_mock.await_count > 0:
                break
            time.sleep(0.01)

        assert core_mock.await_count == 1
        core_kwargs = core_mock.await_args.kwargs
        assert core_kwargs["user_id"] == "wechat_userid_001"
        assert core_kwargs["session_id"] == "sess-frozen"
        assert core_kwargs["source"] == "service_chat"
        assert core_kwargs["image_urls"] is None

    def test_lock_key_uses_external_user_id_verbatim(self, client, mock_infra, monkeypatch):
        """``user_id`` 直接等于 ``externalUserId``（无前缀），因此 lock_key
        必然包含原始 ``externalUserId`` 字面量。"""
        captured: list[str] = []

        async def _capture(lock_key, trace_id):
            captured.append(lock_key)
            return True

        monkeypatch.setattr(open_chat, "try_acquire_send_lock", AsyncMock(side_effect=_capture))

        resp = client.post(
            "/atticus/chat/service-send",
            json={"externalUserId": "u1", "question": "hi", "sessionId": "s1"},
        )
        assert resp.status_code == 200

        assert len(captured) == 1
        # 原始 externalUserId 必须出现在 lock_key 里（send_lock_key 会以 user_id 参与拼接）
        assert "u1" in captured[0]


class TestSubmitFailureRollback:
    """加锁 + lifecycle 后、task_pool.submit 之前若任意步骤抛异常，
    必须同时释放 send lock 与 unregister lifecycle，避免残锁 / 并发计数长期占用。"""

    def test_log_request_failure_releases_lock_and_lifecycle(self, client, mock_infra, monkeypatch):
        release_mock = AsyncMock(return_value=None)
        unregister_mock = AsyncMock(return_value=None)
        monkeypatch.setattr(open_chat, "release_send_lock", release_mock)
        monkeypatch.setattr(open_chat, "lifecycle_unregister", unregister_mock)

        # log_request 抛异常，模拟 Mongo 写失败
        mock_infra["log_instance"].log_request = AsyncMock(
            side_effect=RuntimeError("mongo write failed")
        )
        monkeypatch.setattr(
            open_chat,
            "RequestLogStore",
            MagicMock(return_value=mock_infra["log_instance"]),
        )

        resp = client.post(
            "/atticus/chat/service-send",
            json={"externalUserId": "u1", "question": "hi"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"]["code"] == 10002  # INTERNAL_ERROR
        release_mock.assert_awaited_once()
        unregister_mock.assert_awaited_once()
        mock_infra["pool"].submit.assert_not_called()

    def test_submit_failure_releases_lock_and_lifecycle(self, client, mock_infra, monkeypatch):
        release_mock = AsyncMock(return_value=None)
        unregister_mock = AsyncMock(return_value=None)
        monkeypatch.setattr(open_chat, "release_send_lock", release_mock)
        monkeypatch.setattr(open_chat, "lifecycle_unregister", unregister_mock)

        # task_pool.submit 抛异常，模拟队列满 / 关闭
        pool = MagicMock()
        pool.submit = AsyncMock(side_effect=RuntimeError("task pool closed"))
        monkeypatch.setattr(open_chat, "get_task_pool", lambda: pool)

        resp = client.post(
            "/atticus/chat/service-send",
            json={"externalUserId": "u1", "question": "hi"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"]["code"] == 10002  # INTERNAL_ERROR
        release_mock.assert_awaited_once()
        unregister_mock.assert_awaited_once()


class TestModelSelection:
    """请求体 ``model`` 字段透传。白名单机制已下线，任意 model 直接放行。"""

    def test_no_model_falls_back_to_chat_model_routing(self, client, mock_infra, monkeypatch):
        """不传 model 时走 ``_resolve_chat_model``；mock 里返回 'routing-default'。"""
        monkeypatch.setattr(service_chat, "_resolve_chat_model", lambda src: "routing-default")
        core_mock = AsyncMock(return_value=None)
        monkeypatch.setattr(open_chat, "_run_open_chat_core", core_mock)

        resp = client.post(
            "/atticus/chat/service-send",
            json={"externalUserId": "u1", "question": "hi"},
        )
        assert resp.status_code == 200
        assert resp.json()["status"]["code"] == 0

        log_kwargs = mock_infra["log_instance"].log_request.await_args.kwargs
        assert log_kwargs["metadata"]["model"] == "routing-default"

        for _ in range(50):
            if core_mock.await_count > 0:
                break
            time.sleep(0.01)
        assert core_mock.await_args.kwargs["model_name"] == "routing-default"

    def test_explicit_model_overrides_routing(self, client, mock_infra, monkeypatch):
        """任意 model 直接放行，覆盖 ``chat_model_routing`` 的默认值。"""
        monkeypatch.setattr(service_chat, "_resolve_chat_model", lambda src: "routing-default")
        core_mock = AsyncMock(return_value=None)
        monkeypatch.setattr(open_chat, "_run_open_chat_core", core_mock)

        resp = client.post(
            "/atticus/chat/service-send",
            json={
                "externalUserId": "u1",
                "question": "hi",
                "model": "custom-model",
            },
        )
        assert resp.status_code == 200
        assert resp.json()["status"]["code"] == 0

        log_kwargs = mock_infra["log_instance"].log_request.await_args.kwargs
        assert log_kwargs["metadata"]["model"] == "custom-model"

        for _ in range(50):
            if core_mock.await_count > 0:
                break
            time.sleep(0.01)
        assert core_mock.await_args.kwargs["model_name"] == "custom-model"

    def test_blank_model_is_treated_as_not_provided(self, client, mock_infra, monkeypatch):
        """空白 model 视为未传，走 ``_resolve_chat_model``。"""
        monkeypatch.setattr(service_chat, "_resolve_chat_model", lambda src: "routing-default")

        resp = client.post(
            "/atticus/chat/service-send",
            json={"externalUserId": "u1", "question": "hi", "model": "   "},
        )
        assert resp.status_code == 200
        assert resp.json()["status"]["code"] == 0

        log_kwargs = mock_infra["log_instance"].log_request.await_args.kwargs
        assert log_kwargs["metadata"]["model"] == "routing-default"
