"""Base classes and result model for alert pre-verification."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class VerificationStatus(str, Enum):
    CONFIRMED = "confirmed"
    NOT_CONFIRMED = "not_confirmed"
    ERROR = "error"


@dataclass
class VerificationResult:
    """Outcome of a single pre-verification check."""

    status: VerificationStatus
    summary: str = ""
    evidence: dict[str, Any] = field(default_factory=dict)
    elapsed_ms: int = 0

    @property
    def confirmed(self) -> bool:
        return self.status == VerificationStatus.CONFIRMED

    def to_prompt_block(self) -> str:
        """Format as a text block suitable for injection into the agent query."""
        if self.status == VerificationStatus.ERROR:
            return ""
        icon = "✅" if self.confirmed else "⚠️"
        lines = [f"【验真结果】{icon} {self.summary}"]
        if self.evidence:
            for k, v in self.evidence.items():
                lines.append(f"  - {k}: {v}")
        return "\n".join(lines)


class Verifier(ABC):
    """Base class for alert verifiers.

    Each verifier decides its own lookback window based on the alert rule's
    characteristics (e.g. ``cronExpression``, ``timeWindow``).
    """

    @abstractmethod
    async def verify(
        self,
        *,
        app_name: str,
        trigger_time_ms: int,
        metadata: dict[str, Any],
    ) -> VerificationResult:
        """Run the verification check.

        Args:
            app_name: Service name (e.g. ``loan-risk-scheduler``).
            trigger_time_ms: Alert trigger time (epoch ms).  The verifier
                should compute its own ``[start, end]`` window around this.
            metadata: Full alert metadata from the ticket / payload.
        """
