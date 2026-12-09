"""Unit tests for GET /atticus/agent/config/{agent_name}/sop.

该 endpoint 供 rag 企微机器人 ``/sop`` 命令使用，判断 agent 是否已配置
飞书 SOP 目录（``feishu_root_link``）。刻意不加鉴权：仅返回"配没配 +
引导文案"，不暴露具体 URL；rag 侧解析契约见
``rag-api/.../AtticusAdminClient.querySopConfig``。

响应契约（对齐 atticus 全局 ``{status:{code,detail}, body:{...}}``）：
- HTTP 200 恒成立；
- ``status.code=0`` 表示查询流程本身成功（agent 不存在也算成功查询到"未配置"）；
- ``body.enabled`` bool，``body.hint`` 可选字符串。
"""

from __future__ import annotations

from typing import Any, Optional
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from atticus.api.agent import agent_config_routes as routes_mod
from atticus.models.common_schemas import BizCode

AGENT_NAME = "agent_x"


@pytest.fixture
def app() -> FastAPI:
    app = FastAPI()
    app.include_router(routes_mod.router)
    return app


def _install_store(monkeypatch, *, doc: Optional[dict[str, Any]], has_db: bool = True) -> None:
    """把 ``AgentConfigStore`` 换成返回给定 doc 的 stub。"""

    class _Store:
        def __init__(self) -> None:
            self.db = MagicMock() if has_db else None

        async def get_config(self, name: str) -> Optional[dict[str, Any]]:  # noqa: ARG002
            return doc

    monkeypatch.setattr(routes_mod, "AgentConfigStore", _Store)


def _status(resp_json: dict[str, Any]) -> dict[str, Any]:
    return resp_json.get("status") or {}


def _body(resp_json: dict[str, Any]) -> dict[str, Any]:
    return resp_json.get("body") or {}


# ────────────────────────── happy paths ──────────────────────────


def test_enabled_when_feishu_root_link_present(app, monkeypatch):
    _install_store(
        monkeypatch,
        doc={"agent_name": AGENT_NAME, "feishu_root_link": "https://x.feishu.cn/wiki/xxx"},
    )
    with TestClient(app) as client:
        resp = client.get(f"/atticus/agent/config/{AGENT_NAME}/sop")

    assert resp.status_code == 200
    data = resp.json()
    assert _status(data)["code"] == BizCode.SUCCESS
    body = _body(data)
    assert body["enabled"] is True
    # enabled=true 时 hint 必须为 null / 空，避免遮盖 rag 侧默认目录提示文案
    assert body.get("hint") in (None, "")


def test_disabled_when_feishu_root_link_missing(app, monkeypatch):
    """agent 存在但没设置飞书链接 → enabled=false + hint 提示补充。"""
    _install_store(monkeypatch, doc={"agent_name": AGENT_NAME, "feishu_root_link": None})
    with TestClient(app) as client:
        resp = client.get(f"/atticus/agent/config/{AGENT_NAME}/sop")

    assert resp.status_code == 200
    data = resp.json()
    assert _status(data)["code"] == BizCode.SUCCESS
    body = _body(data)
    assert body["enabled"] is False
    assert body["hint"]
    assert "feishu_root_link" in body["hint"]


def test_disabled_when_feishu_root_link_blank(app, monkeypatch):
    """空白字符串等价于未配置。"""
    _install_store(monkeypatch, doc={"agent_name": AGENT_NAME, "feishu_root_link": "   "})
    with TestClient(app) as client:
        resp = client.get(f"/atticus/agent/config/{AGENT_NAME}/sop")

    data = resp.json()
    body = _body(data)
    assert body["enabled"] is False
    assert "feishu_root_link" in body["hint"]


def test_disabled_when_agent_not_found(app, monkeypatch):
    """agent 不存在也算查询成功（enabled=false + 更具体的 hint）。"""
    _install_store(monkeypatch, doc=None)
    with TestClient(app) as client:
        resp = client.get(f"/atticus/agent/config/{AGENT_NAME}/sop")

    assert resp.status_code == 200
    data = resp.json()
    assert _status(data)["code"] == BizCode.SUCCESS
    body = _body(data)
    assert body["enabled"] is False
    assert AGENT_NAME in body["hint"]
    assert "未找到" in body["hint"]


# ────────────────────────── error paths ──────────────────────────


def test_mongodb_not_configured_returns_internal_error(app, monkeypatch):
    """MongoDB 未配置时用业务码返回，避免 rag 侧看到 5xx。"""
    _install_store(monkeypatch, doc=None, has_db=False)
    with TestClient(app) as client:
        resp = client.get(f"/atticus/agent/config/{AGENT_NAME}/sop")

    assert resp.status_code == 200
    status = _status(resp.json())
    assert status["code"] == BizCode.INTERNAL_ERROR
    assert "MongoDB" in status["detail"]


def test_get_config_exception_returns_internal_error(app, monkeypatch):
    """底层异常统一收敛为 INTERNAL_ERROR + 固定文案；
    原始异常的字符串**不得**回传到接口 detail，避免把 MongoDB 连接串 /
    内部路径等敏感基础设施信息泄露到调用方响应体。"""

    class _Store:
        def __init__(self) -> None:
            self.db = MagicMock()

        async def get_config(self, name: str):  # noqa: ARG002
            raise RuntimeError("mongodb://user:secret@host/atticus internal boom")

    monkeypatch.setattr(routes_mod, "AgentConfigStore", _Store)

    with TestClient(app) as client:
        resp = client.get(f"/atticus/agent/config/{AGENT_NAME}/sop")

    assert resp.status_code == 200
    status = _status(resp.json())
    assert status["code"] == BizCode.INTERNAL_ERROR
    detail = status["detail"]
    assert "mongodb://" not in detail
    assert "secret" not in detail
    assert "boom" not in detail
    assert detail  # 至少有个固定文案


def test_no_dependency_on_current_user(app, monkeypatch):
    """确认 endpoint 不依赖 ``get_current_user``（无鉴权 = rag 直接 GET 即可）。

    这里不注入任何 ``dependency_overrides``；如果 endpoint 声明了 cookie 鉴权，
    ``get_current_user`` 会读 chidori cookie 抛 401。能拿到 200 就意味着没挂鉴权依赖。
    """
    _install_store(
        monkeypatch,
        doc={"agent_name": AGENT_NAME, "feishu_root_link": "https://x.feishu.cn/wiki/xxx"},
    )
    with TestClient(app) as client:
        resp = client.get(f"/atticus/agent/config/{AGENT_NAME}/sop")
    assert resp.status_code == 200
    assert _status(resp.json())["code"] == BizCode.SUCCESS
