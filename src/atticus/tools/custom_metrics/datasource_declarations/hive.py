"""Hive (HiveQL) Datasource Declaration.

For full grammar see Feishu wiki "Grammar Essentials — All DB Types".

NOTE: Hive usage in Atticus is low-frequency; this declaration is
intentionally minimal to keep prompt tokens low. The validator's rejection
rules cover the most common cross-dialect mistakes; expand only when
rejection data shows the agent actually needs more Hive guidance.
"""

from __future__ import annotations

from atticus.tools.custom_metrics.datasource_declarations.base import (
    DatasourceDeclaration,
)

_PROMPT_RULES = """\
- Time functions: `current_timestamp()`, `unix_timestamp()`, `from_unixtime(...)`, `date_sub(...)`. Bucketing: `date_format(ts, 'yyyy-MM-dd HH:00:00')` (lowercase).
- ALWAYS filter the partition column (typically `dt`) in WHERE — missing partition filter triggers full-table scans that can take hours.
- Example: `SELECT date_format(event_time, 'yyyy-MM-dd HH:00:00') AS hour, COUNT(*) FROM events WHERE dt >= date_sub(current_date(), 1) GROUP BY date_format(event_time, 'yyyy-MM-dd HH:00:00') LIMIT 100`.
"""


DECLARATION = DatasourceDeclaration(
    db_type="hive",
    dialect="HiveQL",
    prompt_rules=_PROMPT_RULES,
)
