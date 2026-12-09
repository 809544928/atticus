"""巡检 job handler：收到调度后执行 run_inspection。"""

import hashlib
import logging
import threading

from atticus.agents.internal import FastTaskAgent
from atticus.agents.internal.fast_task_agent import extract_last_message_text
from atticus.agents.routing.static_router import get_agent_for_request
from atticus.executor.event_loop import run_on_main_loop
from atticus.infra.agent_risk_control import check_agent_disabled
from atticus.infra.database import RequestLogStore, reset_thread_mongo
from atticus.infra.inspection_store import InspectionTaskStore
from atticus.infra.observability import trace_name_scope
from atticus.infra.trace_id_util import generate_session_id, generate_trace_id
from atticus.infra.trace_lifecycle import (
    register_trace as lifecycle_register,
)
from atticus.infra.trace_lifecycle import (
    unregister_trace as lifecycle_unregister,
)
from atticus.infra.yjob_client import INSPECTION_JOB_CLASS_NAME
from atticus.services import build_agent_run_context
from atticus.services.inspection_notify import (
    build_inspection_notify_content,
    send_inspection_notify,
)

INSPECTION_SUMMARY_SYSTEM_PROMPT = (
    "你是巡检报告摘要助手。根据用户提供的巡检分析报告，生成企业微信 Markdown 通知摘要。\n"
    "以下规则必须严格遵守，任何一条违反都视为错误输出。\n"
    "\n"
    "事实纪律：\n"
    "1. 只复述报告中明确出现的内容，不推断、不脑补未提到的信息\n"
    "2. 数值、服务名、阈值必须与报告完全一致，禁止单位换算（万/亿/K/M）、四舍五入、估算\n"
    "3. 单条发现中某项数据报告未明确时，该项写「详见报告」，不要猜\n"
    "\n"
    "格式要求（企微 Markdown 仅支持加粗、引用、<font color> 和链接，不支持列表符号/表格/代码块）：\n"
    "\n"
    "1. 第一行写整体结论，正常用 ✅ 开头，有异常用 📊 开头\n"
    "2. 空一行后，每个关键发现独占一行，按严重程度用不同格式：\n"
    '   - 严重/异常项：<font color="warning">⚠️ 内容</font>\n'
    '   - 提示/关注项：<font color="comment">ℹ️ 内容</font>\n'
    '   - 正常项（可选）：<font color="info">✅ 内容</font>\n'
    "3. 严重问题排在前面，正常项放最后\n"
    "4. 每个发现尽量一行说清，包含服务名和关键指标数值\n"
    "5. 最多列出 5 个关键发现，如有更多则合并或省略次要项\n"
    "6. 如有行动建议，最后空一行写 💡 **建议**：内容\n"
    "7. 直接输出，不要加「摘要：」等前缀\n"
    "8. 输出总长度严格控制在 500 字符以内（外层还会拼接标题和链接，总消息不能超过企微 2048 字节限制），超长会导致消息被截断\n"
    "\n"
    "内容安全约束（避免下游 WAF 拦截）：\n"
    "1. 不要原样照抄 SQL / NoSQL / Mongo / Lucene / PromQL 等任何查询语句；"
    "如需说明，用中文概括其作用，不要包含 select / insert / update / delete / drop / union / where / from 等 SQL 关键字组合\n"
    "2. 不要包含完整的 URL / 域名 / 接口路径；如需提及接口或链接，仅描述其用途，"
    "不要写出 http(s):// 开头的地址或形如 /api/xxx 的路径（注意：前面格式要求里允许的 <font color> 标签和模板里的链接除外，那些不是模型生成的内容）\n"
    "3. 不要包含代码片段、命令行、堆栈、cookie / token / 鉴权头、IP 地址、邮箱等明文\n"
    "4. 除上面允许的 <font color> 标签外，不要输出其它 HTML 标签 / <script> / JavaScript 代码 / 转义字符（如 &#x; \\u00xx 之类）\n"
    "5. 必要的服务名 / 指标名可以保留，但要去掉具体参数和长串英文标识符\n"
)

logger = logging.getLogger(__name__)

RUN_MODE_SCHEDULED = "scheduled"
RUN_MODE_MANUAL = "manual"
RUN_MODE_BURST = "burst"


