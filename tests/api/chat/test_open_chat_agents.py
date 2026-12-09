"""Tests for ``GET /atticus/chat/open-agents``.

覆盖 plan §3.2：
- ``langfuse-analyst`` agent_type 被过滤。
- 空 description 返回空字符串。
- ``AGENT_NAME_DEFAULT`` 命中时 ``isDefault=True``。
- limit 超过 200 触发 FastAPI 422（``ge/le`` 校验）。
- search 参数透传到 ``AgentConfigStore.list_configs``。
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from atticus.api.chat import open_chat_mcp
from atticus.infra.agent_config_store import AGENT_NAME_DEFAULT


@pytest.fixture
def app():
    app = FastAPI()
    app.include_router(open_chat_mcp.router)
    return app


@pytest.fixture
def client(app):
    return TestClient(app)


def _make_store(configs):
    """构造一个 AgentConfigStore 替身：``db`` 非 None，``list_configs`` 固定返回 configs。"""
    instance = MagicMock()
    instance.db = object()
    instance.list_configs = AsyncMock(return_value=configs)
    return instance


class TestListOpenAgents:
    """``/open-agents`` 主要分支。"""

    def test_filters_out_langfuse_analyst(self, client):
        store = _make_store(
            [
                {"agent_name": "default", "agent_type": "system", "description": "默认"},
                {"agent_name": "custom-1", "agent_type": "custom", "description": ""},
                {"agent_name": "chat-helper", "agent_type": "chat-agent", "description": "x"},
                {"agent_name": "langfuse-analyst", "agent_type": "langfuse-analyst", "description": "y"},
            ]
        )
        with patch(
            "atticus.api.chat.open_chat_mcp.AgentConfigStore", return_value=store
        ):
            resp = client.get("/atticus/chat/open-agents")

        assert resp.status_code == 200
        body = resp.json()["body"]
        names = [a["agentName"] for a in body["agents"]]
        assert "langfuse-analyst" not in names
        assert names == ["default", "custom-1", "chat-helper"]

    def test_empty_description_returns_empty_string(self, client):
        store = _make_store(
            [{"agent_name": "no-desc", "agent_type": "custom", "description": None}]
        )
        with patch(
            "atticus.api.chat.open_chat_mcp.AgentConfigStore", return_value=store
        ):
            resp = client.get("/atticus/chat/open-agents")
        body = resp.json()["body"]
        assert body["agents"][0]["description"] == ""

    def test_is_default_flag(self, client):
        store = _make_store(
            [
                {"agent_name": AGENT_NAME_DEFAULT, "agent_type": "system", "description": ""},
                {"agent_name": "other", "agent_type": "custom", "description": ""},
            ]
        )
        with patch(
            "atticus.api.chat.open_chat_mcp.AgentConfigStore", return_value=store
        ):
            resp = client.get("/atticus/chat/open-agents")
        items = {a["agentName"]: a["isDefault"] for a in resp.json()["body"]["agents"]}
        assert items[AGENT_NAME_DEFAULT] is True
        assert items["other"] is False

    @pytest.mark.parametrize("limit", [0, 201, 500])
    def test_limit_out_of_range_returns_422(self, client, limit):
        # 不需要 mock store，FastAPI 在路由层就 422 拦下了
        resp = client.get(f"/atticus/chat/open-agents?limit={limit}")
        assert resp.status_code == 422

    def test_search_param_passed_through(self, client):
        store = _make_store([])
        with patch(
            "atticus.api.chat.open_chat_mcp.AgentConfigStore", return_value=store
        ):
            resp = client.get("/atticus/chat/open-agents?search=k8s&limit=10")
        assert resp.status_code == 200
        store.list_configs.assert_awaited_once_with(skip=0, limit=10, search="k8s")

    def test_returns_empty_when_db_unavailable(self, client):
        store = MagicMock()
        store.db = None
        store.list_configs = AsyncMock()
        with patch(
            "atticus.api.chat.open_chat_mcp.AgentConfigStore", return_value=store
        ):
            resp = client.get("/atticus/chat/open-agents")
        assert resp.json()["body"]["agents"] == []
        store.list_configs.assert_not_called()

    def test_skips_entries_without_agent_name(self, client):
        store = _make_store(
            [
                {"agent_name": "", "agent_type": "custom", "description": ""},
                {"agent_name": "ok", "agent_type": "custom", "description": ""},
            ]
        )
        with patch(
            "atticus.api.chat.open_chat_mcp.AgentConfigStore", return_value=store
        ):
            resp = client.get("/atticus/chat/open-agents")
        names = [a["agentName"] for a in resp.json()["body"]["agents"]]
        assert names == ["ok"]
