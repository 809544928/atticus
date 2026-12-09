"""LangChain tools exposed to the Agent Harness assistant.

These tools let the harness LLM probe the platform in real time while
talking to the user, so it can produce an AGENT_PATCH that references
**real** datasources / tables / columns / MCPs / models — never made up.

Scope:
- Read-only, fast, no side effects.
- Each tool returns a string (JSON-serialized list/dict) so it renders
  cleanly in the chat UI.
- Failures are surfaced as ``status: error`` instead of raising, so the
  LLM can recover gracefully (and we don't break the conversation).
"""

from __future__ import annotations

import json
import logging
from typing import Any, Optional

from pydantic import BaseModel, Field

from atticus.tools.adapters.langchain import to_langchain_list
from atticus.tools.base import ToolDef

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _ok(payload: Any) -> str:
    return json.dumps({"status": "ok", "data": payload}, ensure_ascii=False)


def _err(message: str, *, code: str = "error") -> str:
    return json.dumps({"status": "error", "code": code, "message": message}, ensure_ascii=False)


# ---------------------------------------------------------------------------
# 1) list_available_datasources
# ---------------------------------------------------------------------------


class ListAvailableDatasourcesInput(BaseModel):
    """List datasources available on the platform, optionally filtered by type."""

    type: Optional[str] = Field(
        None,
        description=(
            "Filter by datasource type. One of: mysql, postgresql, prometheus, influxdb, "
            "clickhouse, mongodb, lindorm, hive, redis, hbase. Omit to enumerate all supported types."
        ),
    )


async def _list_available_datasources(type: Optional[str] = None) -> str:
    from atticus.business.datasource_service import SUPPORTED_TYPES, DataSourceService

    service = DataSourceService()
    types_to_query: list[str] = (
        [type] if type and type in SUPPORTED_TYPES else list(SUPPORTED_TYPES)
    )
    if type and type not in SUPPORTED_TYPES:
        return _err(
            f"unsupported datasource type: {type!r}. Supported: {SUPPORTED_TYPES}",
            code="unsupported_type",
        )

    out: list[dict[str, str]] = []
    for t in types_to_query:
        try:
            sources = await service.list_available(t)
        except Exception as e:  # pragma: no cover - upstream may flap
            logger.warning("list_available_datasources(%s) failed: %s", t, e)
            continue
        for s in sources or []:
            out.append({"name": s.name, "type": s.type})
    return _ok({"items": out, "queried_types": types_to_query})


# ---------------------------------------------------------------------------
# 2) discover_datasource_tables
# ---------------------------------------------------------------------------


class DiscoverDatasourceTablesInput(BaseModel):
    """Discover tables / measurements in a real datasource."""

    datasource_name: str = Field(
        ..., description="Datasource name as returned by list_available_datasources."
    )
    datasource_type: str = Field(
        ...,
        description="Datasource type: mysql / clickhouse / influxdb / hive / lindorm / prometheus.",
    )


async def _discover_datasource_tables(datasource_name: str, datasource_type: str) -> str:
    from atticus.business.datasource_service import DataSourceService

    if not datasource_name or not datasource_type:
        return _err("datasource_name and datasource_type are required", code="invalid_args")
    service = DataSourceService()
    try:
        tables = await service.discover_tables(datasource_name, datasource_type)
    except Exception as e:
        logger.warning(
            "discover_datasource_tables(%s, %s) failed: %s", datasource_name, datasource_type, e
        )
        return _err(str(e), code="discover_failed")
    return _ok({"datasource_name": datasource_name, "tables": tables})


# ---------------------------------------------------------------------------
# 3) discover_table_columns
# ---------------------------------------------------------------------------


class DiscoverTableColumnsInput(BaseModel):
    """Discover columns / fields in a specific table."""

    datasource_name: str = Field(..., description="Datasource name.")
    datasource_type: str = Field(..., description="Datasource type.")
    table_name: str = Field(..., description="Table or measurement name.")
    retention_policy: Optional[str] = Field(
        None,
        description="InfluxDB only: retention policy name; omit for non-InfluxDB sources.",
    )


