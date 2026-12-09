"""MongoDB Datasource Declaration.

Backed by alert-core ``MongoQueryExecutorV2``.

Strategy: this declaration intentionally has an EMPTY ``prompt_rules`` —
mongo's per-engine syntax guidance (the alert-private JSON envelope,
Extended JSON v2 for BSON types, the ``$out``/``$merge``/``$function``/
``$accumulator`` blacklist, the ``{"op":"listCollections"}`` escape
hatch) lives in the ``execute_datasource_query`` tool description and
in the validator's rejection messages.

Why keep the declaration at all: the schema block in the system prompt
template renders ``### MONGODB — MongoDB JSON Envelope`` plus the
configured collection list. That tells the agent which collections are
available and what dialect string to associate with them — independent
of whether per-engine teaching text is also injected.

The ``Critical Query Rules`` section is omitted entirely when
``prompt_rules`` is empty; see ``template.jinja2`` /
``patrol_template.jinja2`` / ``chat_agent.jinja2`` conditional rendering.
"""

from __future__ import annotations

from atticus.tools.custom_metrics.datasource_declarations.base import (
    DatasourceDeclaration,
)

DECLARATION = DatasourceDeclaration(
    db_type="mongodb",
    dialect="MongoDB JSON Envelope",
    prompt_rules="",
)
