"""Tests for inspection_model_options resolution."""

import json
from unittest.mock import patch

from atticus.infra.auth import CurrentUser
from atticus.services.inspection_model_options import get_inspection_model_options_for_user


def _user(en: str) -> CurrentUser:
    return CurrentUser(mail="u@test", name="u", employee_number=en)


@patch("atticus.services.inspection_model_options.get_config_value")
def test_default_only(mock_get):
    mock_get.return_value = json.dumps({"default": ["m1", "m2"]})
    assert get_inspection_model_options_for_user(_user("99")) == ["m1", "m2"]


@patch("atticus.services.inspection_model_options.get_config_value")
def test_employee_groups_shared_models(mock_get):
    mock_get.return_value = json.dumps(
        {
            "default": ["a"],
            "employeeGroups": [
                {"employees": ["100", "200"], "models": ["b", "c"]},
            ],
        }
    )
    assert get_inspection_model_options_for_user(_user("200")) == ["a", "b", "c"]


@patch("atticus.services.inspection_model_options.get_config_value")
def test_legacy_byEmployee(mock_get):
    mock_get.return_value = json.dumps(
        {"default": ["a"], "byEmployee": {"300": ["x"]}},
    )
    assert get_inspection_model_options_for_user(_user("300")) == ["a", "x"]


@patch("atticus.services.inspection_model_options.get_config_value")
def test_dedupe_default_first(mock_get):
    mock_get.return_value = json.dumps(
        {
            "default": ["a", "b"],
            "employeeGroups": [{"employees": ["1"], "models": ["b", "c"]}],
        }
    )
    assert get_inspection_model_options_for_user(_user("1")) == ["a", "b", "c"]
