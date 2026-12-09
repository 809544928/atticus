"""Verifier registry: maps alert rules to their verifier implementations.

Each entry has a predicate that matches on (config_name, business_type, metadata)
and a verifier instance to run when matched.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Callable, Optional

from atticus.services.alert_verification.base import Verifier
from atticus.services.alert_verification.verifiers.abnormal_status_code import (
    AbnormalStatusCodeVerifier,
)
from atticus.services.alert_verification.verifiers.availability_low_success_rate import (
    AvailabilityLowSuccessRateVerifier,
)
from atticus.services.alert_verification.verifiers.error_log_count import (
    ErrorLogCountVerifier,
)
from atticus.services.alert_verification.verifiers.qps_drop_to_zero import (
    QpsDropToZeroVerifier,
)

logger = logging.getLogger(__name__)

MatchPredicate = Callable[[str, str, dict[str, Any]], bool]


@dataclass
class _RegistryEntry:
    predicate: MatchPredicate
    verifier: Verifier
    description: str = ""


VERIFIER_REGISTRY: list[_RegistryEntry] = [
    _RegistryEntry(
        predicate=lambda name, biz, meta: "异常状态码" in name and ("非2xx" in name or "非2" in name),
        verifier=AbnormalStatusCodeVerifier(),
        description="服务异常状态码（非2xx/3xx）QPS较大",
    ),
    _RegistryEntry(
        predicate=lambda name, biz, meta: "ERROR日志" in name and "数量较多" in name,
        verifier=ErrorLogCountVerifier(),
        description="服务每分钟ERROR日志数量较多",
    ),
    _RegistryEntry(
        predicate=lambda name, biz, meta: _is_availability_low_success_rule(name, biz, meta),
        verifier=AvailabilityLowSuccessRateVerifier(),
        description="服务请求成功率较低",
    ),
    _RegistryEntry(
        predicate=lambda name, biz, meta: _is_qps_drop_to_zero_rule(name, biz, meta),
        verifier=QpsDropToZeroVerifier(),
        description="服务QPS跌为0/骤跌为0",
    ),
]


_SKIP_BUSINESS_TYPES = frozenset({"CUSTOMIZE"})


def match_verifier(
    config_name: str,
    business_type: str = "",
    metadata: Optional[dict[str, Any]] = None,
) -> Optional[Verifier]:
    """Find a registered verifier for the given alert.

    Returns None immediately for CUSTOMIZE alerts — custom rules have
    user-defined logic that we cannot generically verify.

    Iterates ``VERIFIER_REGISTRY`` in order; returns the first match or None.
    """
    bt = (business_type or "").strip().upper()
    if bt in _SKIP_BUSINESS_TYPES:
        logger.debug("Skipping verification for CUSTOMIZE alert: '%s'", config_name)
        return None

    meta = metadata or {}
    for entry in VERIFIER_REGISTRY:
        try:
            if entry.predicate(config_name, business_type, meta):
                logger.info(
                    "Matched verifier '%s' for config_name='%s'",
                    entry.description or type(entry.verifier).__name__,
                    config_name,
                )
                return entry.verifier
        except Exception:
            logger.warning("Verifier predicate error for '%s'", entry.description, exc_info=True)
    return None


def _is_availability_low_success_rule(config_name: str, business_type: str, metadata: dict[str, Any]) -> bool:
    if (business_type or "").strip().upper() != "APM_SLA":
        return False

    query_config = metadata.get("queryConfig")
    if not isinstance(query_config, dict):
        return "服务请求成功率较低" in config_name

    template_rule = query_config.get("templateRule")
    if not isinstance(template_rule, dict):
        return "服务请求成功率较低" in config_name

    template_type = str(template_rule.get("templateType") or "").strip().upper()
    sub_type = str(template_rule.get("subType") or "").strip().upper()
    if template_type == "SLA" and sub_type == "AVAILABILITY":
        return True
    return "服务请求成功率较低" in config_name


def _is_qps_drop_to_zero_rule(config_name: str, business_type: str, metadata: dict[str, Any]) -> bool:
    if (business_type or "").strip().upper() != "APM_UP_DOWN_STREAM":
        return False

    script = ""
    query_config = metadata.get("queryConfig")
    if isinstance(query_config, dict):
        script = str(query_config.get("script") or "")

    if ("QPS跌为0" in config_name) or ("QPS骤跌为0" in config_name):
        return True
    return "qps_now == 0" in script and ("min_qps_before" in script or "min_request_count" in script)
