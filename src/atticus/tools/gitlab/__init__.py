"""GitLab tools for Code Analysis subagent.

Uses GitLab REST API: files, tree, search, merge requests, commits.
Configure gitlab_instances (JSON array with url + private_token) to enable.
"""

from atticus.tools.gitlab.tools import get_tool_defs

__all__ = ["get_tool_defs"]