def compute_instruction_hash(instruction: str, agent_name: str) -> str:
    """巡检指令版本 hash：instruction.strip() + "|" + agent_name.strip()。

    `model` 故意不参与：同 agent 内部切换模型被视为同一"版本"（避免模型运营引入的
    自动点赞/劣化告警断档）。未提供 agent 时回落到 ``"default"``，与执行逻辑保持一致。
    """
    inst = (instruction or "").strip()
    name = (agent_name or "").strip() or "default"
    payload = f"{inst}|{name}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


_DEFAULT_INSPECTION_MAX_CONCURRENT = 10
_inspection_running = 0
_inspection_cond = threading.Condition()


def _get_inspection_max_concurrent() -> int:
    from atticus.infra.config import dynamic_settings

    val = getattr(dynamic_settings, "inspection_max_concurrent", None)
    try:
        return max(int(val), 1) if val is not None else _DEFAULT_INSPECTION_MAX_CONCURRENT
    except (TypeError, ValueError):
        return _DEFAULT_INSPECTION_MAX_CONCURRENT


def _acquire_inspection_slot(timeout: float = 600) -> bool:
    global _inspection_running
    with _inspection_cond:
        return (
            _inspection_cond.wait_for(
                lambda: _inspection_running < _get_inspection_max_concurrent(),
                timeout=timeout,
            )
            and _inc_running()
        )


def _inc_running() -> bool:
    global _inspection_running
    _inspection_running += 1
    return True


def _release_inspection_slot() -> None:
    global _inspection_running
    with _inspection_cond:
        _inspection_running -= 1
        _inspection_cond.notify()


def register(executor) -> None:
    """在 executor 上注册巡检 job handler。"""
    from yjob_executor import JobContext

    @executor.handler(INSPECTION_JOB_CLASS_NAME)
    def handle_inspection(ctx: JobContext) -> None:
        params = ctx.get_params(dict)
        task_id = params.get("taskId") if isinstance(params, dict) else None
        if not task_id:
            logger.warning("inspection job missing task_id in params: %s", params)
            return
        logger.info(
            "running inspection task_id=%s, yjob task_id=%s",
            task_id,
            getattr(ctx, "task_id", None),
        )
        reset_thread_mongo()

        task = run_on_main_loop(InspectionTaskStore().get_by_id(task_id))
        if task and (task.get("burst_state") or {}).get("active"):
            logger.info("inspection: burst active, skip cron execution, task_id=%s", task_id)
            return

        if not _acquire_inspection_slot():
            logger.warning(
                "inspection: timed out waiting for concurrency slot, task_id=%s", task_id
            )
            return
        try:
            run_on_main_loop(_run_inspection(task_id, run_mode=RUN_MODE_SCHEDULED))
        finally:
            _release_inspection_slot()


