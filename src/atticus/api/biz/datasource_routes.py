"""API routes for data source discovery (list / tables / columns)."""

import logging

import httpx
from fastapi import APIRouter, HTTPException, Query

from atticus.business.datasource_service import (
    SUPPORTED_TYPES,
    DataSourceService,
)
from atticus.models.common_schemas import BizCode, StatusInfo
from atticus.models.response_schemas import (
    ColumnItem,
    DatabaseItem,
    DataSourceItem,
    DiscoverColumnsRequest,
    DiscoverDatabasesRequest,
    DiscoverTablesRequest,
    ListColumnsBody,
    ListColumnsResponse,
    ListDatabasesBody,
    ListDatabasesResponse,
    ListRetentionPoliciesBody,
    ListRetentionPoliciesRequest,
    ListRetentionPoliciesResponse,
    ListSourcesBody,
    ListSourcesResponse,
    ListTablesBody,
    ListTablesResponse,
    ListTypesBody,
    ListTypesResponse,
    RetentionPolicyItem,
    TableItem,
    ValidateQueryBody,
    ValidateQueryRequest,
    ValidateQueryResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/atticus/biz/datasource", tags=["datasource"])

_service = DataSourceService()


# ---------- Endpoints ----------


@router.get("/types", response_model=ListTypesResponse)
async def list_datasource_types() -> ListTypesResponse:
    """Return the fixed list of supported data source types."""
    return ListTypesResponse(body=ListTypesBody(types=SUPPORTED_TYPES))


@router.get("/available", response_model=ListSourcesResponse)
async def list_available_datasources(
    type: str = Query(..., description="Data source type to filter by"),
) -> ListSourcesResponse:
    """List available data sources from alert-api, filtered by type."""
    if type not in SUPPORTED_TYPES:
        return ListSourcesResponse(
            status=StatusInfo.error(f"Unsupported data source type: {type}"),
        )

    try:
        sources = await _service.list_available(type)
    except ValueError as e:
        return ListSourcesResponse(status=StatusInfo.error(str(e)))
    except httpx.HTTPError as e:
        logger.error(f"Failed to fetch data sources from alert-api: {e}")
        return ListSourcesResponse(status=StatusInfo.error(f"Failed to fetch data sources: {e}"))

    return ListSourcesResponse(
        body=ListSourcesBody(
            sources=[DataSourceItem(name=s.name, type=s.type) for s in sources],
        ),
    )


@router.post("/databases", response_model=ListDatabasesResponse)
async def discover_databases(req: DiscoverDatabasesRequest) -> ListDatabasesResponse:
    """Discover databases in a data source (ClickHouse, MySQL, Hive)."""
    try:
        names = await _service.discover_databases(req.datasource_name, req.datasource_type)
    except ValueError as e:
        return ListDatabasesResponse(status=StatusInfo.error(str(e)))
    except httpx.HTTPError as e:
        logger.error(f"Database discovery failed for {req.datasource_name}: {e}")
        return ListDatabasesResponse(status=StatusInfo.error(f"Query failed: {e}"))

    return ListDatabasesResponse(
        body=ListDatabasesBody(databases=[DatabaseItem(name=n) for n in names]),
    )


@router.post("/tables", response_model=ListTablesResponse)
async def discover_tables(req: DiscoverTablesRequest) -> ListTablesResponse:
    """Discover tables / measurements in a data source."""
    try:
        names = await _service.discover_tables(
            req.datasource_name,
            req.datasource_type,
            database=req.database,
        )
    except ValueError as e:
        return ListTablesResponse(status=StatusInfo.error(str(e)))
    except httpx.HTTPError as e:
        logger.error(f"Table discovery failed for {req.datasource_name}: {e}")
        return ListTablesResponse(status=StatusInfo.error(f"Query failed: {e}"))

    return ListTablesResponse(
        body=ListTablesBody(tables=[TableItem(name=n) for n in names]),
    )


@router.post("/columns", response_model=ListColumnsResponse)
async def discover_columns(req: DiscoverColumnsRequest) -> ListColumnsResponse:
    """Discover columns in a table."""
    try:
        columns = await _service.discover_columns(
            req.datasource_name,
            req.datasource_type,
            req.table_name,
            retention_policy=req.retention_policy,
        )
    except ValueError as e:
        return ListColumnsResponse(status=StatusInfo.error(str(e)))
    except httpx.HTTPError as e:
        logger.error(f"Column discovery failed for {req.datasource_name}.{req.table_name}: {e}")
        return ListColumnsResponse(status=StatusInfo.error(f"Query failed: {e}"))

    return ListColumnsResponse(
        body=ListColumnsBody(
            columns=[ColumnItem(name=c.name, type=c.type) for c in columns],
        ),
    )


@router.post("/retention-policies", response_model=ListRetentionPoliciesResponse)
async def discover_retention_policies(
    req: ListRetentionPoliciesRequest,
) -> ListRetentionPoliciesResponse:
    """Discover InfluxDB retention policies for a data source."""
    try:
        rps = await _service.discover_retention_policies(req.datasource_name)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except httpx.HTTPError as e:
        logger.error(f"RP discovery failed for {req.datasource_name}: {e}")
        raise HTTPException(status_code=502, detail=f"Query failed: {e}")

    return ListRetentionPoliciesResponse(
        body=ListRetentionPoliciesBody(
            retention_policies=[
                RetentionPolicyItem(
                    name=rp.name,
                    duration=rp.duration,
                    is_default=rp.is_default,
                )
                for rp in rps
            ],
        ),
    )


@router.post("/validate-query", response_model=ValidateQueryResponse)
async def validate_datasource_query(req: ValidateQueryRequest) -> ValidateQueryResponse:
    """静态校验数据源查询（SOP 自检用）：安全/结构层，传 datasource_name 时含远程 EXPLAIN。

    只校验不执行、不返回数据，无副作用。SOP 里的查询语句常是"想当然"写的，
    此接口在试跑前挡掉语法错误、写操作、表/字段不存在（EXPLAIN 层）等问题。
    """
    from atticus.tools.custom_metrics.query_validator import validate_query

    stmt = (req.query or "").strip()
    if not stmt:
        return ValidateQueryResponse(
            status=StatusInfo.error("query is required", BizCode.PARAM_ERROR),
        )
    try:
        result = await validate_query(
            req.db_type, stmt, datasource_name=(req.datasource_name or None)
        )
    except Exception as e:  # noqa: BLE001
        logger.error("validate_query failed: %s", e, exc_info=True)
        return ValidateQueryResponse(status=StatusInfo.error(f"校验失败: {e}", BizCode.INTERNAL_ERROR))

    return ValidateQueryResponse(
        status=StatusInfo.success(),
        body=ValidateQueryBody(
            valid=bool(result.valid),
            layer=(result.layer or "none") if not result.valid else "none",
            errors=list(result.errors or []),
        ),
    )
