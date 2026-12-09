"""Datasource Declarations registry.

Exposes ``DATASOURCE_DECLARATIONS``: a mapping from canonical ``db_type``
(lowercase) to a ``DatasourceDeclaration`` containing a full grammar
reference plus concise prompt rules for that engine.

Consumers:

    - ``query_validator`` modules use these as a knowledge base hook for
      prompt injection into the main agent.
    - The prompt template reads them via ``coordinator_base._build_prompt_variables``.

Unknown ``db_type`` values simply have no declaration and are skipped during
prompt injection.
"""

from __future__ import annotations

from atticus.tools.custom_metrics.datasource_declarations.base import (
    DatasourceDeclaration,
)
from atticus.tools.custom_metrics.datasource_declarations.clickhouse import (
    DECLARATION as _CH,
)
from atticus.tools.custom_metrics.datasource_declarations.hbase import (
    DECLARATION as _HBASE,
)
from atticus.tools.custom_metrics.datasource_declarations.hive import (
    DECLARATION as _HIVE,
)
from atticus.tools.custom_metrics.datasource_declarations.influxdb import (
    DECLARATION as _INFLUX,
)
from atticus.tools.custom_metrics.datasource_declarations.lindorm import (
    DECLARATION as _LINDORM,
)
from atticus.tools.custom_metrics.datasource_declarations.mongodb import (
    DECLARATION as _MONGO,
)
from atticus.tools.custom_metrics.datasource_declarations.mysql import (
    DECLARATION as _MYSQL,
)
from atticus.tools.custom_metrics.datasource_declarations.prometheus import (
    DECLARATION as _PROM,
)
from atticus.tools.custom_metrics.datasource_declarations.redis import (
    DECLARATION as _REDIS,
)

DATASOURCE_DECLARATIONS: dict[str, DatasourceDeclaration] = {
    _CH.db_type: _CH,
    _MYSQL.db_type: _MYSQL,
    _PROM.db_type: _PROM,
    _INFLUX.db_type: _INFLUX,
    _HIVE.db_type: _HIVE,
    _LINDORM.db_type: _LINDORM,
    _REDIS.db_type: _REDIS,
    _MONGO.db_type: _MONGO,
    _HBASE.db_type: _HBASE,
}


def get_declaration(db_type: str) -> DatasourceDeclaration | None:
    """Look up a declaration by ``db_type`` (case-insensitive). Returns None if unknown."""
    if not db_type:
        return None
    return DATASOURCE_DECLARATIONS.get(db_type.strip().lower())


__all__ = [
    "DATASOURCE_DECLARATIONS",
    "DatasourceDeclaration",
    "get_declaration",
]
