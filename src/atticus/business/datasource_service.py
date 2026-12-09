"""Data source discovery service.

Handles querying external systems (alert-api, executeDatasourceQuery)
for data source listing, table discovery, and column discovery.
"""

import logging
from dataclasses import dataclass
from typing import Any

import httpx

from atticus.infra.config import dynamic_settings

logger = logging.getLogger(__name__)

# ============================================================================
# Constants
# ============================================================================

SUPPORTED_TYPES = [
    "influxdb",
    "mysql",
    "prometheus",
    "clickhouse",
    "lindorm",
    "hive",
    "redis",
    "mongodb",
    "hbase",
]

# Types that support schema discovery via executeDatasourceQuery.
# Prometheus supports label (column) discovery only.
# MongoDB uses alert's ``{"op":"listCollections"}`` op + ``$sample``
# pipeline (see _discover_*_mongodb).
# HBase uses alert's ``{"op":"list_namespaces"}`` / ``{"op":"list"}``
# / ``{"op":"scan", limit:50}`` for namespace / table / column
# discovery respectively (see _discover_*_hbase).
# Redis is intentionally excluded — there's no schema concept; users
# enter concrete keys manually under metrics_sources[].tables[].name.
SCHEMA_DISCOVERABLE_TYPES = {
    "mysql",
    "clickhouse",
    "influxdb",
    "hive",
    "lindorm",
    "prometheus",
    "mongodb",
    "hbase",
}

# type → statement for table / measurement discovery
# Prometheus has no table discovery — metrics are entered manually.
TABLE_DISCOVERY_SQL: dict[str, str] = {
    "mysql": "SHOW TABLES",
    "clickhouse": "SHOW TABLES",
    "influxdb": "SHOW MEASUREMENTS",
    "hive": "SHOW TABLES",
    "lindorm": "SHOW TABLES",
    "mongodb": "__MONGODB_SPECIAL__",  # uses {"op":"listCollections"}, see _discover_tables_mongodb
    "hbase": "__HBASE_SPECIAL__",  # uses {"op":"list", "namespace":"..."}, see _discover_tables_hbase
}

# Types that support database-level discovery (SHOW DATABASES).
# HBase has no SQL "database" concept but its ``namespace`` plays the
# same role in the UI: the user picks a namespace first, tables under
# it are discovered next. We reuse the database/tables flow rather
# than introducing a parallel "namespace/tables" code path.
DATABASE_DISCOVERABLE_TYPES = {"clickhouse", "mysql", "hive", "hbase"}

DATABASE_DISCOVERY_SQL: dict[str, str] = {
    "clickhouse": "SHOW DATABASES",
    "mysql": "SHOW DATABASES",
    "hive": "SHOW DATABASES",
    "hbase": "__HBASE_SPECIAL__",  # uses {"op":"list_namespaces"}, see _discover_databases_hbase
}

# type → statement template for column / field discovery ({table} placeholder)
# InfluxDB uses a special multi-step flow (see _discover_columns_influxdb).
# Prometheus uses PromQL execution (see _discover_columns_prometheus).
COLUMN_DISCOVERY_SQL: dict[str, str] = {
    "mysql": "SHOW COLUMNS FROM `{table}`",
    "clickhouse": "DESC `{table}`",
    "influxdb": "__INFLUXDB_SPECIAL__",  # handled separately
    "hive": "DESC {table}",
    "lindorm": "DESC {table}",
    "prometheus": "__PROMETHEUS_SPECIAL__",  # handled separately
    "mongodb": "__MONGODB_SPECIAL__",  # uses $sample pipeline, see _discover_columns_mongodb
    # HBase intentionally absent: rowKey is the only addressable index
    # and column families / qualifiers are not standard "columns" the
    # agent must know up front (alert returns the whole row when the
    # statement omits the ``columns`` array). Users may still add
    # cf:qualifier hints manually for wide tables — see frontend
    # ``edit.tsx`` cf:qualifier (可选) cell.
}

# Columns returned by Prometheus that are not user-defined labels
_PROMETHEUS_META_COLUMNS = {"__name__", "timestamp", "value"}


# ============================================================================
# Return types (plain dataclasses, no Pydantic dependency)
# ============================================================================


@dataclass
class DataSourceInfo:
    name: str
    type: str


@dataclass
class ColumnInfo:
    name: str
    type: str = ""


@dataclass
class RetentionPolicyInfo:
    name: str
    duration: str = ""
    is_default: bool = False


# ============================================================================
# Service
# ============================================================================


