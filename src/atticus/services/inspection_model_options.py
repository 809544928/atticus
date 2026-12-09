"""Selectable inspection task models per user (from dynamic config)."""

from __future__ import annotations

import json
import logging
from typing import Any

from atticus.infra.auth import CurrentUser
from atticus.infra.config import get_config_value

logger = logging.getLogger(__name__)


def _parse_options_config() -> dict[str, Any]:
    raw = get_config_value("inspection_model_options") or "{}"
    try:
        cfg = json.loads(raw) if isinstance(raw, str) else raw
    except (json.JSONDecodeError, TypeError):
        logger.warning("inspection_model_options parse error")
        return {}
    return cfg if isinstance(cfg, dict) else {}


def _normalize_employee_id(x: Any) -> str:
    if isinstance(x, str):
        return x.strip()
    if isinstance(x, int):
        return str(x).strip()
    return ""


def _extra_models_for_user(cfg: dict[str, Any], en: str) -> list[str]:
    """Models from employeeGroups + legacy byEmployee (not in default yet — caller merges)."""
    out: list[str] = []
    seen_local: set[str] = set()

    groups = cfg.get("employeeGroups")
    if isinstance(groups, list):
        for g in groups:
            if not isinstance(g, dict):
                continue
            emps = g.get("employees")
            models = g.get("models")
            if not isinstance(emps, list) or not isinstance(models, list):
                continue
            member_ids = {_normalize_employee_id(e) for e in emps}
            member_ids.discard("")
            if not en or en not in member_ids:
                continue
            for x in models:
                if not isinstance(x, str) or not x.strip():
                    continue
                k = x.strip()
                if k not in seen_local:
                    seen_local.add(k)
                    out.append(k)

    # Legacy: { "工号": ["模型", ...] }
    by_emp = cfg.get("byEmployee")
    if isinstance(by_emp, dict) and en and en in by_emp:
        extra = by_emp[en]
        if isinstance(extra, list):
            for x in extra:
                if not isinstance(x, str) or not x.strip():
                    continue
                k = x.strip()
                if k not in seen_local:
                    seen_local.add(k)
                    out.append(k)

    return out


def get_inspection_model_options_for_user(user: CurrentUser) -> list[str]:
    """Return ordered model names (``llm_model_config`` keys) for the current user.

    - ``default``: base list for everyone.
    - ``employeeGroups``: each item has ``employees`` (工号列表) and ``models`` (该组共用的额外模型);
      user's 工号命中某一组则合并该组 ``models``。
    - ``byEmployee`` (legacy): ``{工号: [模型...]}``，等价于每组只有一名员工。
    """
    cfg = _parse_options_config()
    default_list = cfg.get("default")
    if not isinstance(default_list, list):
        default_list = []

    keys: list[str] = []
    for x in default_list:
        if isinstance(x, str) and x.strip():
            keys.append(x.strip())

    en = (user.employee_number or "").strip()
    for k in _extra_models_for_user(cfg, en):
        if k not in keys:
            keys.append(k)

    return keys


def get_inspection_default_pool() -> str | None:
    """Pool name from ``inspection_model_options.defaultPool`` (or None).

    The user's chosen model stays the primary; this pool is only consulted as a
    fallback source (``model_router.pick``) when the primary call fails.
    """
    cfg = _parse_options_config()
    dp = cfg.get("defaultPool")
    return dp.strip() if isinstance(dp, str) and dp.strip() else None
