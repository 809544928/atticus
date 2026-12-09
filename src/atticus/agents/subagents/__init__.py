"""Fixed SubAgents module.

This module contains built-in subagents that are always available:
- APM Agent: Performance analysis, SLA analysis, traffic anomaly detection
- Execution Agent: Report generation and operation execution ✅
- Code Agent: Source code analysis (GitLab) ✅
- Middleware Agent: Middleware analysis (coming soon)

These are different from Custom Analysis Agents which are user-defined per app.
"""

from atticus.agents.subagents.apm_agent import (
    APM_SUBAGENT_CONFIG,
    get_subagent_def as get_apm_subagent_def,
)
from atticus.agents.subagents.apm_analysis_agent import (
    get_subagent_def as get_apm_analysis_subagent_def,
)
from atticus.agents.subagents.custom_analysis_agent import (
    CUSTOM_ANALYSIS_SUBAGENT_CONFIG,
    build_subagent_def as build_custom_subagent_def,
)
from atticus.agents.subagents.execution_agent import (
    EXECUTION_SUBAGENT_CONFIG,
    get_subagent_def as get_execution_subagent_def,
)
from atticus.agents.subagents.explore_agent import (
    get_subagent_def as get_explore_subagent_def,
)
from atticus.agents.subagents.general_purpose_agent import (
    get_subagent_def as get_general_purpose_subagent_def,
)
from atticus.agents.subagents.code_analysis_agent import (
    get_subagent_def as get_code_analysis_subagent_def,
)

__all__ = [
    # Subagent configs (for reference/testing)
    "APM_SUBAGENT_CONFIG",
    "CUSTOM_ANALYSIS_SUBAGENT_CONFIG",
    "EXECUTION_SUBAGENT_CONFIG",
    # SubagentDef functions
    "get_apm_subagent_def",
    "get_apm_analysis_subagent_def",
    "build_custom_subagent_def",
    "get_execution_subagent_def",
    "get_explore_subagent_def",
    "get_general_purpose_subagent_def",
    "get_code_analysis_subagent_def",
]