class DataSourceService:
    """Stateless service for data source schema discovery."""

    # ---------- Config accessors ----------

    @staticmethod
    def _get_alert_api_base() -> str:
        return getattr(dynamic_settings, "alert_api_base_url", "") or ""

    @staticmethod
    def _get_query_url() -> str:
        return getattr(dynamic_settings, "custom_metrics_query_url", "") or ""

    # ---------- Core query ----------

    async def execute_query(self, datasource_name: str, statement: str) -> Any:
        """Execute a statement via the datasource query endpoint.

        Returns:
            Parsed JSON response.

        Raises:
            ValueError: If the query endpoint is not configured.
            httpx.HTTPError: If the HTTP request fails.
        """
        url = self._get_query_url()
        if not url:
            raise ValueError("Datasource query endpoint not configured")

        payload = {
            "datasource": {"name": datasource_name},
            "statement": statement,
        }

        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(url, json=payload)
            resp.raise_for_status()
            return resp.json()

    # ---------- Listing ----------

    async def list_available(self, ds_type: str) -> list[DataSourceInfo]:
        """Fetch available data sources of a given type from alert-api.

        Raises:
            ValueError: If alert-api base URL is not configured.
            httpx.HTTPError: If the HTTP request fails.
        """
        base = self._get_alert_api_base()
        if not base:
            raise ValueError("Alert API base URL not configured")

        url = f"{base}/dataSource/list"
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(url, params={"type": ds_type})
            resp.raise_for_status()
            data = resp.json()

        return self._parse_source_list(data, ds_type)

    # ---------- Schema discovery ----------

    async def discover_databases(self, datasource_name: str, datasource_type: str) -> list[str]:
        """Discover database names in a data source (ClickHouse, MySQL, Hive, HBase).

        For HBase the term is ``namespace`` rather than ``database`` —
        the UI handles the wording, this layer keeps the same name to
        reuse the database/tables discovery flow.

        Raises:
            ValueError: If the type doesn't support database discovery.
            httpx.HTTPError: If the query fails.
        """
        stmt = DATABASE_DISCOVERY_SQL.get(datasource_type)
        if not stmt:
            raise ValueError(
                f"Database discovery not supported for type: {datasource_type}. "
                f"Supported: {list(DATABASE_DISCOVERY_SQL.keys())}"
            )

        # HBase: not a SQL dialect — alert exposes a JSON-envelope op
        # (``{"op":"list_namespaces"}``) returning single column
        # ``namespace``. See _discover_databases_hbase.
        if datasource_type == "hbase":
            return await self._discover_databases_hbase(datasource_name)

        raw = await self.execute_query(datasource_name, stmt)
        return self.extract_table_names(raw)

    async def discover_tables(
        self,
        datasource_name: str,
        datasource_type: str,
        database: str | None = None,
    ) -> list[str]:
        """Discover table names in a SQL-like data source.

        Args:
            database: Optional database name. When provided, uses
                ``SHOW TABLES FROM `database``` (ClickHouse/MySQL/Hive).

        Raises:
            ValueError: If the type doesn't support table discovery.
            httpx.HTTPError: If the query fails.
        """
        stmt = TABLE_DISCOVERY_SQL.get(datasource_type)
        if not stmt:
            raise ValueError(
                f"Table discovery not supported for type: {datasource_type}. "
                f"Supported: {list(TABLE_DISCOVERY_SQL.keys())}"
            )

        # MongoDB: not a SQL dialect; alert exposes a JSON-envelope op
        # (``{"op":"listCollections"}``) that returns a single column
        # ``collection``. See _discover_tables_mongodb for response
        # shape handling.
        if datasource_type == "mongodb":
            return await self._discover_tables_mongodb(datasource_name)

        # HBase: namespace-scoped via ``{"op":"list", "namespace":"<ns>"}``;
        # when no namespace is selected, alert falls back to the data
        # source's default namespace.
        if datasource_type == "hbase":
            return await self._discover_tables_hbase(datasource_name, database)

        if database and datasource_type in DATABASE_DISCOVERABLE_TYPES:
            stmt = f"SHOW TABLES FROM `{database}`"

        raw = await self.execute_query(datasource_name, stmt)
        return self.extract_table_names(raw)

    async def discover_columns(
        self,
        datasource_name: str,
        datasource_type: str,
        table_name: str,
        retention_policy: str | None = None,
    ) -> list[ColumnInfo]:
        """Discover columns in a table.

        Args:
            retention_policy: Required for InfluxDB. The retention policy name
                to use as prefix, e.g. "one_month".

        Raises:
            ValueError: If the type doesn't support column discovery,
                or if InfluxDB is missing the retention_policy param.
            httpx.HTTPError: If the query fails.
        """
        template = COLUMN_DISCOVERY_SQL.get(datasource_type)
        if not template:
            raise ValueError(
                f"Column discovery not supported for type: {datasource_type}. "
                f"Supported: {list(COLUMN_DISCOVERY_SQL.keys())}"
            )

        # InfluxDB: need retention policy prefix for SHOW FIELD KEYS / SHOW TAG KEYS
        if datasource_type == "influxdb":
            if not retention_policy:
                raise ValueError(
                    "retention_policy is required for InfluxDB column discovery. "
                    "Call /datasource/retention-policies first."
                )
            return await self._discover_columns_influxdb(
                datasource_name,
                table_name,
                retention_policy,
            )

        # Prometheus: execute metric name as PromQL, extract labels from columns
        if datasource_type == "prometheus":
            return await self._discover_columns_prometheus(datasource_name, table_name)

        # MongoDB: alert has no DESC equivalent; we $sample the
        # collection and infer column names from the flattened sample.
        if datasource_type == "mongodb":
            return await self._discover_columns_mongodb(datasource_name, table_name)

        stmt = template.format(table=table_name)
        raw = await self.execute_query(datasource_name, stmt)
        return self.extract_columns(raw)

    # ---------- InfluxDB-specific discovery ----------

    async def discover_retention_policies(
        self,
        datasource_name: str,
    ) -> list[RetentionPolicyInfo]:
        """Discover retention policies for an InfluxDB data source.

        Returns a list of RetentionPolicyInfo with name, duration, is_default.
        """
        raw = await self.execute_query(datasource_name, "SHOW RETENTION POLICIES")
        row_dicts = self._to_row_dicts(raw)

        results: list[RetentionPolicyInfo] = []
        for r in row_dicts:
            name = str(r.get("name") or "")
            if not name:
                continue
            results.append(
                RetentionPolicyInfo(
                    name=name,
                    duration=str(r.get("duration") or ""),
                    is_default=bool(r.get("default")),
                )
            )
        return results

    async def _discover_columns_influxdb(
        self,
        datasource_name: str,
        measurement: str,
        retention_policy: str,
    ) -> list[ColumnInfo]:
        """Discover fields + tags for an InfluxDB measurement under a specific RP.

        Queries:
            SHOW FIELD KEYS FROM "rp"."measurement"  → field columns
            SHOW TAG KEYS   FROM "rp"."measurement"  → tag columns (type="tag")
        """
        seen_names: set[str] = set()
        columns: list[ColumnInfo] = []

        # Field keys
        try:
            field_stmt = f'SHOW FIELD KEYS FROM "{retention_policy}"."{measurement}"'
            field_raw = await self.execute_query(datasource_name, field_stmt)
            for col in self.extract_columns(field_raw):
                if col.name not in seen_names:
                    seen_names.add(col.name)
                    columns.append(col)
        except Exception as e:
            logger.warning(
                "SHOW FIELD KEYS failed for %s rp=%s measurement=%s: %s",
                datasource_name,
                retention_policy,
                measurement,
                e,
            )

        # Tag keys
        try:
            tag_stmt = f'SHOW TAG KEYS FROM "{retention_policy}"."{measurement}"'
            tag_raw = await self.execute_query(datasource_name, tag_stmt)
            tag_dicts = self._to_row_dicts(tag_raw)
            for item in tag_dicts:
                tag_name = str(item.get("tagKey") or "")
                if tag_name and tag_name not in seen_names:
                    seen_names.add(tag_name)
                    columns.append(ColumnInfo(name=tag_name, type="tag"))
        except Exception as e:
            logger.warning(
                "SHOW TAG KEYS failed for %s rp=%s measurement=%s: %s",
                datasource_name,
                retention_policy,
                measurement,
                e,
            )

        return columns

    # ---------- Prometheus-specific discovery ----------

    async def _discover_columns_prometheus(
        self,
        datasource_name: str,
        metric_name: str,
    ) -> list[ColumnInfo]:
        """Discover labels for a Prometheus metric.

        Executes ``topk(1, metric_name)`` to fetch a single time series,
        then extracts label names from the response columns.
        The result may be incomplete (only labels present on that one series),
        but is very efficient.
        """
        stmt = f"topk(1, {metric_name})"
        raw = await self.execute_query(datasource_name, stmt)

        # Extract column names, filter out meta columns
        col_meta = raw.get("columns") if isinstance(raw, dict) else []
        if not isinstance(col_meta, list):
            return []

        labels: list[ColumnInfo] = []
        for c in col_meta:
            name = c.get("name") if isinstance(c, dict) else str(c)
            if name and name not in _PROMETHEUS_META_COLUMNS:
                labels.append(ColumnInfo(name=str(name), type="label"))
        return labels

    # ---------- MongoDB-specific discovery ----------

    # Sample size for $sample-based column inference. 50 matches alert's
    # ``MongoSchemaIntrospector.SAMPLE_SIZE`` so atticus and alert agree
    # on cost / coverage trade-off and produce comparable field lists.
    _MONGODB_SAMPLE_SIZE = 50

    async def _discover_tables_mongodb(self, datasource_name: str) -> list[str]:
        """Enumerate collections via alert's ``listCollections`` op.

        alert's ``MongoQueryExecutorV2.isListCollectionsOp`` accepts
        several spellings; we use the canonical ``{"op":"listCollections"}``
        and rely on alert returning a single-column RowSet whose column
        is named ``collection``. ``extract_table_names`` already grabs
        the first column value from each row, so it works as-is.
        """
        statement = '{"op":"listCollections"}'
        raw = await self.execute_query(datasource_name, statement)
        return self.extract_table_names(raw)

    async def _discover_columns_mongodb(
        self,
        datasource_name: str,
        collection: str,
    ) -> list[ColumnInfo]:
        """Infer field list by ``$sample``ing the collection.

        alert flattens documents into ``parent.child`` columns and
        normalizes BSON scalars (ObjectId → hex, Decimal128 → number,
        other ``org.bson.*`` → ``toString()``). The query response's
        ``columns`` block already carries the union of fields seen
        across the sample in first-appearance order — we just read it
        and skip the heuristic type inference (alert doesn't ship
        types in the columns metadata for the query channel; mongo's
        schemaless nature makes type inference noisy anyway).

        Returns:
            ColumnInfo entries with empty ``type`` — mongodb is schemaless,
            and any inferred type would be a sample-dependent guess that
            could mislead the agent into wrong query construction.
        """
        statement = (
            '{"collection":"'
            + collection.replace('"', '\\"')
            + '", "pipeline":[{"$sample":{"size":'
            + str(self._MONGODB_SAMPLE_SIZE)
            + "}}]}"
        )
        raw = await self.execute_query(datasource_name, statement)

        # Prefer the columns metadata block (alert always populates it
        # in first-appearance order). Fallback to scanning row dicts
        # when columns is missing/empty (e.g., empty collection).
        col_meta = raw.get("columns") if isinstance(raw, dict) else None
        names: list[str] = []
        seen: set[str] = set()
        if isinstance(col_meta, list):
            for c in col_meta:
                name = c.get("name") if isinstance(c, dict) else str(c)
                if name and name not in seen:
                    seen.add(name)
                    names.append(str(name))
        if not names:
            for r in self._to_row_dicts(raw):
                if not isinstance(r, dict):
                    continue
                for k in r.keys():
                    if k and k not in seen:
                        seen.add(k)
                        names.append(str(k))
        return [ColumnInfo(name=n) for n in names]

    # ---------- HBase-specific discovery ----------
    #
    # HBase has only namespace + table discovery here. Column-level
    # discovery is intentionally absent: rowKey is the only addressable
    # index, and ``cf:qualifier`` pairs are at best optional hints for
    # wide-row tables. Users add them manually as ``tables[].columns[]``
    # entries when useful (see frontend cf:qualifier (可选) cell).

    async def _discover_databases_hbase(self, datasource_name: str) -> list[str]:
        """Enumerate namespaces via alert's ``list_namespaces`` op.

        alert's ``HBaseQueryExecutorV2.listNamespaces`` returns a
        single-column RowSet whose column is named ``namespace``.
        ``extract_table_names`` reads the first column value of each
        row, so we reuse it.
        """
        statement = '{"op":"list_namespaces"}'
        raw = await self.execute_query(datasource_name, statement)
        return self.extract_table_names(raw)

    async def _discover_tables_hbase(
        self,
        datasource_name: str,
        namespace: str | None = None,
    ) -> list[str]:
        """Enumerate tables in a namespace via alert's ``list`` op.

        alert returns rows with a single column named ``table`` whose
        values are fully-qualified ``ns:table`` (or just ``table`` for
        the default namespace). We strip the ``namespace:`` prefix so
        the UI shows short names — namespace is already known from
        the picker step. When ``namespace`` is None alert lists every
        namespace's tables.
        """
        if namespace and namespace.strip():
            ns = namespace.strip().replace('"', '\\"')
            statement = '{"op":"list", "namespace":"' + ns + '"}'
        else:
            statement = '{"op":"list"}'

        raw = await self.execute_query(datasource_name, statement)
        names = self.extract_table_names(raw)
        if namespace and namespace.strip():
            prefix = f"{namespace.strip()}:"
            names = [n[len(prefix) :] if n.startswith(prefix) else n for n in names]
        return names

    # ---------- Response parsers ----------

    @staticmethod
    def _parse_source_list(data: Any, ds_type: str) -> list[DataSourceInfo]:
        """Parse alert-api /dataSource/list response into DataSourceInfo list."""
        raw_list = (
            data
            if isinstance(data, list)
            else (data.get("body") or data.get("data") or data.get("result") or [])
        )
        if isinstance(raw_list, dict):
            raw_list = raw_list.get("data") or raw_list.get("list") or raw_list.get("results") or []

        sources: list[DataSourceInfo] = []
        if isinstance(raw_list, list):
            for item in raw_list:
                if isinstance(item, str):
                    sources.append(DataSourceInfo(name=item, type=ds_type))
                elif isinstance(item, dict):
                    name = (
                        item.get("dataSourceName")
                        or item.get("name")
                        or item.get("datasourceName")
                        or ""
                    )
                    if name:
                        sources.append(DataSourceInfo(name=str(name), type=ds_type))
        return sources

    @staticmethod
    def _to_row_dicts(raw: Any) -> list[dict]:
        """Convert query response into a list of row dicts.

        The primary format from executeDatasourceQuery is:
            {columns: [{name: "Field", ...}, ...], rows: [["id", "bigint", ...], ...]}

        Also handles legacy/alternative formats:
            - [{"Field": "id", "Type": "bigint"}, ...]              (list of dicts)
            - {"results": [{"columns": [...], "values": [...]}]}     (Grafana-style)
            - {"body": ...} / {"data": ...} wrapping
        """
        if isinstance(raw, list):
            # Already a list of dicts
            if raw and isinstance(raw[0], dict):
                return raw
            return []

        if not isinstance(raw, dict):
            return []

        # Primary format: top-level {columns, rows}
        col_meta = raw.get("columns")
        rows = raw.get("rows")
        if isinstance(col_meta, list) and isinstance(rows, list) and col_meta:
            col_names = [c["name"] if isinstance(c, dict) else str(c) for c in col_meta]
            return [dict(zip(col_names, row)) for row in rows if isinstance(row, (list, tuple))]

        # Fallback: unwrap body / data / results
        inner = raw.get("body") or raw.get("data") or raw
        if isinstance(inner, dict):
            inner = inner.get("results") or inner.get("data") or inner.get("rows") or inner

        if isinstance(inner, list) and inner and isinstance(inner[0], dict):
            first = inner[0]
            cols = first.get("columns") or first.get("fields") or []
            values = first.get("values") or first.get("rows") or first.get("data") or []
            if cols and values:
                col_names = [c["name"] if isinstance(c, dict) else str(c) for c in cols]
                return [
                    dict(zip(col_names, row)) for row in values if isinstance(row, (list, tuple))
                ]
            return inner

        return []

    @staticmethod
    def extract_table_names(raw: Any) -> list[str]:
        """Extract table / measurement names from query result.

        Grabs the first column value from each row.
        """
        row_dicts = DataSourceService._to_row_dicts(raw)
        if row_dicts:
            return [str(list(r.values())[0]) for r in row_dicts if r and list(r.values())[0]]

        # Fallback: plain list of strings
        if isinstance(raw, list):
            return [str(v) for v in raw if v and not isinstance(v, dict)]

        return []

    @staticmethod
    def extract_columns(raw: Any) -> list[ColumnInfo]:
        """Extract column info (name + type) from DESC / SHOW COLUMNS result."""
        row_dicts = DataSourceService._to_row_dicts(raw)

        result: list[ColumnInfo] = []
        for item in row_dicts:
            if not isinstance(item, dict):
                continue
            name = (
                item.get("Field")
                or item.get("field")
                or item.get("name")
                or item.get("column_name")
                or item.get("col_name")  # Hive
                or item.get("columnName")  # Lindorm
                or item.get("fieldKey")
                or item.get("tagKey")  # InfluxDB
                or ""
            )
            col_type = (
                item.get("Type")
                or item.get("type")
                or item.get("data_type")
                or item.get("column_type")
                or item.get("typeName")  # Lindorm
                or item.get("fieldType")  # InfluxDB
                or ""
            )
            if name:
                result.append(ColumnInfo(name=str(name), type=str(col_type)))

        return result
