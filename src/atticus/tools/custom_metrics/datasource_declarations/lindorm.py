"""Lindorm SQL Datasource Declaration.

For full grammar see Feishu wiki "Grammar Essentials — All DB Types".

NOTE: Lindorm usage in Atticus is low-frequency; this declaration is
intentionally minimal to keep prompt tokens low. The validator's rejection
rules cover the most common cross-dialect mistakes; expand only when
rejection data shows the agent actually needs more Lindorm guidance.
"""

from __future__ import annotations

from atticus.tools.custom_metrics.datasource_declarations.base import (
    DatasourceDeclaration,
)

_PROMPT_RULES = """\
- Filter on the primary-key / rowkey / tag columns whenever possible — non-PK predicates trigger full-table scans.
- Time is an explicit timestamp column (typically epoch ms or us). Use direct comparisons or epoch arithmetic on that column, not `INTERVAL` syntax.
- Example: `SELECT providerId, orderId, overdueDays FROM overdue_event WHERE providerId = 'provider-id' LIMIT 100`.
"""


DECLARATION = DatasourceDeclaration(
    db_type="lindorm",
    dialect="Lindorm SQL",
    prompt_rules=_PROMPT_RULES,
)