async def _discover_table_columns(
    datasource_name: str,
    datasource_type: str,
    table_name: str,
    retention_policy: Optional[str] = None,
) -> str:
    from atticus.business.datasource_service import DataSourceService

    if not (datasource_name and datasource_type and table_name):
        return _err(
            "datasource_name / datasource_type / table_name are all required",
            code="invalid_args",
        )
    service = DataSourceService()
    try:
        columns = await service.discover_columns(
            datasource_name,
            datasource_type,
            table_name,
            retention_policy=retention_policy,
        )
    except Exception as e:
        logger.warning(
            "discover_table_columns(%s, %s, %s) failed: %s",
            datasource_name,
            datasource_type,
            table_name,
            e,
        )
        return _err(str(e), code="discover_failed")
    return _ok(
        {
            "datasource_name": datasource_name,
            "table_name": table_name,
            "columns": [{"name": c.name, "type": c.type} for c in columns],
        }
    )


# ---------------------------------------------------------------------------
# 4) list_available_mcps
# ---------------------------------------------------------------------------


class ListAvailableMCPsInput(BaseModel):
    """List built-in MCP servers exposed by the platform."""

    pass


async def _list_available_mcps() -> str:
    from atticus.infra.builtin_mcp import BUILTIN_MCP_REGISTRY, is_builtin_mcp_available

    items: list[dict[str, Any]] = []
    for defn in BUILTIN_MCP_REGISTRY:
        items.append(
            {
                "name": defn.name,
                "description": defn.description,
                "url_base_path": defn.url_base_path,
                "enabled": is_builtin_mcp_available(defn),
                "kind": "builtin",
                "auto_enabled": True,
                "do_not_add_to_mcp_servers": True,
            }
        )
    note = (
        '重要：标记 `kind: "builtin"` 的 MCP 已经被平台自动注入，agent 一启动就能用，'
        "**绝不要**把它们写到 agent 配置的 `mcp_servers` 字段里——写了会被运行期 filter 静默移除，"
        "白白污染配置。`mcp_servers` 字段只用于配置「用户授权的远端 MCP（如 ai-hub 上注册的）」，"
        "这类 MCP 这里不可枚举；如果用户主动提到一个具体远端 MCP，再询问其 name 与 url，让用户在表单中确认。"
    )
    return _ok({"items": items, "note": note})


# ---------------------------------------------------------------------------
# 5) list_authorized_remote_mcps
# ---------------------------------------------------------------------------


class ListAuthorizedRemoteMCPsInput(BaseModel):
    """List the current user's authorized remote MCPs (from ai-hub)."""

    pass


def _ai_hub_item_conflicts_builtin(item: dict, builtin_bases: set[str]) -> bool:
    """判断一条 ai-hub MCP 是否与平台内置 MCP 重复（按 url host+path 匹配）。

    ai-hub 把多个 server config 编码在 ``authInfo.serverConfig`` 字符串字段里（一段
    JSON，形如 ``{"mcpServers": {<name>: {url, ...}}}``，兼容 snake_case
    ``mcp_servers``）。这里只负责 ai-hub 特有的解码；解出来后委托给
    :func:`atticus.infra.builtin_mcp._item_conflicts_with_builtin` 做实际匹配，
    跟保存期路由（``check_builtin_mcp_conflict``）走同一份规则。
    """
    if not builtin_bases:
        return False
    auth = item.get("authInfo")
    if not isinstance(auth, dict):
        return False
    raw_cfg = auth.get("serverConfig")
    if not isinstance(raw_cfg, str) or not raw_cfg.strip():
        return False
    try:
        parsed = json.loads(raw_cfg)
    except (json.JSONDecodeError, ValueError):
        return False
    if not isinstance(parsed, dict):
        return False
    mcp_servers = parsed.get("mcpServers")
    if not isinstance(mcp_servers, dict):
        mcp_servers = parsed.get("mcp_servers")
    if not isinstance(mcp_servers, dict):
        return False

    from atticus.infra.builtin_mcp import _item_conflicts_with_builtin

    return _item_conflicts_with_builtin({"mcpServers": mcp_servers}, builtin_bases)


