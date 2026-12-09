"""Tests for ``_post_datasource_query`` error contract + per-engine timeouts.

Covers two surfaces:

1. Error messages the LLM sees — must clearly disambiguate timeout vs
   other failures and include enough numeric context (elapsed, budget,
   engine) for the agent to reason about retry strategy.
2. Per-engine read timeout selection via :class:`DatasourceQueryTimeouts`
   — Hive should get the configured 120s, unknown engines fall back to
   ``read_default``.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from atticus.tools.custom_metrics import tools as tools_module
from atticus.tools.custom_metrics.config import DatasourceQueryTimeouts
from atticus.tools.custom_metrics.tools import _post_datasource_query


@pytest.fixture(autouse=True)
def _stub_url():
    with patch.object(
        tools_module,
        "_get_custom_metrics_query_url",
        return_value="https://example.invalid/mcp/executeDatasourceQuery",
    ):
        yield


@pytest.fixture
def stub_timeouts():
    """Patch ``get_datasource_query_timeouts`` with a fully-specified
    config. Tests can override any field by passing kwargs."""

    def _apply(**overrides):
        defaults = dict(
            connect=5.0,
            write=10.0,
            pool=5.0,
            read_default=30.0,
            read_by_engine={"hive": 120.0, "hbase": 60.0},
        )
        defaults.update(overrides)
        cfg = DatasourceQueryTimeouts(**defaults)
        return patch.object(tools_module, "get_datasource_query_timeouts", return_value=cfg)

    return _apply


def _patch_httpx_client(side_effect=None, *, capture=None):
    """Patch ``httpx.AsyncClient`` so its ``post`` raises ``side_effect``.

    If ``capture`` is a dict, the constructor kwargs (including
    ``timeout``) are stored under ``capture["kwargs"]`` so tests can
    assert on them.
    """
    mock_client = MagicMock()
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=None)
    mock_client.post = AsyncMock(side_effect=side_effect)

    def factory(*args, **kwargs):
        if capture is not None:
            capture["args"] = args
            capture["kwargs"] = kwargs
        return mock_client

    return patch.object(tools_module.httpx, "AsyncClient", side_effect=factory)


# ---------------------------------------------------------------------------
# Per-engine timeout selection
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_hive_uses_long_read_timeout(stub_timeouts):
    """Hive's MR/Tez scheduling alone can take 30s+ → must get 120s
    read budget per the registered default."""
    capture: dict = {}
    with stub_timeouts(), _patch_httpx_client(httpx.ReadTimeout("read timed out"), capture=capture):
        await _post_datasource_query({"any": "payload"}, db_type="hive")
    timeout = capture["kwargs"]["timeout"]
    assert isinstance(timeout, httpx.Timeout)
    assert timeout.read == 120.0
    assert timeout.connect == 5.0  # connect axis stays short
    assert timeout.write == 10.0
    assert timeout.pool == 5.0


@pytest.mark.asyncio
async def test_unknown_engine_falls_back_to_read_default(stub_timeouts):
    capture: dict = {}
    with stub_timeouts(), _patch_httpx_client(httpx.ReadTimeout("read timed out"), capture=capture):
        await _post_datasource_query({"any": "payload"}, db_type="future_engine")
    assert capture["kwargs"]["timeout"].read == 30.0


@pytest.mark.asyncio
async def test_missing_db_type_falls_back_to_read_default(stub_timeouts):
    """Legacy callers without engine context use ``read_default``."""
    capture: dict = {}
    with stub_timeouts(), _patch_httpx_client(httpx.ReadTimeout("read timed out"), capture=capture):
        await _post_datasource_query({"any": "payload"})  # no db_type kwarg
    assert capture["kwargs"]["timeout"].read == 30.0


@pytest.mark.asyncio
async def test_db_type_is_case_insensitive(stub_timeouts):
    capture: dict = {}
    with stub_timeouts(), _patch_httpx_client(httpx.ReadTimeout("read timed out"), capture=capture):
        await _post_datasource_query({"any": "payload"}, db_type="HIVE")
    assert capture["kwargs"]["timeout"].read == 120.0


# ---------------------------------------------------------------------------
# Error message contract
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_read_timeout_message_names_engine_and_budgets(stub_timeouts):
    with stub_timeouts(), _patch_httpx_client(httpx.ReadTimeout("read timed out")):
        result = await _post_datasource_query({"any": "payload"}, db_type="redis")
    assert "TIMEOUT" in result
    assert "engine = redis" in result
    assert "ReadTimeout" in result
    assert "read=30" in result
    # Read-timeout-specific guidance: agent should shrink scope.
    assert "smaller scope" in result.lower() or "narrower" in result.lower()


@pytest.mark.asyncio
async def test_connect_timeout_message_does_not_suggest_shrinking_scope(
    stub_timeouts,
):
    """Connect timeout = transport issue, not query complexity → the
    'shrink scope' guidance would mislead the agent into pointless
    retries on smaller queries."""
    with stub_timeouts(), _patch_httpx_client(httpx.ConnectTimeout("could not connect")):
        result = await _post_datasource_query({"any": "payload"}, db_type="redis")
    assert "TIMEOUT" in result
    assert "ConnectTimeout" in result
    assert "transport" in result.lower()
    assert "smaller scope" not in result.lower()


@pytest.mark.asyncio
async def test_transport_error_does_not_say_timeout(stub_timeouts):
    with stub_timeouts(), _patch_httpx_client(httpx.ConnectError("name resolution failed")):
        result = await _post_datasource_query({"any": "payload"}, db_type="redis")
    assert "TIMEOUT" not in result
    assert "failed" in result.lower()
    assert "ConnectError" in result


@pytest.mark.asyncio
async def test_unknown_exception_preserves_class_name(stub_timeouts):
    with stub_timeouts(), _patch_httpx_client(RuntimeError("boom")):
        result = await _post_datasource_query({"any": "payload"}, db_type="redis")
    assert "TIMEOUT" not in result
    assert "RuntimeError" in result
    assert "boom" in result


# ---------------------------------------------------------------------------
# DatasourceQueryTimeouts.read_for direct contract
# ---------------------------------------------------------------------------


def test_read_for_returns_default_on_unknown_engine():
    cfg = DatasourceQueryTimeouts()
    assert cfg.read_for("totally_made_up") == cfg.read_default


def test_read_for_handles_none_and_empty():
    cfg = DatasourceQueryTimeouts()
    assert cfg.read_for(None) == cfg.read_default
    assert cfg.read_for("") == cfg.read_default
    assert cfg.read_for("   ") == cfg.read_default


def test_read_for_normalizes_case_and_whitespace():
    cfg = DatasourceQueryTimeouts(read_by_engine={"hive": 120.0})
    assert cfg.read_for("HIVE") == 120.0
    assert cfg.read_for(" hive ") == 120.0


def test_default_overrides_match_registered_definition():
    """The pydantic defaults here must match
    ``infra.config_definitions.ALL_CONFIG_DEFINITIONS['datasource_query_timeouts']``
    so first-launch and tests-without-config produce the same numbers
    operators see in the dynamic settings UI."""
    from atticus.infra.config_definitions import ALL_CONFIG_DEFINITIONS

    definition = ALL_CONFIG_DEFINITIONS["datasource_query_timeouts"]
    default_cfg = DatasourceQueryTimeouts.model_validate_json(definition.default_value)
    assert default_cfg.connect == 5.0
    assert default_cfg.write == 10.0
    assert default_cfg.pool == 5.0
    assert default_cfg.read_default == 30.0
    assert default_cfg.read_by_engine == {"hive": 120.0, "hbase": 60.0}
