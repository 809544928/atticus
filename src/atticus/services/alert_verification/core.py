"""High-level entry point for alert pre-verification."""

from __future__ import annotations

import logging
import time
from typing import Any, Optional

from atticus.services.alert_verification.base import VerificationResult, VerificationStatus
from atticus.services.alert_verification.registry import match_verifier

logger = logging.getLogger(__name__)


async def pre_verify_alert(
    *,
    config_name: str,
    app_name: str,
    trigger_time_ms: int,
    business_type: str = "",
    metadata: Optional[dict[str, Any]] = None,
) -> Optional[VerificationResult]:
    """Run pre-verification for an alert if a matching verifier exists.

    Returns ``None`` when no verifier matches (caller should proceed normally).
    """
    meta = metadata or {}
    config_id = str(meta.get("configId") or meta.get("alertConfigId") or "").strip()
    if not config_id:
        logger.debug("Skipping verification: no configId in metadata for '%s'", config_name)
        return None

    verifier = match_verifier(config_name, business_type, metadata)
    if verifier is None:
        return None

    t0 = time.monotonic()
    try:
        result = await verifier.verify(
            app_name=app_name,
            trigger_time_ms=trigger_time_ms,
            metadata=metadata or {},
        )
        result.elapsed_ms = int((time.monotonic() - t0) * 1000)
        logger.info(
            "Pre-verification done: config_name='%s' status=%s elapsed=%dms",
            config_name,
            result.status.value,
            result.elapsed_ms,
        )
        return result
    except Exception:
        elapsed = int((time.monotonic() - t0) * 1000)
        logger.exception("Pre-verification failed for config_name='%s'", config_name)
        return VerificationResult(
            status=VerificationStatus.ERROR,
            summary="验真过程异常，跳过验真",
            elapsed_ms=elapsed,
        )