async def _list_authorized_remote_mcps() -> str:
    """读取当前会话用户在 ai-hub 上已授权（APPROVED）的远端 MCP 列表。

    用于 harness 在引导用户配置 `mcp_servers` 时，**先**告诉用户"你手上已有这些
    MCP"，再基于上下文（description / analysis_guidelines / domain_knowledge）挑选
    最契合的几个推荐给用户。

    依赖：chat send 路由把 cookie 透传到 request_context.context["upstream_cookie"]。

    去重两层防护：
    1. **URL 精确去重**（防御性零成本）：复用 :mod:`atticus.infra.builtin_mcp` 的注册表，
       url host+path 命中内置 MCP 的远端项直接剔除——这种已注册的内置 MCP（如 component-service），
       即便用户在 ai-hub 上也申请过，配进 mcp_servers 也会被运行期静默 filter。
    2. **能力级判重提示**（核心）：把 :data:`atticus.infra.builtin_capability.BUILTIN_CAPABILITIES`
       清单（key / display_name / description）一并下发给 LLM，**由 LLM 在挑选推荐时主动判断**：
       任意候选 MCP 的能力若与清单中某条内置能力实质重合（这是平台 MCP 去重校验同源的判定方式），
       就**不要推荐**——平台保存后会再用同一份清单跑一遍 LLM 判定并禁用它们，提前推荐没意义。
    """
    from atticus.api.biz.mcp_proxy_routes import fetch_authorized_ai_hub_mcps
    from atticus.infra.builtin_capability import BUILTIN_CAPABILITIES
    from atticus.infra.builtin_mcp import get_builtin_mcp_url_bases
    from atticus.infra.request_context import get_request_context

    ctx = get_request_context()
    cookie = ""
    if ctx and isinstance(ctx.context, dict):
        cookie = str(ctx.context.get("upstream_cookie") or "").strip()
    if not cookie:
        return _err(
            "无法获取当前用户身份（cookie 不可达），请提示用户：可以直接告诉你 MCP 名称 + URL，"
            "你按用户描述填写。",
            code="no_cookie",
        )

    items = await fetch_authorized_ai_hub_mcps(cookie)
    builtin_bases = get_builtin_mcp_url_bases()

    out: list[dict[str, Any]] = []
    filtered_due_to_builtin: list[str] = []
    for x in items:
        info = x.get("serverInfo") if isinstance(x.get("serverInfo"), dict) else {}
        if not info:
            continue
        if _ai_hub_item_conflicts_builtin(x, builtin_bases):
            label = info.get("title") or info.get("name") or ""
            if label:
                filtered_due_to_builtin.append(label)
            continue
        out.append(
            {
                "name": info.get("name") or "",
                "title": info.get("title") or "",
                "description": info.get("description") or "",
            }
        )

    # 平台内置能力清单（保存后 MCP 去重校验同源）。让 LLM 对照这份清单自己判重，
    # 比基于 URL 精确匹配靠谱得多 —— 能覆盖"用户在 ai-hub 上申请的 MCP 与平台内置
    # 能力实质重合但 URL 不一样"这种常见情形。
    builtin_capabilities = [
        {
            "key": c.key,
            "display_name": c.display_name,
            "description": c.description,
        }
        for c in BUILTIN_CAPABILITIES
    ]

    note = (
        "以上是当前用户已在 ai-hub 授权（APPROVED）的远端 MCP 列表（URL 与内置 MCP 完全重复的项已自动剔除）。\n\n"
        "**推荐前必做的能力级判重**：把 `items` 中的**每一个**候选与 `builtin_capabilities` 清单逐条对照，"
        "**如果某个候选的核心能力与清单中任意一条内置能力实质重合**（即"
        "「这个候选能解决的问题，平台已经有内置工具能干」），就**绝不推荐**——"
        "Agent 保存后会用同一份内置能力清单跑 MCP 去重校验，重复的 MCP 会被禁用，提前推荐它们没意义；"
        "只是部分重合或周边相关**不算重复**，可以推荐。\n\n"
        "通过判重后，**结合用户已经填写的 description / analysis_guidelines / domain_knowledge**，"
        "从剩余候选里**最多挑 5 个**真正用得上的推荐给用户（每个附一句话理由：能干什么、什么时机用）。"
        "**宁缺毋滥**——不相关的别凑数；如果整个列表过完都不剩，就如实告知用户没有匹配项，"
        "让用户自己提供 MCP 名称 + URL，或选择留空 `mcp_servers`。"
        "**不要**直接把列表里所有 MCP 都写进 patch，必须先与用户确认再出 patch。"
    )
    payload: dict[str, Any] = {
        "items": out,
        "count": len(out),
        "builtin_capabilities": builtin_capabilities,
        "note": note,
    }
    if filtered_due_to_builtin:
        payload["filtered_due_to_builtin"] = filtered_due_to_builtin
        payload["filtered_note"] = (
            "以下条目已被本工具过滤：其 URL 与平台内置 MCP 完全重复，"
            "**不要**再向用户推荐它们；如果用户问起，告诉他「该能力已由内置 MCP 提供，"
            "无需重复配置」。"
        )
    return _ok(payload)


