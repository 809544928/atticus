from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from atticus.api.alert_analysis import routes as routes_mod


@pytest.fixture
def app() -> FastAPI:
    app = FastAPI()
    app.include_router(routes_mod.router)
    return app


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    return TestClient(app)


@pytest.fixture
def stub_ticket_query(monkeypatch) -> AsyncMock:
    query = AsyncMock(return_value=([], 0, None, "group-1"))
    monkeypatch.setattr(routes_mod, "fetch_alert_tickets", query)
    return query


@pytest.mark.parametrize(
    ("analysis_filter", "expected_ticket_ids", "expected_exclude_ids", "queries_analysis"),
    [
        ("all", None, None, False),
        ("invalid", None, None, False),
        ("analyzed", ["2", "3"], None, True),
        ("not_analyzed", None, ["2", "3"], True),
    ],
)
def test_analysis_filter_builds_rhino_id_constraint(
    client: TestClient,
    stub_ticket_query: AsyncMock,
    monkeypatch,
    analysis_filter: str,
    expected_ticket_ids: list[str] | None,
    expected_exclude_ids: list[str] | None,
    queries_analysis: bool,
) -> None:
    list_analyzed = AsyncMock(return_value=["3", "2"])
    monkeypatch.setattr(routes_mod, "_list_analyzed_ticket_ids", list_analyzed)

    response = client.get(
        "/atticus/alert-analysis/tickets",
        params={"groupId": "group-1", "analysisFilter": analysis_filter},
    )

    assert response.status_code == 200
    kwargs = stub_ticket_query.await_args.kwargs
    assert kwargs["ticket_ids"] == expected_ticket_ids
    assert kwargs["exclude_ticket_ids"] == expected_exclude_ids
    assert list_analyzed.await_count == int(queries_analysis)


@pytest.mark.parametrize(
    ("feedback_filter", "analysis_filter", "expected_ticket_ids", "expected_exclude_ids"),
    [
        ("feedback", "analyzed", ["2"], None),
        ("feedback", "not_analyzed", ["1"], None),
        ("no_feedback", "analyzed", ["3"], None),
        ("no_feedback", "not_analyzed", None, ["1", "2", "3"]),
    ],
)
def test_feedback_and_analysis_filters_use_intersection_semantics(
    client: TestClient,
    stub_ticket_query: AsyncMock,
    monkeypatch,
    feedback_filter: str,
    analysis_filter: str,
    expected_ticket_ids: list[str] | None,
    expected_exclude_ids: list[str] | None,
) -> None:
    monkeypatch.setattr(
        routes_mod,
        "_list_feedback_ticket_ids",
        AsyncMock(return_value=["1", "2"]),
    )
    monkeypatch.setattr(
        routes_mod,
        "_list_analyzed_ticket_ids",
        AsyncMock(return_value=["2", "3"]),
    )

    response = client.get(
        "/atticus/alert-analysis/tickets",
        params={
            "groupId": "group-1",
            "feedbackFilter": feedback_filter,
            "analysisFilter": analysis_filter,
        },
    )

    assert response.status_code == 200
    kwargs = stub_ticket_query.await_args.kwargs
    assert kwargs["ticket_ids"] == expected_ticket_ids
    assert kwargs["exclude_ticket_ids"] == expected_exclude_ids


def test_empty_analyzed_set_short_circuits_rhino_query(
    client: TestClient,
    stub_ticket_query: AsyncMock,
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        routes_mod,
        "_list_analyzed_ticket_ids",
        AsyncMock(return_value=[]),
    )

    response = client.get(
        "/atticus/alert-analysis/tickets",
        params={"groupId": "group-1", "analysisFilter": "analyzed"},
    )

    assert response.status_code == 200
    assert response.json()["body"]["total"] == 0
    stub_ticket_query.assert_not_awaited()
