"""Alert pre-verification: deterministic checks before agent analysis.

For template-based (non-custom) alerts with known semantics, we run a quick
verification to confirm whether the alert condition actually holds.  The result
is injected into the agent's query so it starts with ground truth instead of
guessing.

Usage::

    from atticus.services.alert_verification import pre_verify_alert

    result = await pre_verify_alert(
        config_name="P0服务异常状态码（非2xx/3xx）QPS较大",
        app_name="cn-infra-atticus-chat",
        trigger_time_ms=...,
    )

Adding a new verifier
---------------------
1.  Create ``verifiers/my_rule.py`` with a ``Verifier`` subclass.
2.  Register it in ``registry.py`` with a matching predicate.
"""

from atticus.services.alert_verification.base import (
    VerificationResult,
    VerificationStatus,
    Verifier,
)
from atticus.services.alert_verification.core import pre_verify_alert

__all__ = [
    "VerificationResult",
    "VerificationStatus",
    "Verifier",
    "pre_verify_alert",
]