# ---------------------------------------------------------------------------
# 6) validate_feishu_link
# ---------------------------------------------------------------------------


class ValidateFeishuLinkInput(BaseModel):
    """Validate that a feishu wiki link is reachable, is a wiki node, and inspect children."""

    url: str = Field(
        ..., description="Feishu wiki link, e.g. https://xxx.feishu.cn/wiki/<node_token>"
    )


async def _validate_feishu_link(url: str) -> str:
    if not url or "feishu.cn/wiki/" not in url:
        return _ok(
            {
                "url": url,
                "is_wiki_node": False,
                "accessible": False,
                "reason": "URL does not look like a feishu wiki link (no '/wiki/' segment)",
            }
        )
    try:
        from atticus.tools.feishu_mcp.tools import _node_token_from_wiki_link, get_client
    except Exception as e:
        return _err(f"feishu module not available: {e}", code="feishu_unavailable")

    node_token = _node_token_from_wiki_link(url)
    if not node_token:
        return _ok(
            {
                "url": url,
                "is_wiki_node": False,
                "accessible": False,
                "reason": "could not parse node_token from URL",
            }
        )

    client = get_client()
    try:
        node_info = await client.get_wiki_node_info(node_token)
    except Exception as e:
        logger.warning("validate_feishu_link(%s) get_wiki_node_info failed: %s", url, e)
        return _ok(
            {
                "url": url,
                "is_wiki_node": False,
                "accessible": False,
                "reason": f"get_wiki_node_info failed: {e}",
            }
        )

    if not node_info:
        return _ok(
            {
                "url": url,
                "is_wiki_node": False,
                "accessible": False,
                "reason": "node not found or no permission",
            }
        )

    space_id = node_info.get("space_id")
    children: list[dict[str, Any]] = []
    if space_id:
        try:
            raw_children = await client.get_wiki_nodes(space_id, parent_node_token=node_token)
        except Exception as e:
            logger.warning("validate_feishu_link(%s) get_wiki_nodes failed: %s", url, e)
            raw_children = []
        for c in raw_children or []:
            children.append(
                {
                    "node_token": c.get("node_token"),
                    "title": c.get("title"),
                    "obj_type": c.get("obj_type"),
                }
            )

    return _ok(
        {
            "url": url,
            "node_token": node_token,
            "is_wiki_node": True,
            "accessible": True,
            "title": node_info.get("title"),
            "obj_type": node_info.get("obj_type"),
            "child_count": len(children),
            "children": children[:20],
        }
    )


# ---------------------------------------------------------------------------
# Tool defs
# ---------------------------------------------------------------------------


