"""Tests for LifesaverClient (httpx pool + retry + cookie pass-through).

These tests use ``httpx.MockTransport`` to drive the *real* ``_get`` / ``_post``
methods (which are wrapped in ``@with_retry``) instead of patching them out.
This keeps the retry / error-translation paths in the test path.
"""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from atticus.tools.lifesaver.client import (
    LifesaverApiError,
    LifesaverClient,
    get_lifesaver_client,
)

# ── Helpers ──────────────────────────────────────────────────────────


def _make_client(handler) -> LifesaverClient:
    """Build a LifesaverClient whose underlying httpx client is driven by ``handler``.

    We keep the wrapper instance (so ``_get`` / ``_post`` still go through
    ``@with_retry``) but swap the pooled ``AsyncClient`` for a transport-backed one.
    """
    transport = httpx.MockTransport(handler)
    client = LifesaverClient(base_url="http://lifesaver.test")
    client._client = httpx.AsyncClient(transport=transport)
    return client


# ── Tests ────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_get_options_calls_correct_url_and_returns_body():
    """GET /lifesaver/options/all returns the body and forwards the cookie header."""
    captured: dict[str, httpx.Request] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["req"] = request
        return httpx.Response(
            200,
            json={"status": {"code": 0}, "body": {"datasources": ["a"], "models": []}},
            request=request,
        )

    client = _make_client(handler)
    out = await client.get_options(cookie="sid=abc")

    assert out == {"datasources": ["a"], "models": []}
    req = captured["req"]
    assert req.method == "GET"
    assert str(req.url) == "http://lifesaver.test/lifesaver/options/all"
    # httpx normalizes header names to lowercase
    assert req.headers.get("cookie") == "sid=abc"


@pytest.mark.asyncio
async def test_validate_spec_returns_body_unchanged():
    """POST /lifesaver/experiments/validate round-trips the body dict unchanged."""
    body = {
        "valid": False,
        "errors": [{"loc": ["spec", "evaluators"], "msg": "x", "type": "value_error"}],
    }
    captured: dict[str, httpx.Request] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["req"] = request
        return httpx.Response(
            200,
            json={"status": {"code": 0}, "body": body},
            request=request,
        )

    client = _make_client(handler)
    out = await client.validate_spec({"datasource": "x"}, cookie="sid")

    assert out == body
    req = captured["req"]
    assert req.method == "POST"
    assert str(req.url) == "http://lifesaver.test/lifesaver/experiments/validate"
    # The client wraps the spec under {"spec": ...}
    assert json.loads(req.read()) == {"spec": {"datasource": "x"}}


@pytest.mark.asyncio
async def test_lifesaver_error_raised_on_status_code_nonzero():
    """A non-zero ``status.code`` in the envelope is surfaced as LifesaverApiError."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"status": {"code": 500, "detail": "kaboom"}, "body": None},
            request=request,
        )

    client = _make_client(handler)
    with pytest.raises(LifesaverApiError) as ei:
        await client.get_options()
    assert "kaboom" in str(ei.value)


@pytest.mark.asyncio
async def test_lifesaver_error_wraps_http_status_error():
    """5xx responses are translated into LifesaverApiError carrying the status code."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"detail": "service down"}, request=request)

    client = _make_client(handler)
    with pytest.raises(LifesaverApiError) as ei:
        await client.get_options()
    assert "503" in str(ei.value)


@pytest.mark.asyncio
async def test_get_options_retries_on_transient_failure():
    """``@with_retry`` on ``_get`` should retry transient errors before propagating."""
    call_count = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        call_count["n"] += 1
        if call_count["n"] < 2:
            raise httpx.ConnectError("transient", request=request)
        return httpx.Response(
            200,
            json={"status": {"code": 0}, "body": {"ok": True}},
            request=request,
        )

    client = _make_client(handler)
    # Patch asyncio.sleep so the exponential backoff doesn't actually wait.
    with patch("atticus.tools.retry.asyncio.sleep", new=AsyncMock(return_value=None)):
        out = await client.get_options()

    assert out == {"ok": True}
    assert call_count["n"] >= 2  # at least one retry happened


def test_get_lifesaver_client_falls_back_to_localhost_when_unconfigured(monkeypatch):
    """When ``lifesaver_base_url`` is empty, the factory falls back to localhost."""
    from atticus.tools.lifesaver import client as mod

    monkeypatch.setattr(mod, "_client_instance", None)
    monkeypatch.setattr(mod.dynamic_settings, "lifesaver_base_url", "", raising=False)
    c = get_lifesaver_client()
    assert c is not None
    assert c.base_url == mod.DEFAULT_LOCAL_LIFESAVER_BASE_URL
    monkeypatch.setattr(mod, "_client_instance", None)
