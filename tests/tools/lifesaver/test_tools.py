"""Tests for experiment harness LangChain tool wrappers."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock

import pytest

from atticus.tools.lifesaver.client import LifesaverApiError
from atticus.tools.lifesaver.tools import _get_experiment_options


@pytest.mark.asyncio
async def test_get_experiment_options_returns_ok_envelope(monkeypatch):
    fake_client = AsyncMock()
    fake_client.get_options.return_value = {"datasources": ["alf_logs"], "models": ["gpt-4o"]}
    monkeypatch.setattr(
        "atticus.tools.lifesaver.tools.get_lifesaver_client",
        lambda: fake_client,
    )
    monkeypatch.setattr(
        "atticus.tools.lifesaver.tools._read_cookie",
        lambda: "sid=abc",
    )
    out = json.loads(await _get_experiment_options())
    assert out["status"] == "ok"
    assert out["data"]["datasources"] == ["alf_logs"]
    fake_client.get_options.assert_awaited_once_with(cookie="sid=abc")


@pytest.mark.asyncio
async def test_get_lifesaver_client_defaults_to_local_url_when_unconfigured(monkeypatch):
    from atticus.tools.lifesaver import client as lifesaver_client

    monkeypatch.setattr(lifesaver_client.dynamic_settings, "lifesaver_base_url", "")
    monkeypatch.setattr(lifesaver_client, "_client_instance", None)

    client = lifesaver_client.get_lifesaver_client()

    assert client is not None
    assert client.base_url == "http://127.0.0.1:8110"


@pytest.mark.asyncio
async def test_get_experiment_options_surfaces_lifesaver_error(monkeypatch):
    fake_client = AsyncMock()
    fake_client.get_options.side_effect = LifesaverApiError("upstream down", code=502)
    monkeypatch.setattr(
        "atticus.tools.lifesaver.tools.get_lifesaver_client",
        lambda: fake_client,
    )
    monkeypatch.setattr(
        "atticus.tools.lifesaver.tools._read_cookie",
        lambda: "",
    )
    out = json.loads(await _get_experiment_options())
    assert out["status"] == "error"
    assert "upstream down" in out["message"]


@pytest.mark.asyncio
async def test_get_experiment_options_error_envelope_code_is_always_symbolic_string(monkeypatch):
    """Even when upstream raises with an int .code (HTTP 503), the envelope's `code` stays symbolic."""
    fake_client = AsyncMock()
    fake_client.get_options.side_effect = LifesaverApiError("get_options: HTTP 503", code=503)
    monkeypatch.setattr("atticus.tools.lifesaver.tools.get_lifesaver_client", lambda: fake_client)
    monkeypatch.setattr("atticus.tools.lifesaver.tools._read_cookie", lambda: "")
    out = json.loads(await _get_experiment_options())
    assert out["status"] == "error"
    assert isinstance(out["code"], str), (
        f"expected str code, got {type(out['code']).__name__}: {out['code']!r}"
    )
    assert out["code"] == "lifesaver_error"
    assert "503" in out["message"]  # HTTP code still surfaces via message


@pytest.mark.asyncio
async def test_try_sample_preview_passes_payload(monkeypatch):
    fake_client = AsyncMock()
    fake_client.try_sample.return_value = {"record_id": "abc", "tags": ["alpha"]}
    monkeypatch.setattr("atticus.tools.lifesaver.tools.get_lifesaver_client", lambda: fake_client)
    monkeypatch.setattr("atticus.tools.lifesaver.tools._read_cookie", lambda: "")
    from atticus.tools.lifesaver.tools import _try_sample_preview

    out = json.loads(
        await _try_sample_preview(
            datasource="alf_logs",
            include_tags=["alpha"],
            exclude_tags=[],
            metadata_filters=[],
            time_range=None,
        )
    )
    assert out["status"] == "ok"
    assert out["data"]["record_id"] == "abc"
    expected_payload = {
        "datasource": "alf_logs",
        "include_tags": ["alpha"],
        "exclude_tags": [],
        "metadata_filters": [],
    }
    fake_client.try_sample.assert_awaited_once_with(expected_payload, cookie=None)


