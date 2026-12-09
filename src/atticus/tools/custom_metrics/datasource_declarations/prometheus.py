"""Prometheus (PromQL) Datasource Declaration.

For full grammar see Feishu wiki "Grammar Essentials — All DB Types".
"""

from __future__ import annotations

from atticus.tools.custom_metrics.datasource_declarations.base import (
    DatasourceDeclaration,
)

_PROMPT_RULES = """\
- Label filters go inside braces: `up{cluster="prod", job=~"api.*"}`.
- Counter metrics MUST be wrapped in a range vector: `rate(metric[5m])` or `increase(metric[5m])`. Raw counter values are meaningless.
- Time range is passed via tool params (`time_from` / `time_to`), NEVER inside the expression. Use `topk(N, expr)` to limit rows.
- Example: `sum by (service) (rate(http_requests_total{job="api"}[5m]))`.
"""


DECLARATION = DatasourceDeclaration(
    db_type="prometheus",
    dialect="PromQL",
    prompt_rules=_PROMPT_RULES,
)