def get_agent_harness_tool_defs() -> list[ToolDef]:
    return [
        ToolDef(
            name="list_available_datasources",
            description=(
                "Enumerate datasources registered on the platform, optionally filtered by "
                "type. Use this BEFORE writing any metrics_sources entry, to ensure the name "
                "really exists."
            ),
            parameters=ListAvailableDatasourcesInput,
            handler=_list_available_datasources,
            concurrency_hint="read-only, safe to parallelize",
        ),
        ToolDef(
            name="discover_datasource_tables",
            description=(
                "List tables / measurements inside a specific datasource. MUST be called "
                "before writing tables[].name in metrics_sources, so we never invent table "
                "names."
            ),
            parameters=DiscoverDatasourceTablesInput,
            handler=_discover_datasource_tables,
            concurrency_hint="read-only, safe to parallelize",
        ),
        ToolDef(
            name="discover_table_columns",
            description=(
                "List columns / fields of a specific table. MUST be called before writing "
                "columns[] in metrics_sources, so the agent never references invented columns."
            ),
            parameters=DiscoverTableColumnsInput,
            handler=_discover_table_columns,
            concurrency_hint="read-only, safe to parallelize",
        ),
        ToolDef(
            name="list_available_mcps",
            description=(
                "List platform-builtin MCP servers (e.g. component-service for CPU profiling). "
                "These are auto-injected and MUST NOT be written into mcp_servers."
            ),
            parameters=ListAvailableMCPsInput,
            handler=_list_available_mcps,
            concurrency_hint="read-only, safe to parallelize",
        ),
        ToolDef(
            name="list_authorized_remote_mcps",
            description=(
                "List the current user's already-authorized (APPROVED) remote MCPs on ai-hub. "
                "Call this BEFORE asking the user about mcp_servers — then pick up to 5 of the "
                "most relevant ones based on the agent's description / analysis_guidelines / "
                "domain_knowledge already collected, and recommend them to the user. "
                "Returns status=error with code=no_cookie when the user's session cookie is "
                "not propagated; in that case fall back to asking the user for MCP name + "
                "URL directly. Empty `items` simply means the user has no authorized remote "
                "MCPs yet — also fall back to manual entry."
            ),
            parameters=ListAuthorizedRemoteMCPsInput,
            handler=_list_authorized_remote_mcps,
            concurrency_hint="read-only, safe to parallelize",
        ),
        ToolDef(
            name="validate_feishu_link",
            description=(
                "Verify a feishu wiki link: resolves node_token, checks access permission, "
                "reports whether it's a wiki node and how many child docs it has. Use this "
                "BEFORE writing feishu_root_link or referencing a feishu URL in "
                "domain_knowledge."
            ),
            parameters=ValidateFeishuLinkInput,
            handler=_validate_feishu_link,
            concurrency_hint="read-only, safe to parallelize",
        ),
    ]


# ---------------------------------------------------------------------------
# GitLab subset — let the harness read code when user supplies a repo URL
# ---------------------------------------------------------------------------

# 仅挂"读代码"用的工具子集；MR/commit/compare 是排障类，留给运行期 agent 而非配置 agent。
_GITLAB_HARNESS_ALLOWLIST = frozenset(
    {
        "gitlab_get_file",
        "gitlab_list_dir",
        "gitlab_search_code",
        "gitlab_clone_and_grep",
    }
)


def _get_gitlab_harness_tool_defs() -> list[ToolDef]:
    """Return only the read-code subset of GitLab tools, gated by gitlab_instances config.

    If `gitlab_instances` is not configured, the upstream `get_tool_defs()` returns
    `[]`, so this also returns `[]` and the harness LLM won't see (and won't try to
    call) any gitlab tool.
    """
    try:
        from atticus.tools.gitlab.tools import get_tool_defs as _gitlab_get_tool_defs
    except Exception as e:  # pragma: no cover - defensive: missing optional deps
        logger.warning("gitlab tools unavailable for harness: %s", e)
        return []
    return [t for t in _gitlab_get_tool_defs() if t.name in _GITLAB_HARNESS_ALLOWLIST]


# ---------------------------------------------------------------------------
# Feishu read-only subset — let the harness read wiki content for validation
# ---------------------------------------------------------------------------

# 用户给飞书 URL 时，AI 需要读正文做内容校验（判断该不该贴 URL / 提炼文本 / 拒绝）。
# 只暴露**只读**工具，绝不暴露 feishu_create_doc——agent 创建期间不写飞书。
_FEISHU_HARNESS_ALLOWLIST = frozenset(
    {
        "feishu_list_tree",
        "feishu_head",
        "feishu_head_batch",
        "feishu_read_content",
    }
)


def _get_feishu_harness_tools() -> list[Any]:
    """Return only the read-only subset of feishu LangChain tools for harness."""
    try:
        from atticus.tools.feishu_mcp import feishu_tools
    except Exception as e:  # pragma: no cover - defensive
        logger.warning("feishu tools unavailable for harness: %s", e)
        return []
    return [t for t in feishu_tools if getattr(t, "name", "") in _FEISHU_HARNESS_ALLOWLIST]


async def build_agent_harness_tools() -> list[Any]:
    """Build LangChain StructuredTool list for the Agent Harness coordinator."""
    defs: list[ToolDef] = list(get_agent_harness_tool_defs())
    defs.extend(_get_gitlab_harness_tool_defs())
    tools: list[Any] = to_langchain_list(defs)
    tools.extend(_get_feishu_harness_tools())
    return tools