@pytest.mark.asyncio
async def test_try_sample_preview_includes_time_range_when_provided(monkeypatch):
    fake_client = AsyncMock()
    fake_client.try_sample.return_value = {"record_id": "x"}
    monkeypatch.setattr("atticus.tools.lifesaver.tools.get_lifesaver_client", lambda: fake_client)
    monkeypatch.setattr("atticus.tools.lifesaver.tools._read_cookie", lambda: "")
    from atticus.tools.lifesaver.tools import _try_sample_preview

    await _try_sample_preview(
        datasource="alf_logs",
        time_range={"start": "2026-01-01T00:00:00Z", "end": "2026-01-02T00:00:00Z"},
    )
    payload = fake_client.try_sample.call_args.args[0]
    assert payload["time_range"]["start"] == "2026-01-01T00:00:00Z"


@pytest.mark.asyncio
async def test_try_sample_preview_serializes_time_range_model(monkeypatch):
    fake_client = AsyncMock()
    fake_client.try_sample.return_value = {"record_id": "x"}
    monkeypatch.setattr("atticus.tools.lifesaver.tools.get_lifesaver_client", lambda: fake_client)
    monkeypatch.setattr("atticus.tools.lifesaver.tools._read_cookie", lambda: "")
    from atticus.tools.lifesaver.tools import TimeRangeInput, _try_sample_preview

    await _try_sample_preview(
        datasource="alf_logs",
        time_range=TimeRangeInput(
            start="2026-01-01T00:00:00Z",
            end="2026-01-02T00:00:00Z",
        ),
    )

    payload = fake_client.try_sample.call_args.args[0]
    assert payload["time_range"] == {
        "start": "2026-01-01T00:00:00Z",
        "end": "2026-01-02T00:00:00Z",
    }


@pytest.mark.asyncio
async def test_try_sample_preview_metadata_filters_accepts_dicts(monkeypatch):
    """Handler accepts metadata_filters as raw dicts and forwards them unchanged."""
    fake_client = AsyncMock()
    fake_client.try_sample.return_value = {"record_id": "x"}
    monkeypatch.setattr("atticus.tools.lifesaver.tools.get_lifesaver_client", lambda: fake_client)
    monkeypatch.setattr("atticus.tools.lifesaver.tools._read_cookie", lambda: "")
    from atticus.tools.lifesaver.tools import _try_sample_preview

    filters = [{"key": "user_id", "operator": "eq", "value": 42}]
    await _try_sample_preview(datasource="alf_logs", metadata_filters=filters)
    sent = fake_client.try_sample.call_args.args[0]
    assert sent["metadata_filters"] == [{"key": "user_id", "operator": "eq", "value": 42}]


@pytest.mark.asyncio
async def test_try_sample_preview_metadata_filters_accepts_pydantic_instances(monkeypatch):
    """Handler serializes MetadataFilterInput instances via model_dump() in payload."""
    fake_client = AsyncMock()
    fake_client.try_sample.return_value = {"record_id": "x"}
    monkeypatch.setattr("atticus.tools.lifesaver.tools.get_lifesaver_client", lambda: fake_client)
    monkeypatch.setattr("atticus.tools.lifesaver.tools._read_cookie", lambda: "")
    from atticus.tools.lifesaver.tools import MetadataFilterInput, _try_sample_preview

    instances = [MetadataFilterInput(key="user_id", operator="eq", value=42)]
    await _try_sample_preview(datasource="alf_logs", metadata_filters=instances)
    sent = fake_client.try_sample.call_args.args[0]
    assert sent["metadata_filters"] == [{"key": "user_id", "operator": "eq", "value": 42}]


