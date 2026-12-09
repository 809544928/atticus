"""API routes for SOP Harness: write optimized SOP to Feishu and fetch agent tool context."""

import logging

from fastapi import APIRouter, Depends, Query

from atticus.infra.agent_config_store import AgentConfigStore
from atticus.infra.auth import CurrentUser, get_current_user
from atticus.models.common_schemas import BizCode, StatusInfo
from atticus.models.sop_schemas import (
    AgentToolInfo,
    AgentToolsBody,
    AgentToolsResponse,
    ReadFeishuBody,
    ReadFeishuResponse,
    WriteFeishuBody,
    WriteFeishuRequest,
    WriteFeishuResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/atticus/sop", tags=["sop"])


@router.get("/agent-tools", response_model=AgentToolsResponse)
async def get_agent_tools(
    agentName: str,
    current_user: CurrentUser = Depends(get_current_user),
) -> AgentToolsResponse:
    """Return the tools, MCP servers, and feishu_root_link configured for an agent.

    The frontend uses this to display available tool context on the SOP Harness page,
    and the data is injected into the SOP optimization prompt so the generated SOP
    only references tools the agent can actually call.
    """
    if not agentName.strip():
        return AgentToolsResponse(
            status=StatusInfo.error("agentName is required", BizCode.PARAM_ERROR),
        )

    agent = agentName.strip()
    store = AgentConfigStore()
    config = await store.get_config(agent)
    if not config:
        return AgentToolsResponse(
            status=StatusInfo.error(f"Agent '{agent}' not found", BizCode.PARAM_ERROR),
        )

    tools: list[AgentToolInfo] = []
    mcp_server_names: list[str] = []

    # ── 内置工具：与执行同源 ──────────────────────────────────────────
    # coordinator 类 agent（agent 广场里的均是）挂 BIZ_BASED_TOOL_SOURCES。
    # 实际 assemble 一遍拿真实工具实例的 name/description，让生成的 SOP 能引用到
    # apm_overview / log_search / istio_* 等内置工具（此前只返回 MCP，写作约束失效）。
    # 不传 session_dir：跳过 code_exec / batch_tool 等依赖会话目录、与 SOP 写作无关的工具。
    try:
        from atticus.agents.prompt_template.tool_assembly import (
            BIZ_BASED_TOOL_SOURCES,
            assemble_tools,
        )

        actual_tools, _specs = await assemble_tools(
            list(BIZ_BASED_TOOL_SOURCES), agent_name=agent, session_dir=None
        )
        for t in actual_tools:
            name = getattr(t, "name", "") or ""
            if not name:
                continue
            # LangChain StructuredTool.args → {param: {type, description, ...}}；供自检校验参数名
            try:
                params = dict(getattr(t, "args", {}) or {})
            except Exception:  # noqa: BLE001 — 单个工具取参失败降级为空，但要留痕定位
                logger.warning(
                    "get_agent_tools: read .args failed for builtin tool %r (agent=%s)",
                    name, agent, exc_info=True,
                )
                params = {}
            tools.append(AgentToolInfo(
                name=name,
                description=getattr(t, "description", "") or "",
                source="builtin",
                parameters=params,
            ))
    except Exception:  # noqa: BLE001 — 装配失败不应让整个接口挂掉
        logger.warning("get_agent_tools: assemble builtin tools failed for %s", agent, exc_info=True)

    # ── MCP 工具：列出配置声明的 MCP server 及其工具（不含参数 schema）─────
    mcp_servers = config.get("mcp_servers") or []
    for mcp in mcp_servers:
        server_name = mcp.get("name") or mcp.get("server_name") or ""
        if server_name:
            mcp_server_names.append(server_name)
            mcp_tools = mcp.get("tools") or []
            for t in mcp_tools:
                tool_name = t if isinstance(t, str) else (t.get("name") or "")
                if tool_name:
                    tools.append(AgentToolInfo(
                        name=tool_name,
                        description=t.get("description", "") if isinstance(t, dict) else "",
                        source=f"mcp:{server_name}",
                    ))

    feishu_root_link = config.get("feishu_root_link") or None

    return AgentToolsResponse(
        status=StatusInfo.success(),
        body=AgentToolsBody(
            agentName=agentName.strip(),
            tools=tools,
            mcpServers=mcp_server_names,
            feishuRootLink=feishu_root_link,
        ),
    )


@router.post("/write-feishu", response_model=WriteFeishuResponse)
async def write_to_feishu(
    req: WriteFeishuRequest,
    current_user: CurrentUser = Depends(get_current_user),
) -> WriteFeishuResponse:
    """Write optimized SOP content to a new Feishu wiki document under the specified directory."""
    parent_link = (req.parentWikiLink or "").strip()
    title = (req.title or "").strip()
    content = (req.content or "").strip()

    if not parent_link:
        return WriteFeishuResponse(
            status=StatusInfo.error("parentWikiLink is required", BizCode.PARAM_ERROR),
        )
    if not title:
        return WriteFeishuResponse(
            status=StatusInfo.error("title is required", BizCode.PARAM_ERROR),
        )
    if not content:
        return WriteFeishuResponse(
            status=StatusInfo.error("content is required", BizCode.PARAM_ERROR),
        )

    from atticus.tools.feishu_mcp.tools import _node_token_from_wiki_link, get_client

    parent_node_token = _node_token_from_wiki_link(parent_link)
    if not parent_node_token:
        return WriteFeishuResponse(
            status=StatusInfo.error(
                "无法从 parentWikiLink 解析出 node_token，请检查链接格式",
                BizCode.PARAM_ERROR,
            ),
        )

    try:
        client = get_client()
        result = await client.create_wiki_document(
            parent_node_token=parent_node_token,
            title=title,
            markdown_content=content,
        )
        logger.info(
            "SOP written to Feishu: title=%s, doc_id=%s, user=%s",
            title, result.get("document_id"), current_user.mail,
        )
        return WriteFeishuResponse(
            status=StatusInfo.success(),
            body=WriteFeishuBody(
                documentId=result.get("document_id", ""),
                url=result.get("url", ""),
                wikiToken=result.get("wiki_token", ""),
            ),
        )
    except Exception as e:
        logger.error("Failed to write SOP to Feishu: %s", e, exc_info=True)
        return WriteFeishuResponse(
            status=StatusInfo.error(f"写入飞书失败: {e}", BizCode.INTERNAL_ERROR),
        )


@router.get("/read-feishu", response_model=ReadFeishuResponse)
async def read_from_feishu(
    wikiLink: str = Query(..., description="原 SOP 的飞书 wiki 链接或 node_token"),
    current_user: CurrentUser = Depends(get_current_user),
) -> ReadFeishuResponse:
    """读取飞书 wiki 文档全文（优化模式下让 SOP Harness 拉取原 SOP，无需本地飞书 MCP）。"""
    link = (wikiLink or "").strip()
    if not link:
        return ReadFeishuResponse(
            status=StatusInfo.error("wikiLink is required", BizCode.PARAM_ERROR),
        )

    from atticus.tools.feishu_mcp.tools import _node_token_from_wiki_link, get_client

    node_token = _node_token_from_wiki_link(link)
    if not node_token:
        return ReadFeishuResponse(
            status=StatusInfo.error("无法从 wikiLink 解析出 node_token，请检查链接格式", BizCode.PARAM_ERROR),
        )

    try:
        client = get_client()
        node_info = await client.get_wiki_node_info(node_token)
        obj_token = (node_info or {}).get("obj_token")
        if not obj_token:
            return ReadFeishuResponse(
                status=StatusInfo.error("无法解析 wiki 节点对应文档（obj_token 缺失）", BizCode.INTERNAL_ERROR),
            )
        markdown = await client.get_docx_content(obj_token)
        return ReadFeishuResponse(
            status=StatusInfo.success(),
            body=ReadFeishuBody(markdown=markdown or "", title=(node_info or {}).get("title", "")),
        )
    except Exception as e:
        logger.error("Failed to read SOP from Feishu: %s", e, exc_info=True)
        return ReadFeishuResponse(
            status=StatusInfo.error(f"读取飞书失败: {e}", BizCode.INTERNAL_ERROR),
        )