async def _run_inspection(
    task_id: str,
    *,
    ignore_disabled: bool = False,
    run_mode: str = RUN_MODE_SCHEDULED,
) -> None:
    """执行一次巡检任务。

    ``run_mode``：
    - ``scheduled``：Yjob cron 正式运行，参与 auto-adoption 与劣化计算；
    - ``manual``：UI 触发 / 试跑 / Harness 等，仅作为样本观察，不参与基线/告警。
    """
    task_store = InspectionTaskStore()
    log_store = RequestLogStore()

    task = await task_store.get_by_id(task_id)
    if not task:
        logger.warning("run_inspection: task not found, task_id=%s", task_id)
        return
    if not ignore_disabled and not task.get("enabled", True):
        logger.info("run_inspection: task disabled (enabled=False), task_id=%s", task_id)
        return

    instruction = (task.get("instruction") or "").strip()
    agent_name = (task.get("agent_name") or "").strip() or "default"
    model_name = (task.get("model") or "").strip() or None
    name = task.get("name") or task_id
    instruction_hash = compute_instruction_hash(instruction, agent_name)

    if not ignore_disabled:
        from atticus.infra.risk_control_cache import is_restricted

        # 任务级别的禁用：直接跳过
        if await is_restricted("disable_inspection", task_id):
            logger.info("run_inspection: task restricted by risk control, task_id=%s", task_id)
            return

        # Agent 级别的禁用：也直接跳过本次巡检，不落 request_log / report。
        blocked, agent_id, _ = await check_agent_disabled(agent_name)
        if blocked:
            logger.info(
                "run_inspection: agent disabled by risk control, skip inspection (task_id=%s, agent_id=%s)",
                task_id,
                agent_id,
            )
            return

    trace_id = generate_trace_id()
    session_id = generate_session_id()

    acquired, _count, _limit = await lifecycle_register(
        trace_id,
        agent_name,
        source="inspection",
        enforce_limit=True,
    )
    if not acquired:
        logger.warning(
            "run_inspection: per-agent limit reached, skipping cron round, task_id=%s, agent=%s",
            task_id,
            agent_name,
        )
        return

    log_metadata: dict = {
        "task_id": task_id,
        "run_mode": run_mode,
        "instruction_hash": instruction_hash,
    }
    if model_name:
        log_metadata["model"] = model_name
    log_id = await log_store.log_request(
        trace_id=trace_id,
        query=instruction,
        agent_name=agent_name,
        user_id=None,
        session_id=session_id,
        ticket_id=trace_id,
        source="inspection",
        metadata=log_metadata,
    )
    if not log_id:
        logger.error("run_inspection: failed to create request_log, task_id=%s", task_id)
        await lifecycle_unregister(trace_id)
        return

    context = build_agent_run_context(
        session_id=session_id,
        trace_id=trace_id,
        payload=None,
        request_from=None,
        ticket_id=trace_id,
        source="inspection",
    )
    context["task_id"] = task_id

    import os

    from atticus.agents.core.backend import _get_artifacts_dir

    context["_session_artifacts_dir"] = os.path.join(_get_artifacts_dir(), session_id)
    context["run_mode"] = run_mode
    context["investigation_context"] = {"source": "inspection"}

    # Multi-vendor pool routing: ``model_name`` (user choice) stays the primary;
    # the configured defaultPool is only consulted on failure (model_router.pick).
    from atticus.services.inspection_model_options import get_inspection_default_pool

    pool_name = get_inspection_default_pool() if model_name else None

    completed = False
    lf_out: dict = {}
    try:
        # Resolve the endpoint agent inside the try block so that a failure
        # here (e.g. Mongo glitch while reading agent_config) still hits the
        # error-notify + unregister_trace path below, instead of leaking the
        # heartbeat registration and stranding request_log.answer as empty.
        # ``get_agent_for_request`` already falls back to the coordinator on
        # lookup miss, so typically does not raise.
        agent, effective_name = await get_agent_for_request(agent_name)
        trace_display_name = getattr(agent, "name", None) or effective_name or "coordinator-agent"

        # Pin the Langfuse trace name so that when the main agent run and the
        # FastTaskAgent summary share a trace_id, the UI keeps the main agent
        # name instead of getting overwritten by whichever root span is created
        # last (otherwise the trace shows up as "fast-task-agent").
        with trace_name_scope(trace_display_name):
            result = await agent.run(
                query=instruction,
                agent_name=effective_name or None,
                context=context,
                user_id=None,
                session_id=session_id,
                trace_id=trace_id,
                model_name=model_name,
                pool_name=pool_name,
                langfuse_out=lf_out,
            )

            answer = extract_last_message_text(result)
            if not answer:
                answer = "No response generated"
            logger.info("run_inspection: success, task_id=%s, trace_id=%s", task_id, trace_id)

            from atticus.infra.report_store import ReportStore

            report_store = ReportStore()
            report = await report_store.get_latest_report(trace_id, report_type=["inspection"])
            if not report or not (report.get("content") or "").strip():
                _rpt_id, _rpt_new = await report_store.create_report(
                    ticket_id=trace_id,
                    trace_id=trace_id,
                    report_type="inspection",
                    content=answer,
                    session_id=session_id,
                    agent_name=agent_name,
                    task_id=task_id,
                    run_mode=run_mode,
                )
                logger.info(
                    "run_inspection: auto-created report (agent did not call write_report), task_id=%s",
                    task_id,
                )
                content_for_output = answer
            else:
                content_for_output = report["content"].strip()

            feishu_link = task.get("feishu_output_wiki_link")
            if feishu_link and content_for_output:
                try:
                    from datetime import datetime

                    from atticus.tools.feishu_mcp.client import FeishuMCPClient
                    from atticus.tools.feishu_mcp.tools import _node_token_from_wiki_link

                    parent_node_token = _node_token_from_wiki_link(feishu_link)
                    if parent_node_token:
                        client = FeishuMCPClient()
                        title = f"巡检报告-{name}-{datetime.now().strftime('%Y-%m-%d %H:%M')}"
                        await client.create_wiki_document(
                            parent_node_token, title, content_for_output
                        )
                        logger.info("run_inspection: feishu doc created, task_id=%s", task_id)
                    else:
                        logger.warning(
                            "run_inspection: invalid feishu_output_wiki_link, task_id=%s", task_id
                        )
                except Exception:
                    logger.warning(
                        "run_inspection: failed to write feishu doc, task_id=%s",
                        task_id,
                        exc_info=True,
                    )
            await _trigger_inspection_notify(
                task=task,
                task_id=task_id,
                name=name,
                trace_id=trace_id,
                answer=content_for_output,
                is_error=False,
                langfuse_trace_id=trace_id,
                parent_span_id=lf_out.get("root_span_id"),
            )
            await log_store.update_answer(trace_id, answer)
        completed = True
    except Exception as e:
        logger.exception("run_inspection: agent run failed, task_id=%s", task_id)
        error_answer = f"[Error] {e}"
        try:
            from atticus.infra.metrics import agent_error as _err_metric

            _err_metric.emit(
                source="inspection",
                exc=e,
                agent_name=agent_name,
                trace_id=trace_id,
                task_id=task_id,
            )
        except Exception:
            logger.debug("agent_error metric emit suppressed (inspection)", exc_info=True)
        await _trigger_inspection_notify(
            task=task,
            task_id=task_id,
            name=name,
            trace_id=trace_id,
            answer=error_answer,
            is_error=True,
            langfuse_trace_id=trace_id,
            parent_span_id=lf_out.get("root_span_id"),
        )
        await log_store.update_answer(trace_id, error_answer)
        completed = True
    finally:
        if completed:
            await lifecycle_unregister(trace_id)
            from atticus.agents.core.backend import cleanup_session_artifacts

            cleanup_session_artifacts(session_id)


