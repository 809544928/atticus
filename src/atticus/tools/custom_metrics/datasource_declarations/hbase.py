"""HBase Datasource Declaration.

Backed by alert-core ``HBaseQueryExecutorV2``.

Strategy: this declaration intentionally has an EMPTY ``prompt_rules`` —
hbase's per-engine syntax guidance (the JSON envelope, the 6 read-only
ops, the ``cf:qualifier`` column reference convention, the write-keys
blacklist) lives in the ``execute_datasource_query`` tool description
and in the validator's rejection messages. The ``describe`` op is
intentionally NOT taught at all: schema discovery happens at config
time via the UI, and at runtime the agent should rely on collection /
table / column metadata that the user defined in their SOP or the
explicit instruction — not stumble around with describe.

Why keep the declaration at all: the schema block in the system prompt
template renders ``### HBASE — HBase JSON DSL`` plus the configured
table list. That tells the agent which tables are available and what
dialect string to associate with them — independent of whether
per-engine teaching text is also injected.

The ``Critical Query Rules`` section is omitted entirely when
``prompt_rules`` is empty; see ``template.jinja2`` /
``patrol_template.jinja2`` / ``chat_agent.jinja2`` conditional rendering.
"""

from __future__ import annotations

from atticus.tools.custom_metrics.datasource_declarations.base import (
    DatasourceDeclaration,
)

DECLARATION = DatasourceDeclaration(
    db_type="hbase",
    dialect="HBase JSON DSL",
    prompt_rules="",
)
