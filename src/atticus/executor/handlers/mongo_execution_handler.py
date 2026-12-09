import logging
from datetime import datetime
from typing import Any

from atticus.executor.event_loop import run_on_main_loop
from atticus.infra.database import get_mongo_client, reset_thread_mongo

logger = logging.getLogger(__name__)

MONGO_EXECUTION_JOB_CLASS_NAME = "com.atticus.mongo.MongoExecutionJob"

_ALLOWED_OPERATIONS = frozenset(
    {
        "insert_one",
        "insert_many",
        "update_one",
        "update_many",
        "delete_one",
        "delete_many",
    }
)


def register(executor) -> None:
    from yjob_executor import JobContext

    @executor.handler(MONGO_EXECUTION_JOB_CLASS_NAME)
    def handle_mongo_execution(ctx: JobContext) -> None:
        params = ctx.get_params(dict)
        if not isinstance(params, dict):
            logger.warning("mongo_execution: invalid params type: %s", type(params))
            return

        collection_name = params.get("collection")
        operation = params.get("operation")
        if not collection_name or not operation:
            logger.warning(
                "mongo_execution: missing required fields (collection=%r, operation=%r)",
                collection_name,
                operation,
            )
            return

        if operation not in _ALLOWED_OPERATIONS:
            logger.warning("mongo_execution: unsupported operation: %s", operation)
            return

        logger.info(
            "mongo_execution: starting operation=%s, collection=%s, yjob_task_id=%s",
            operation,
            collection_name,
            getattr(ctx, "task_id", None),
        )
        reset_thread_mongo()
        result = run_on_main_loop(_execute_mongo(params))
        logger.info(
            "mongo_execution: completed operation=%s, collection=%s, result_summary=%s",
            operation,
            collection_name,
            _summarize_result(result),
        )


def _convert_date_values(obj: Any) -> Any:
    """Recursively convert ``{"$date": "..."}`` dicts to Python datetime.

    MongoDB Extended JSON uses ``{"$date": "<ISO-8601>"}`` to represent
    dates, but pymongo does not parse this automatically — it only
    understands native Python ``datetime`` objects.  This helper walks
    the params tree and converts any such dict in-place so that the
    document stored in MongoDB contains proper ISODate values.
    """
    if isinstance(obj, dict):
        if len(obj) == 1 and "$date" in obj:
            raw = obj["$date"]
            if isinstance(raw, str):
                s = raw.replace("Z", "+00:00")
                try:
                    return datetime.fromisoformat(s)
                except ValueError:
                    return obj
            return obj
        return {k: _convert_date_values(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_convert_date_values(item) for item in obj]
    return obj


async def _execute_mongo(params: dict) -> dict[str, Any]:
    database_name = params.get("database")
    collection_name = params["collection"]
    operation = params["operation"]

    client = get_mongo_client()
    if client is None:
        return {"ok": False, "error": "MongoDB client not available"}

    from atticus.infra.config import dynamic_settings

    db_name = database_name or dynamic_settings.mongodb_database
    db = client[db_name]
    col = db[collection_name]

    try:
        if operation == "insert_one":
            result = await _do_insert_one(col, params)
        elif operation == "insert_many":
            result = await _do_insert_many(col, params)
        elif operation == "update_one":
            result = await _do_update(col, params, many=False)
        elif operation == "update_many":
            result = await _do_update(col, params, many=True)
        elif operation == "delete_one":
            result = await _do_delete(col, params, many=False)
        elif operation == "delete_many":
            result = await _do_delete(col, params, many=True)
        else:
            result = {"ok": False, "error": f"unsupported operation: {operation}"}
        return result
    except Exception as e:
        logger.exception("mongo_execution: operation failed, operation=%s", operation)
        return {"ok": False, "error": str(e)}
    finally:
        callback_url = params.get("callbackUrl")
        if callback_url:
            await _send_callback(callback_url, params, locals().get("result", {}))


async def _do_insert_one(col, params: dict) -> dict[str, Any]:
    document = params.get("document")
    if not document or not isinstance(document, dict):
        return {"ok": False, "error": "missing or invalid 'document' field"}
    document = _convert_date_values(document)
    result = await col.insert_one(document)
    return {"ok": True, "inserted_id": str(result.inserted_id)}


async def _do_insert_many(col, params: dict) -> dict[str, Any]:
    documents = params.get("documents")
    if not documents or not isinstance(documents, list):
        return {"ok": False, "error": "missing or invalid 'documents' field"}
    documents = _convert_date_values(documents)
    result = await col.insert_many(documents)
    return {"ok": True, "inserted_ids": [str(oid) for oid in result.inserted_ids]}


async def _do_update(col, params: dict, *, many: bool) -> dict[str, Any]:
    filt = params.get("filter") or {}
    update = params.get("update")
    if not update or not isinstance(update, dict):
        return {"ok": False, "error": "missing or invalid 'update' field"}
    filt = _convert_date_values(filt)
    update = _convert_date_values(update)
    if many:
        result = await col.update_many(filt, update)
    else:
        result = await col.update_one(filt, update)
    return {
        "ok": True,
        "matched_count": result.matched_count,
        "modified_count": result.modified_count,
        "upserted_id": str(result.upserted_id) if result.upserted_id else None,
    }


async def _do_delete(col, params: dict, *, many: bool) -> dict[str, Any]:
    filt = params.get("filter") or {}
    if many:
        result = await col.delete_many(filt)
    else:
        result = await col.delete_one(filt)
    return {"ok": True, "deleted_count": result.deleted_count}


def _summarize_result(result: dict) -> str:
    if not result:
        return "empty"
    ok = result.get("ok", False)
    parts = [f"ok={ok}"]
    for key in ("matched_count", "modified_count", "deleted_count", "inserted_id"):
        if key in result:
            parts.append(f"{key}={result[key]}")
    return ", ".join(parts)


async def _send_callback(url: str, params: dict, result: dict) -> None:
    """执行完成后向 callbackUrl 发送结果（best-effort）。"""
    try:
        import httpx

        payload = {
            "operation": params.get("operation"),
            "collection": params.get("collection"),
            "result": result,
        }
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.post(url, json=payload)
            logger.info("mongo_execution: callback sent to %s, status=%s", url, resp.status_code)
    except Exception as e:
        logger.warning("mongo_execution: callback failed, url=%s, error=%s", url, e)
