"""Redis Datasource Declaration.

Backed by alert-core ``RedisQueryExecutorV2`` (read-only command whitelist
+ binary-safe ``b64:`` value encoding).

Strategy: this declaration intentionally has an EMPTY ``prompt_rules`` —
Redis grammar is mostly LLM-known (redis-cli is in pretraining), and the
alert-private constraints (25-command whitelist, ``KEYS`` ban, ``b64:``
prefix contract) are taught **on demand** via:

- The ``execute_datasource_query`` tool's ``statement`` parameter
  description (a one-time minimal hint at tool-call time).
- :mod:`atticus.tools.custom_metrics.validator_redis` rejection messages
  (full whitelist + corrective hints emitted only when the LLM writes
  something that fails static validation).
- :func:`atticus.tools.custom_metrics.validator_autocorrect.auto_correct`
  for the single most common reflex error (``KEYS pattern`` → ``SCAN ...``).

The user-supplied ``Schema`` block (datasource name + concrete Redis
keys + business descriptions configured under
``metrics_sources[].tables``) is still injected by the prompt template
— that is per-agent business knowledge the LLM has no way to derive.
Mirroring Prometheus's UX, ``tables[].name`` carries a concrete Redis
key (e.g. ``user:1001``, ``queue:tasks``) rather than a glob pattern,
so the agent can read it with ``HGETALL`` / ``LRANGE`` /
``SMEMBERS`` directly without an extra SCAN round-trip.

The ``Critical Query Rules`` section is omitted entirely when
``prompt_rules`` is empty, see ``template.jinja2`` /
``patrol_template.jinja2`` conditional rendering.
"""

from __future__ import annotations

from atticus.tools.custom_metrics.datasource_declarations.base import (
    DatasourceDeclaration,
)

DECLARATION = DatasourceDeclaration(
    db_type="redis",
    dialect="Redis Read-Only Command",
    prompt_rules="",
)
