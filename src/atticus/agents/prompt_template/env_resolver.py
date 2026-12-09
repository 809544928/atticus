"""Resolve Env section (Section 2) variables for the prompt template.

- version, observability_stack, deployment_platform: from config center (single key prompt_env_config, JSON).
- region: from environment variable zone.
- infra_stack: fixed "python".
"""

from __future__ import annotations

import json
import os
from typing import Any

_DEFAULT_ENV = {
    "version": "1.0",
    "observability_stack": "langfuse",
    "deployment_platform": "k8s",
}


def get_prompt_env() -> dict[str, Any]:
    """Build the Env section dict for the template.

    Reads prompt_env_config (JSON) from config center; overlays region from
    env var zone and infra_stack = "python".
    """
    try:
        from atticus.infra.config import dynamic_settings

        raw = getattr(dynamic_settings, "prompt_env_config", None)
        if raw:
            data = json.loads(raw) if isinstance(raw, str) else raw
            cfg = {**_DEFAULT_ENV, **{k: v for k, v in data.items() if k in _DEFAULT_ENV}}
        else:
            cfg = dict(_DEFAULT_ENV)
    except Exception:
        cfg = dict(_DEFAULT_ENV)

    return {
        "version": str(cfg.get("version", _DEFAULT_ENV["version"])),
        "region": os.environ.get("zone", ""),
        "infra_stack": "k8s -> docker -> linux -> python",
        "observability_stack": str(cfg.get("observability_stack", _DEFAULT_ENV["observability_stack"])),
        "deployment_platform": str(cfg.get("deployment_platform", _DEFAULT_ENV["deployment_platform"])),
    }
