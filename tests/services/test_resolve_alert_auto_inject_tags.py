"""Tests for ``resolve_alert_auto_inject_tags`` and ``is_auto_injected``."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from atticus.services.agent_run_service import (
    is_auto_injected,
    resolve_alert_auto_inject_tags,
    resolve_alert_langfuse_tags,
)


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


def _patch_request_log_store(doc: dict | None):
    store = SimpleNamespace(db=_FakeDB(doc), collection_name="request_logs")
    return patch(
        "atticus.infra.database.RequestLogStore",
        return_value=store,
    )


@pytest.mark.parametrize(
    "alert_type,expected",
    [
        ("CUSTOMIZE", False),
        ("customize", False),
        ("C", False),
        ("APM_SLA", True),
        ("A", True),
        ("", None),
        ("  ", None),
    ],
)
def test_is_auto_injected(alert_type, expected):
    assert is_auto_injected(alert_type) is expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload,expected",
    [
        ({"alertType": "CUSTOMIZE"}, ["auto_inject:false"]),
        ({"alertType": "APM_SLA"}, ["auto_inject:true"]),
        ({"alert_type": "CUSTOMIZE"}, ["auto_inject:false"]),
        ({"businessType": "C"}, []),
    ],
)
async def test_resolves_from_payload(payload, expected):
    tags = await resolve_alert_auto_inject_tags(payload)
    assert tags == expected


@pytest.mark.asyncio
async def test_falls_back_to_request_log_when_payload_missing_alert_type():
    doc = {"metadata": {"alertType": "CUSTOMIZE"}}
    with _patch_request_log_store(doc):
        tags = await resolve_alert_auto_inject_tags({}, trace_id="trace-abc")
    assert tags == ["auto_inject:false"]


@pytest.mark.asyncio
async def test_returns_empty_when_alert_type_missing():
    with _patch_request_log_store(None):
        tags = await resolve_alert_auto_inject_tags({}, trace_id=None)
    assert tags == []


@pytest.mark.asyncio
async def test_resolve_alert_langfuse_tags_merges_group_and_auto_inject():
    groups = [{"id": "464", "name": "SRE值班组"}]

    async def _get_group_name_by_id(group_id):
        return "SRE值班组" if str(group_id) == "464" else None

    client = SimpleNamespace(get_group_name_by_id=_get_group_name_by_id)
    with patch("atticus.tools.alert_api.client.get_alert_client", return_value=client):
        tags = await resolve_alert_langfuse_tags(
            {"groupId": "464", "alertType": "APM_SLA"},
        )
    assert tags == ["group:SRE值班组", "auto_inject:true"]
