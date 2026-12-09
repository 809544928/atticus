"""Tests for atticus-stats Skill 脚本（parser + 渲染 + 退出码）。"""

import importlib.util
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
_STATS_SCRIPT = _REPO / ".cursor/skills/atticus-stats/scripts/stats.py"


def _load_stats():
    spec = importlib.util.spec_from_file_location("atticus_skill_stats", _STATS_SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(name="cli")
def cli_fixture():
    return _load_stats()


def test_tag_multi_maps_to_list(cli):
    parser = cli.build_parser()
    ns = parser.parse_args(
        ["tag-stats", "--range", "7d", "--tag", "印尼", "--tag", "墨西哥"]
    )
    assert ns.tag == ["印尼", "墨西哥"]
    assert ns.range == "7d"
    assert ns.format == "json"


def test_business_line_multi_maps_to_list(cli):
    parser = cli.build_parser()
    ns = parser.parse_args(
        ["tag-stats", "--business-line", "风控", "--business-line", "基础架构"]
    )
    assert ns.business_line == ["风控", "基础架构"]


def test_tag_stats_defaults(cli):
    parser = cli.build_parser()
    ns = parser.parse_args(["tag-stats"])
    assert ns.sort_by == "llm_cost"
    assert ns.sort_order == "desc"
    assert ns.tag is None
    assert ns.business_line is None


def test_missing_api_base_returns_exit_code_2(cli, monkeypatch, capsys):
    monkeypatch.delenv("ATTICUS_API_BASE", raising=False)
    monkeypatch.setattr(cli, "_load_file_config", lambda: {})
    code = cli.main(["tag-stats", "--range", "7d"])
    assert code == 2
    err = capsys.readouterr().err
    assert "API" in err


def test_print_table_renders_null_and_cost(cli, capsys):
    cli._print_table(
        {
            "rows": [
                {
                    "business_line": "风控",
                    "agent_count": 2,
                    "alert_analysis_count": 5,
                    "inspection_count": 10,
                    "conversation_count": 3,
                    "alert_feedback_rate": None,
                    "inspection_feedback_rate": 0.35,
                    "llm_cost": 1234.5,
                }
            ],
            "total_cost": 1234.5,
        }
    )
    out = capsys.readouterr().out
    assert "35.00%" in out
    assert "$1,234.50" in out
    assert " - " in out or "| -" in out


def test_get_body_raises_on_nonzero_status(cli):
    class _Resp:
        def raise_for_status(self):
            return None

        def json(self):
            return {"status": {"code": 10001, "detail": "boom"}, "body": {}}

    with pytest.raises(RuntimeError, match="boom"):
        cli._get_body(_Resp())