@pytest.mark.asyncio
async def test_dry_run_evaluator_passes_payload(monkeypatch):
    fake_client = AsyncMock()
    fake_client.dry_run_evaluator.return_value = {
        "step1_preview": {"record_id": "r1"},
        "step3_judgment": {"score": {"value": "good"}},
    }
    monkeypatch.setattr("atticus.tools.lifesaver.tools.get_lifesaver_client", lambda: fake_client)
    monkeypatch.setattr("atticus.tools.lifesaver.tools._read_cookie", lambda: "")
    from atticus.tools.lifesaver.tools import _dry_run_evaluator

    out = json.loads(
        await _dry_run_evaluator(
            datasource="alf_logs",
            evaluator={
                "kind": "rule",
                "target": "trace",
                "criterion": "x",
                "rule": "true",
                "score_schema": {"data_type": "boolean"},
            },
            query={},
            record_id=None,
        )
    )
    assert out["status"] == "ok"
    assert out["data"]["step3_judgment"]["score"]["value"] == "good"
    payload = fake_client.dry_run_evaluator.call_args.args[0]
    assert payload["datasource"] == "alf_logs"
    assert payload["evaluator"]["kind"] == "rule"


@pytest.mark.asyncio
async def test_list_existing_experiments_requires_keyword(monkeypatch):
    """Skill rules: AI must pass a keyword. Empty keyword → invalid_args."""
    monkeypatch.setattr(
        "atticus.tools.lifesaver.tools.get_lifesaver_client",
        lambda: AsyncMock(),
    )
    from atticus.tools.lifesaver.tools import _list_existing_experiments

    out = json.loads(await _list_existing_experiments(keyword=""))
    assert out["status"] == "error"
    assert out["code"] == "invalid_args"


@pytest.mark.asyncio
async def test_list_existing_experiments_passes_keyword_and_paging(monkeypatch):
    fake_client = AsyncMock()
    fake_client.list_experiments.return_value = {"items": [{"experiment_id": "exp1"}], "total": 1}
    monkeypatch.setattr("atticus.tools.lifesaver.tools.get_lifesaver_client", lambda: fake_client)
    monkeypatch.setattr("atticus.tools.lifesaver.tools._read_cookie", lambda: "")
    from atticus.tools.lifesaver.tools import _list_existing_experiments

    out = json.loads(await _list_existing_experiments(keyword="risk", page=1, page_size=5))
    assert out["status"] == "ok"
    fake_client.list_experiments.assert_awaited_once_with(
        keyword="risk",
        datasource=None,
        page=1,
        page_size=5,
        cookie=None,
    )


@pytest.mark.asyncio
async def test_validate_experiment_spec_passes_payload(monkeypatch):
    fake_client = AsyncMock()
    fake_client.validate_spec.return_value = {"valid": True, "errors": []}
    monkeypatch.setattr("atticus.tools.lifesaver.tools.get_lifesaver_client", lambda: fake_client)
    monkeypatch.setattr("atticus.tools.lifesaver.tools._read_cookie", lambda: "sid=abc")
    from atticus.tools.lifesaver.tools import _validate_experiment_spec

    out = json.loads(await _validate_experiment_spec(spec={"datasource": "x"}))
    assert out["status"] == "ok"
    assert out["data"]["valid"] is True
    fake_client.validate_spec.assert_awaited_once_with({"datasource": "x"}, cookie="sid=abc")


@pytest.mark.asyncio
async def test_build_experiment_harness_tools_yields_all_five_names():
    from atticus.tools.lifesaver.tools import build_experiment_harness_tools

    tools = await build_experiment_harness_tools()
    names = sorted(getattr(t, "name", "") for t in tools)
    assert names == [
        "dry_run_evaluator",
        "get_experiment_options",
        "list_existing_experiments",
        "try_sample_preview",
        "validate_experiment_spec",
    ]
