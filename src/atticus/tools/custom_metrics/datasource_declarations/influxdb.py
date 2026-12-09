"""InfluxDB 1.x (InfluxQL) Datasource Declaration.

For full grammar see Feishu wiki "Grammar Essentials — All DB Types".
"""

from __future__ import annotations

from atticus.tools.custom_metrics.datasource_declarations.base import (
    DatasourceDeclaration,
)

_PROMPT_RULES = """\
- `GROUP BY` only accepts tags and `time(interval)` — grouping by a field column silently returns empty.
- Quote KEYS with double quotes and VALUES with single quotes: `WHERE "service" = 'api'`. Reversing the quotes silently returns empty.
- Use the retention policy prefix when known: `FROM "one_month"."measurement"`; bare measurement names use the default RP.
- Time: relative `time > now() - 1h` or RFC3339 `'2026-04-11T00:00:00Z'`. Other formats silently return empty.
- `LIMIT` caps points-per-series; `SLIMIT` caps the number of series — they are NOT interchangeable.
- Example: `SELECT COUNT("count") FROM "one_month"."atticus_agent_error" WHERE time > now() - 1h GROUP BY time(1m), "error_class"`.
- On empty results, verify the measurement / RP name with `SHOW MEASUREMENTS` / `SHOW RETENTION POLICIES` before guessing.
"""


DECLARATION = DatasourceDeclaration(
    db_type="influxdb",
    dialect="InfluxQL",
    prompt_rules=_PROMPT_RULES,
)
