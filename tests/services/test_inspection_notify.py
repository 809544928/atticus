"""Tests for URL generation helpers in inspection notification services."""

from unittest.mock import patch

import pytest

BASE = "https://atticus.example.com"


# ── inspection_notify._inspection_task_config_url ──────────────────────────


@pytest.mark.parametrize(
    "task_id,expected_suffix",
    [
        ("abc123", "/inspection/tasks/abc123"),
        ("id with space", "/inspection/tasks/id%20with%20space"),
    ],
)
@patch("atticus.services.inspection_notify.dynamic_settings")
def test_inspection_task_config_url(mock_settings, task_id, expected_suffix):
    mock_settings.atticus_admin_url = BASE
    from atticus.services.inspection_notify import _inspection_task_config_url

    url = _inspection_task_config_url(task_id)
    assert url is not None
    assert url == f"{BASE}{expected_suffix}"
    assert "?taskId=" not in url


@patch("atticus.services.inspection_notify.dynamic_settings")
def test_inspection_task_config_url_no_base(mock_settings):
    mock_settings.atticus_admin_url = ""
    from atticus.services.inspection_notify import _inspection_task_config_url

    assert _inspection_task_config_url("abc") is None


# ── inspection_adoption_reminder._task_detail_url ──────────────────────────
# inspection_adoption_reminder imports _app_public_base from inspection_notify,
# so we patch dynamic_settings on inspection_notify.


@patch("atticus.services.inspection_notify.dynamic_settings")
def test_adoption_reminder_task_detail_url(mock_settings):
    mock_settings.atticus_admin_url = BASE
    from atticus.services.inspection_adoption_reminder import _task_detail_url

    url = _task_detail_url("task-001")
    assert url == f"{BASE}/inspection/tasks/task-001"
    assert "?taskId=" not in url


@patch("atticus.services.inspection_notify.dynamic_settings")
def test_adoption_reminder_task_detail_url_no_base(mock_settings):
    mock_settings.atticus_admin_url = ""
    from atticus.services.inspection_adoption_reminder import _task_detail_url

    assert _task_detail_url("task-001") is None


# ── inspection_auto_adoption._task_detail_url ──────────────────────────────
# inspection_auto_adoption also imports _app_public_base from inspection_notify.


@patch("atticus.services.inspection_notify.dynamic_settings")
def test_auto_adoption_task_detail_url(mock_settings):
    mock_settings.atticus_admin_url = BASE
    from atticus.services.inspection_auto_adoption import _task_detail_url

    url = _task_detail_url("task-xyz")
    assert url == f"{BASE}/inspection/tasks/task-xyz"
    assert "?taskId=" not in url


@patch("atticus.services.inspection_notify.dynamic_settings")
def test_auto_adoption_task_detail_url_no_base(mock_settings):
    mock_settings.atticus_admin_url = ""
    from atticus.services.inspection_auto_adoption import _task_detail_url

    assert _task_detail_url("task-xyz") is None


# ── history URL should remain unchanged ────────────────────────────────────


@patch("atticus.services.inspection_notify.dynamic_settings")
def test_auto_adoption_history_url_unchanged(mock_settings):
    mock_settings.atticus_admin_url = BASE
    from atticus.services.inspection_auto_adoption import _history_url

    url = _history_url("task-abc")
    assert url is not None
    assert "inspection/history" in url
    assert "taskId=task-abc" in url
