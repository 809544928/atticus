"""Tests for ``resolve_alert_group_tags``.

Locks in the two contracts that matter for the on-call group Langfuse tag:

1. When ``payload["groupId"]`` is present we hit the alert API directly
   and produce ``group:<name>`` — no mongo fallback needed.
2. When ``payload`` is missing ``groupId`` but the request_log row for
   ``trace_id`` has ``metadata.groupId`` we fall back to mongo and still
   produce the tag. This is the key reanalyze / recovery contract:
   groupId is always written to mongo, so the tag must always be derivable.

Also locks in the upstream transport contract used by the resolver
(:meth:`AlertApiClient.get_group_name_by_id`): the anonymous
``/v2/alertGroup/list?id=<gid>`` endpoint MUST be called without a
``Cookie`` header — the cookie-gated variant returned 401 in production
and silently dropped on-call group tags.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from atticus.services.agent_run_service import resolve_alert_group_tags
from atticus.tools.alert_api.client import AlertApiClient


class _FakeCollection:
    def __init__(self, doc: dict | None) -> None:
        self._doc = doc

    async def find_one(self, *_args, **_kwargs):
        return self._doc


class _FakeDB:
    def __init__(self, doc: dict | None) -> None:
        self._coll = _FakeCollection(doc)

    def __getitem__(self, _name: str):
        return self._coll


def _patch_alert_client(group_list):
    """Build a fake AlertApiClient whose ``get_group_name_by_id`` mirrors the
    anonymous /v2/alertGroup/list?id=<gid> upstream behaviour.

    ``group_list`` is a list of ``{"id": "<gid>", "name": "<name>"}`` dicts —
    same shape the production code used to consume from ``list_groups`` — to
    keep the tests resilient to the underlying transport choice.
    """
    name_by_id = {str(g.get("id", "")).strip(): str(g.get("name") or "") for g in group_list}

    async def _get_group_name_by_id(group_id):
        return name_by_id.get(str(group_id or "").strip()) or None

    client = SimpleNamespace(get_group_name_by_id=_get_group_name_by_id)
    return patch(
        "atticus.tools.alert_api.client.get_alert_client",
        return_value=client,
    )


def _patch_request_log_store(doc: dict | None):
    store = SimpleNamespace(db=_FakeDB(doc), collection_name="request_logs")
    return patch(
        "atticus.infra.database.RequestLogStore",
        return_value=store,
    )


@pytest.mark.asyncio
async def test_resolves_from_payload():
    groups = [{"id": "464", "name": "SRE值班组"}]
    with _patch_alert_client(groups):
        tags = await resolve_alert_group_tags({"groupId": "464"})
    assert tags == ["group:SRE值班组"]


@pytest.mark.asyncio
async def test_falls_back_to_request_log_when_payload_missing_group_id():
    """Mirrors recovery path: in-memory payload drops groupId but mongo has it."""
    groups = [{"id": "7", "name": "PaymentOps"}]
    doc = {"metadata": {"groupId": "7"}}
    with _patch_alert_client(groups), _patch_request_log_store(doc):
        tags = await resolve_alert_group_tags({}, trace_id="trace-abc")
    assert tags == ["group:PaymentOps"]


@pytest.mark.asyncio
async def test_accepts_snake_case_group_id_in_payload():
    groups = [{"id": "1", "name": "X"}]
    with _patch_alert_client(groups):
        tags = await resolve_alert_group_tags({"group_id": "1"})
    assert tags == ["group:X"]


@pytest.mark.parametrize("group_id", ["", "0", None])
@pytest.mark.asyncio
async def test_treats_empty_and_zero_as_missing(group_id):
    """``0`` is AlertConfig.groupId int default — never a real group."""
    with _patch_request_log_store(None):
        tags = await resolve_alert_group_tags({"groupId": group_id}, trace_id=None)
    assert tags == []


@pytest.mark.asyncio
async def test_returns_empty_when_group_id_not_in_list():
    groups = [{"id": "464", "name": "SRE值班组"}]
    with _patch_alert_client(groups):
        tags = await resolve_alert_group_tags({"groupId": "999"})
    assert tags == []


@pytest.mark.asyncio
async def test_returns_empty_when_alert_client_unavailable():
    with patch(
        "atticus.tools.alert_api.client.get_alert_client",
        return_value=None,
    ):
        tags = await resolve_alert_group_tags({"groupId": "464"})
    assert tags == []


@pytest.mark.asyncio
async def test_returns_empty_when_upstream_raises():
    failing = SimpleNamespace(get_group_name_by_id=AsyncMock(side_effect=RuntimeError("boom")))
    with patch(
        "atticus.tools.alert_api.client.get_alert_client",
        return_value=failing,
    ):
        tags = await resolve_alert_group_tags({"groupId": "464"})
    assert tags == []


# -----------------------------------------------------------------------------
# AlertApiClient.get_group_name_by_id — upstream transport contract
# -----------------------------------------------------------------------------


class _CapturingTransport(httpx.MockTransport):
    """Captures each request so we can assert on path / headers / params."""

    def __init__(self, response_json: dict) -> None:
        self.requests: list[httpx.Request] = []

        def _handler(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            return httpx.Response(200, json=response_json)

        super().__init__(_handler)


def _client_with_transport(transport: httpx.MockTransport) -> AlertApiClient:
    client = AlertApiClient(base_url="https://alert.example.com")
    # Swap in a transport-backed client so we can intercept httpx calls
    # without touching the network.
    client._client = httpx.AsyncClient(transport=transport)
    return client


def _clear_group_name_cache() -> None:
    from atticus.tools.alert_api import client as _client_mod

    _client_mod._group_name_by_id_cache.clear()


@pytest.mark.asyncio
async def test_get_group_name_by_id_uses_anonymous_endpoint_without_cookie():
    """Regression: the cookie-gated endpoint returned 401 in production."""
    _clear_group_name_cache()
    transport = _CapturingTransport(
        {
            "status": {"code": 0, "detail": "", "serverResponseTime": 0},
            "body": {
                "alertGroupVOList": [{"id": 464, "name": "催收中台oncall群-web"}],
                "totalCount": 1,
            },
        }
    )
    client = _client_with_transport(transport)
    try:
        name = await client.get_group_name_by_id("464")
    finally:
        await client.close()

    assert name == "催收中台oncall群-web"
    assert len(transport.requests) == 1
    req = transport.requests[0]
    assert req.url.path == "/v2/alertGroup/list"
    assert req.url.params.get("id") == "464"
    assert "cookie" not in {h.lower() for h in req.headers.keys()}


@pytest.mark.asyncio
async def test_get_group_name_by_id_returns_none_on_empty_body():
    _clear_group_name_cache()
    transport = _CapturingTransport(
        {
            "status": {"code": 0, "detail": "", "serverResponseTime": 0},
            "body": {"alertGroupVOList": [], "totalCount": 0},
        }
    )
    client = _client_with_transport(transport)
    try:
        name = await client.get_group_name_by_id("999999")
    finally:
        await client.close()
    assert name is None


@pytest.mark.asyncio
async def test_get_group_name_by_id_caches_per_id():
    _clear_group_name_cache()
    transport = _CapturingTransport(
        {
            "status": {"code": 0, "detail": "", "serverResponseTime": 0},
            "body": {
                "alertGroupVOList": [{"id": 7, "name": "INFRA"}],
                "totalCount": 1,
            },
        }
    )
    client = _client_with_transport(transport)
    try:
        n1 = await client.get_group_name_by_id("7")
        n2 = await client.get_group_name_by_id("7")
    finally:
        await client.close()
    assert n1 == "INFRA"
    assert n2 == "INFRA"
    assert len(transport.requests) == 1  # second call served from cache
