"""Internal agents that are not exposed via routing/UI.

These agents are intended to be invoked directly from server-side code
(e.g. handlers, services) for lightweight LLM tasks. They are NOT registered
in ``static_router`` and do NOT appear in ``/api/agents`` listings.
"""

from atticus.agents.internal.fast_task_agent import FastTaskAgent

__all__ = ["FastTaskAgent"]