async def _generate_summary(
    answer: str,
    *,
    langfuse_trace_id: str | None = None,
    parent_span_id: str | None = None,
    trace_id: str | None = None,
) -> str:
    """用 fast model 对巡检结果生成企微通知摘要（分行、带严重程度标记）。

    通过 FastTaskAgent 上报 Langfuse；当传入 ``langfuse_trace_id`` + ``parent_span_id``
    时，本次摘要生成会挂在主 agent 的 root span 下，形成「coordinator-agent > summary」层次。

    模型由 ``inspection_summary_model`` 配置决定，未配置时走 ``llm_fast_model``。
    """
    from atticus.infra.config import dynamic_settings

    summary_model = (
        getattr(dynamic_settings, "inspection_summary_model", None) or ""
    ).strip() or None
    return await FastTaskAgent().run(
        query=answer,
        system_prompt=INSPECTION_SUMMARY_SYSTEM_PROMPT,
        trace_id=trace_id,
        langfuse_trace_id=langfuse_trace_id,
        parent_span_id=parent_span_id,
        tags=["inspection", "summary"],
        model_name=summary_model,
    )


async def _trigger_inspection_notify(
    task: dict,
    task_id: str,
    name: str,
    trace_id: str,
    answer: str,
    is_error: bool = False,
    langfuse_trace_id: str | None = None,
    parent_span_id: str | None = None,
) -> None:
    """根据任务配置发送群/个人/webhook通知（有配置才发）。"""
    group_id = (task.get("notify_group") or "").strip()
    persons = task.get("notify_persons") or []
    webhooks = task.get("notify_webhooks") or []
    logger.info(
        "inspection_notify: task_id=%s, group_id=%r, persons=%r, webhooks=%r, is_error=%s",
        task_id,
        group_id,
        persons,
        webhooks,
        is_error,
    )
    if not group_id and not persons and not webhooks:
        logger.info("inspection_notify: no recipients configured, skip, task_id=%s", task_id)
        return

    summary = ""
    if not is_error:
        summary = await _generate_summary(
            answer,
            langfuse_trace_id=langfuse_trace_id,
            parent_span_id=parent_span_id,
            trace_id=trace_id,
        )

    content = build_inspection_notify_content(
        task_name=name,
        task_id=task_id,
        trace_id=trace_id,
        summary=summary or None,
        is_error=is_error,
    )
    await send_inspection_notify(
        content,
        group_id=group_id or None,
        user_ids=persons or None,
        webhook_urls=webhooks or None,
    )
