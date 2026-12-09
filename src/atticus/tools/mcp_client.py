"""MCP client helpers using LangChain MCP adapters."""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from typing import Any

from langchain_core.tools import StructuredTool
from langchain_mcp_adapters.client import MultiServerMCPClient

logger = logging.getLogger(__name__)

_MCP_PREFIX_SEPARATOR = "## Original Response\n"


def _prettify_mcp_result(result: Any) -> Any:
    """Strip MCP explanatory prefix and pretty-print JSON in tool results."""
    # Handle LangChain content blocks: [{"type": "text", "text": "..."}]
    if isinstance(result, list) and result and isinstance(result[0], dict):
        if result[0].get("type") == "text" and "text" in result[0]:
            result = result[0]["text"]

    if not isinstance(result, str):
        return result

    # Handle stringified content blocks
    if result.startswith("[{"):
        try:
            blocks = json.loads(result)
            if isinstance(blocks, list) and blocks and blocks[0].get("type") == "text":
                result = blocks[0]["text"]
        except (json.JSONDecodeError, KeyError, IndexError):
            pass

    # Strip the prefix MCP servers prepend for "human-readable" context
    idx = result.find(_MCP_PREFIX_SEPARATOR)
    if idx != -1:
        result = result[idx + len(_MCP_PREFIX_SEPARATOR) :]
    # Pretty-print if valid JSON
    try:
        parsed = json.loads(result)
        return json.dumps(parsed, indent=2, ensure_ascii=False)
    except (json.JSONDecodeError, ValueError, TypeError):
        return result


def _fix_array_schema(schema: object) -> object:
    """Recursively fix array schemas that are missing 'items' field.

    OpenAI API requires array types to have an 'items' field defining
    the element type. This adds a default items: {type: string} when missing.
    """

    if isinstance(schema, dict):
        result = {}
        for key, value in schema.items():
            if key == "type" and value == "array" and "items" not in schema:
                # This is an array without items - fix it
                result[key] = value
                result["items"] = {"type": "string"}  # Default to string array
            else:
                result[key] = _fix_array_schema(value)
        return result
    if isinstance(schema, list):
        return [_fix_array_schema(item) for item in schema]
    return schema


def _wrap_tool_with_error_handling(tool: StructuredTool) -> StructuredTool:
    """Wrap a tool to catch exceptions and return error messages.




    Preserves the original schema so LLM can see the full parameter structure.
    Catches exceptions and returns user-friendly error messages instead of crashing.
    """

    def _format_error(e: Exception, payload: dict) -> str:
        """Format an exception as a user-friendly error message for the LLM."""
        error_msg = str(e)
        # Extract the most useful part of the error message
        if "response:" in error_msg:
            # Extract JSON response part for MCP errors
            try:
                import json

                response_start = error_msg.find("response:") + len("response:")
                response_json = error_msg[response_start:].strip()
                parsed = json.loads(response_json)
                message = parsed.get("message", error_msg)
                path = parsed.get("path", "")
                return f"❌ MCP tool error at {path}: {message}\nPayload: {payload}{hint}"
            except Exception:
                pass
        return f"❌ Tool execution error: {error_msg}\nPayload: {payload}"

    async def _execute(**kwargs):
        try:
            if hasattr(tool, "ainvoke"):
                result = await tool.ainvoke(kwargs)
            else:
                result = tool.invoke(kwargs)
            return _prettify_mcp_result(result)
        except Exception as e:
            error_msg = _format_error(e, kwargs)
            logger.warning(f"MCP tool '{tool.name}' failed: {e}")
            return error_msg

    def _execute_sync(**kwargs):
        try:
            if hasattr(tool, "invoke"):
                result = tool.invoke(kwargs)
            else:
                result = _run_async(tool.ainvoke(kwargs))
            return _prettify_mcp_result(result)
        except Exception as e:
            error_msg = _format_error(e, kwargs)
            logger.warning(f"MCP tool '{tool.name}' failed: {e}")
            return error_msg

    # Preserve original schema - this is critical for LLM to understand parameters
    # Fix any array fields missing 'items' (required by OpenAI API)
    original_schema = tool.args_schema
    if isinstance(original_schema, dict):
        fixed_schema = _fix_array_schema(original_schema)
    else:
        fixed_schema = original_schema

    return StructuredTool.from_function(
        name=tool.name,
        description=tool.description or "",
        func=_execute_sync,
        coroutine=_execute,
        args_schema=fixed_schema,
    )


