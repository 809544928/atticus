"""ClickHouse Datasource Declaration.

For full grammar see Feishu wiki "Grammar Essentials — All DB Types".
"""

from __future__ import annotations

from atticus.tools.custom_metrics.datasource_declarations.base import (
    DatasourceDeclaration,
)

_PROMPT_RULES = """\
- Absolute-time strings MUST include timezone: `toDateTime('2026-01-01 00:00:00', 'Asia/Shanghai')`. Omitting the timezone causes silent 8-hour offsets.
- Time bucketing: `toStartOfHour(ts)` or `toStartOfInterval(ts, INTERVAL 5 MINUTE)`.
- Example: `SELECT service, count() AS cnt FROM events WHERE timestamp >= now() - INTERVAL 1 HOUR GROUP BY service ORDER BY cnt DESC LIMIT 20`.
"""


DECLARATION = DatasourceDeclaration(
    db_type="clickhouse",
    dialect="ClickHouse SQL",
    prompt_rules=_PROMPT_RULES,
)
