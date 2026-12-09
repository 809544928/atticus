"""MySQL Datasource Declaration.

For full grammar see Feishu wiki "Grammar Essentials — All DB Types".
"""

from __future__ import annotations

from atticus.tools.custom_metrics.datasource_declarations.base import (
    DatasourceDeclaration,
)

_PROMPT_RULES = """\
- Time bucketing: `DATE_FORMAT(col, '%Y-%m-%d %H:00:00')` — MySQL has no `date_trunc`.
- Pair `LIMIT` with `ORDER BY` whenever deterministic pagination matters; otherwise the result row order is undefined.
- Example: `SELECT DATE_FORMAT(created_at, '%Y-%m-%d %H:00:00') AS hour, COUNT(*) AS cnt FROM orders WHERE created_at >= NOW() - INTERVAL 1 DAY GROUP BY hour ORDER BY hour LIMIT 100`.
"""


DECLARATION = DatasourceDeclaration(
    db_type="mysql",
    dialect="MySQL SQL",
    prompt_rules=_PROMPT_RULES,
)