def _sanitize_tools(tools: list[StructuredTool]) -> list[StructuredTool]:
    """Wrap tools with error handling while preserving original schema."""
    sanitized: list[StructuredTool] = []
    for tool in tools:
        wrapped = _wrap_tool_with_error_handling(tool)

        sanitized.append(wrapped)
    return sanitized


def _normalize_transport(server_type: str | None) -> str | None:
    if not server_type:
        return None
    mapping = {
        "sse": "http",
        "http": "http",
        "streamablehttp": "streamable-http",
        "streamableHttp": "streamable-http",
        "streamable-http": "streamable-http",
        "stdio": "stdio",
    }
    return mapping.get(server_type, None)


def _build_mcp_client_config(mcp_servers: list[Any]) -> dict[str, dict]:
    configs: dict[str, dict] = {}
    for server in mcp_servers:
        transport = _normalize_transport(getattr(server, "type", None))
        name = getattr(server, "name", "")
        if not name or not transport:
            logger.warning("Skipping MCP server with missing name or transport.")
            continue

        # 异步去重校验：仅当明确被判为重复才跳过；pending/verifying/verify_failed/正常 一律加载
        status = getattr(server, "verification_status", None)
        if status == "disabled_by_dedup":
            reason = getattr(server, "disabled_reason", None) or ""
            logger.info(
                "Skip MCP '%s' (disabled_by_dedup): %s",
                name,
                reason,
            )
            continue

        if transport in ("http", "streamable-http"):
            url = getattr(server, "url", None)
            if not url:
                logger.warning(f"Skipping MCP server '{name}' without url.")
                continue
            cfg: dict[str, Any] = {"transport": transport, "url": url}
            headers = getattr(server, "headers", None)
            if headers:
                cfg["headers"] = headers
            configs[name] = cfg
        elif transport == "stdio":
            command = getattr(server, "command", None)
            if not command:
                logger.warning(f"Skipping MCP server '{name}' without command.")
                continue
            configs[name] = {
                "transport": "stdio",
                "command": command,
                "args": getattr(server, "args", []) or [],
                "env": getattr(server, "env", {}) or {},
            }
    return configs


def _run_async(coro):
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)

    result: dict[str, Any] = {}
    exc: list[BaseException] = []

    def runner():
        try:
            result["value"] = asyncio.run(coro)
        except BaseException as e:  # noqa: BLE001 - pass through original error
            exc.append(e)

    thread = threading.Thread(target=runner, daemon=True)
    thread.start()
    thread.join()
    if exc:
        raise exc[0]
    return result.get("value")


async def _load_one_server(client: MultiServerMCPClient, name: str) -> list[StructuredTool]:
    """加载单个 MCP server 的工具；失败只记 warning 并返回空列表，不影响其他 server。"""
    try:
        tools = list(await client.get_tools(server_name=name))
        logger.info("Loaded %d tool(s) from MCP server '%s'.", len(tools), name)
        return tools
    except Exception as e:  # noqa: BLE001 - 单个 server 故障不应连累整批
        logger.warning("Skipping MCP server '%s': failed to load tools: %s", name, e)
        return []


async def _load_tools_async(configs: dict[str, dict]) -> list[StructuredTool]:
    client = MultiServerMCPClient(configs)
    try:
        # 逐 server 隔离加载：单个 server 握手/鉴权失败仅跳过该 server（异常由
        # _load_one_server 内部兜住），其余可用的 MCP 工具照常返回，避免一个坏
        # MCP 导致整批 MCP 全失效。
        results = await asyncio.gather(*(_load_one_server(client, name) for name in configs))
        tools = [tool for server_tools in results for tool in server_tools]
        return _sanitize_tools(tools)
    finally:
        close = getattr(client, "aclose", None)
        if callable(close):
            await close()


def load_tools_from_mcp_servers(mcp_servers: list[Any]) -> list[StructuredTool]:
    """Load LangChain tools from MCP servers using official adapter."""
    configs = _build_mcp_client_config(mcp_servers)
    if not configs:
        return []
    tools = _run_async(_load_tools_async(configs)) or []
    logger.info(f"Loaded {len(tools)} MCP tool(s) from {len(configs)} server(s).")
    return list(tools)


async def close_all_mcp_sessions() -> None:
    """Compatibility hook; clients are closed per call."""
    return None
