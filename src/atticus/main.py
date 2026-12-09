import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from atticus.api.agent import router as agent_router
from atticus.api.agent.agent_config_routes import router as agent_config_router
from atticus.api.agent.external_skill_routes import router as external_skill_router
from atticus.api.agent.rag_binding_routes import router as rag_binding_router
from atticus.api.alert_analysis import router as alert_analysis_router
from atticus.api.biz.biz import router as biz_router
from atticus.api.biz.datasource_routes import router as datasource_router
from atticus.api.biz.mcp_proxy_routes import router as mcp_proxy_router
from atticus.api.biz.skill_proxy_routes import router as skill_proxy_router
from atticus.api.chat.chat import router as chat_router
from atticus.api.chat.chat_history import router as chat_history_router
from atticus.api.chat.open_chat import router as open_chat_router
from atticus.api.chat.open_chat_mcp import router as open_chat_mcp_router
from atticus.api.chat.service_chat import router as service_chat_router
from atticus.api.chat.share import router as share_router
from atticus.api.dashboard import dashboard_router
from atticus.api.inspection import router as inspection_router
from atticus.api.ops.agent_concurrency_routes import router as ops_concurrency_router
from atticus.api.ops.model_routing_routes import router as ops_model_routing_router
from atticus.api.quality_risk import quality_risk_router
from atticus.api.reports import router as reports_router
from atticus.api.routes import router
from atticus.api.sop import router as sop_router
from atticus.api.ticket import router as ticket_router
from atticus.infra.config import dynamic_settings
from atticus.infra.logging_config import (
    clear_trace_id,
    extract_trace_id_from_headers,
    generate_trace_id,
    set_trace_id,
    setup_logging,
)
from atticus.infra.observability import init_langfuse, is_langfuse_enabled, shutdown_langfuse
from atticus.models.common_schemas import BizCode, StatusInfo

# Configure logging (mimics Java Logback structure)
log_level = dynamic_settings.log_level or ("DEBUG" if dynamic_settings.debug else "INFO")
setup_logging(
    log_dir=dynamic_settings.log_dir,
    log_level=log_level,
    enable_console=True,  # Console output for development
)

# Silence noisy third-party loggers
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logging.getLogger("openai").setLevel(logging.WARNING)
logging.getLogger("watchfiles").setLevel(logging.WARNING)  # File watcher for hot reload
logging.getLogger("opentelemetry.context").setLevel(
    logging.CRITICAL
)  # Langfuse OTel cross-thread detach noise

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan handler."""
    # Startup
    import asyncio

    from atticus.executor.event_loop import set_main_loop

    set_main_loop(asyncio.get_running_loop())

    logger.info(f"🚀 Starting {dynamic_settings.app_name}")
    logger.info(f"   Debug mode: {dynamic_settings.debug}")
    logger.info(f"   API docs: http://{dynamic_settings.host}:{dynamic_settings.port}/docs")

    # Ensure MongoDB indexes
    from atticus.infra.agent_config_store import AgentConfigStore
    from atticus.infra.database import RequestLogStore
    from atticus.infra.inspection_store import InspectionTaskStore

    try:
        await AgentConfigStore().ensure_indexes()
    except Exception as e:
        logger.warning(f"Failed to ensure agent_config indexes: {e}")
    try:
        await RequestLogStore().ensure_indexes()
    except Exception as e:
        logger.warning(f"Failed to ensure request_logs indexes: {e}")
    try:
        await InspectionTaskStore().ensure_indexes()
    except Exception as e:
        logger.warning(f"Failed to ensure inspection_tasks indexes: {e}")
    try:
        from atticus.infra.ticket_store import TicketEventStore, TicketStore

        await TicketStore().ensure_indexes()
        await TicketEventStore().ensure_indexes()
    except Exception as e:
        logger.warning(f"Failed to ensure ticket indexes: {e}")
    try:
        from atticus.infra.share_store import ShareStore

        await ShareStore().ensure_indexes()
    except Exception as e:
        logger.warning(f"Failed to ensure shared_sessions indexes: {e}")
    try:
        from atticus.infra.report_store import ReportStore

        await ReportStore().ensure_indexes()
    except Exception as e:
        logger.warning(f"Failed to ensure reports indexes: {e}")
    try:
        from atticus.infra.quality_risk_store import QualityRiskStore

        await QualityRiskStore().ensure_indexes()
    except Exception as e:
        logger.warning(f"Failed to ensure quality_risk indexes: {e}")
    try:
        from atticus.infra.alert_group_tag_store import AlertGroupTagStore

        await AlertGroupTagStore().ensure_indexes()
    except Exception as e:
        logger.warning(f"Failed to ensure alert_group_tags indexes: {e}")

    # Initialize Langfuse observability
    if init_langfuse():
        logger.info(f"   Langfuse: enabled ({dynamic_settings.langfuse_host})")
    else:
        if dynamic_settings.langfuse_enabled:
            logger.warning("   Langfuse: enabled but failed to initialize")
        else:
            logger.info("   Langfuse: disabled")

    # Start Pod heartbeat (proves this Pod is alive; used by trace recovery)
    from atticus.infra.trace_heartbeat import start_pod_heartbeat, stop_pod_heartbeat

    await start_pod_heartbeat()

    # Start trace lifecycle renewal loop (batch-renews ZSET scores for all local traces)
    from atticus.infra.trace_lifecycle import start_renewal_loop, stop_renewal_loop

    await start_renewal_loop()

    # Start LLM task pool (controls per-Pod LLM concurrency)
    from atticus.infra.llm_task_pool import get_task_pool

    await get_task_pool().start()

    # Start Influx metrics writer (async batch, no-op when unconfigured).
    # Must never block startup: start() is idempotent and safe even if
    # influx_write_config is empty.
    from atticus.infra.influx_writer import get_influx_writer

    await get_influx_writer().start()

    # Async MCP dedup verification: resume pending/verifying items after Pod restart
    # + 周期性兜底扫描，捡回 SIGKILL/锁泄漏导致的孤儿 pending 任务
    mcp_verify_scan_task: asyncio.Task | None = None
    try:
        from atticus.infra.mcp_verify_service import scan_pending_and_reschedule

        async def _mcp_verify_periodic_scan() -> None:
            # 首次启动立即扫一次
            try:
                await scan_pending_and_reschedule()
            except Exception:
                logger.exception("scan_pending_and_reschedule: initial scan failed")
            # 周期扫描兜底：间隔远大于锁 TTL（60s），确保孤儿锁有机会过期后被重新
            # 调度；频率不用太高，MCP 列表变化是低频事件（主要靠保存即时触发）。
            while True:
                await asyncio.sleep(300)
                try:
                    await scan_pending_and_reschedule()
                except Exception:
                    logger.exception("scan_pending_and_reschedule: periodic scan failed")

        # 保存强引用，防止任务被 GC（Python asyncio 官方建议）+ 支持 shutdown 时取消
        mcp_verify_scan_task = asyncio.create_task(
            _mcp_verify_periodic_scan(), name="mcp_verify_periodic_scan"
        )
    except Exception:
        logger.warning("Failed to schedule MCP verify scan on startup", exc_info=True)

    # Async external skill LLM verification: 与 mcp_verify 同构 ─ 启动即扫一次 + 300s 周期。
    # 把 agent_config.external_skills[i].verification_status == 'verifying' 的条目
    # 重投到 llm_task_pool；Redis 锁保证多 Pod 不会重复跑同一个 (item_id, sha)。
    external_skill_verify_scan_task: asyncio.Task | None = None
    try:
        from atticus.services.external_skill_verify_service import (
            scan_pending_and_reschedule as scan_pending_external_skill,
        )

        async def _external_skill_verify_periodic_scan() -> None:
            try:
                await scan_pending_external_skill()
            except Exception:
                logger.exception("external_skill scan_pending_and_reschedule: initial scan failed")
            while True:
                await asyncio.sleep(300)
                try:
                    await scan_pending_external_skill()
                except Exception:
                    logger.exception(
                        "external_skill scan_pending_and_reschedule: periodic scan failed"
                    )

        external_skill_verify_scan_task = asyncio.create_task(
            _external_skill_verify_periodic_scan(),
            name="external_skill_verify_periodic_scan",
        )
    except Exception:
        logger.warning("Failed to schedule external skill verify scan on startup", exc_info=True)

    # External skill 孤儿 draft GC：回收 add 后用户从未 save 的版本（OSS + 版本表）。
    # 周期 1h，older_than_hours=24（给"先试 add 再做点别的再保存"的人留够窗口）。
    external_skill_draft_gc_task: asyncio.Task | None = None
    try:
        from atticus.services.external_skill_diff import gc_orphan_drafts

        async def _external_skill_draft_gc_periodic() -> None:
            await asyncio.sleep(60)  # 启动后等一会再跑，避免和其它启动任务抢 IO
            while True:
                try:
                    await gc_orphan_drafts(older_than_hours=24)
                except Exception:
                    logger.exception("external_skill draft GC: scan failed")
                await asyncio.sleep(3600)

        external_skill_draft_gc_task = asyncio.create_task(
            _external_skill_draft_gc_periodic(),
            name="external_skill_draft_gc",
        )
    except Exception:
        logger.warning("Failed to schedule external skill draft GC on startup", exc_info=True)

    def _spawn_periodic(name: str, interval_s: int, fn, *, run_first: bool = False):
        """启动周期任务：每 interval_s 跑一次 fn()，异常吞掉打日志。run_first=立即先跑一次。"""

        async def loop() -> None:
            if run_first:
                try:
                    await fn()
                except Exception:
                    logger.exception("%s: first run failed", name)
            while True:
                await asyncio.sleep(interval_s)
                try:
                    await fn()
                except Exception:
                    logger.exception("%s: run failed", name)

        return asyncio.create_task(loop(), name=name)

    # 工单 POST CHECK 本地兜底：无 YJob 时由 asyncio 每分钟扫到期工单
    verify_tick_task: asyncio.Task | None = None
    try:
        from atticus.infra.yjob_client import get_yjob_config

        if not get_yjob_config():
            from atticus.executor.handlers.verify_tick_handler import run_due_verifications

            verify_tick_task = _spawn_periodic("verify_tick_periodic", 60, run_due_verifications)
            logger.info("verify_tick local fallback enabled (no yjob_config)")
    except Exception:
        logger.warning("Failed to schedule verify_tick local fallback", exc_info=True)

    # 工单卡单恢复：fire-and-forget 任务进程崩会丢；启动扫一次 + 每 5 分钟兜底
    ticket_recovery_task: asyncio.Task | None = None
    try:
        from atticus.services.ticket_agent_service import recover_stalled_analyses

        ticket_recovery_task = _spawn_periodic(
            "ticket_recovery_periodic",
            300,
            recover_stalled_analyses,
            run_first=True,
        )
    except Exception:
        logger.warning("Failed to schedule ticket recovery", exc_info=True)

    # Start yjob executor background services (heartbeat, reporter, retriever).
    # mount() registers routes but uses on_event("startup") which is ignored
    # when lifespan is used, so we drive the lifecycle here explicitly.
    from atticus.executor.config import get_executor

    executor = get_executor()
    if executor is not None:
        executor._deferred_start()

    yield

    # Shutdown
    logger.info(f"👋 Shutting down {dynamic_settings.app_name}")

    await stop_pod_heartbeat()
    await stop_renewal_loop()

    # 先停 MCP 校验周期扫描任务，避免它在 llm_task_pool 关闭期间继续向 pool 投递
    # 新任务（导致 shutdown 被拖或 submit 失败打噪声日志）。
    if mcp_verify_scan_task is not None and not mcp_verify_scan_task.done():
        mcp_verify_scan_task.cancel()
        try:
            await mcp_verify_scan_task
        except (asyncio.CancelledError, Exception):  # noqa: BLE001 - shutdown 阶段吞掉一切
            pass

    # 同样原因：external skill 校验扫描任务也要在 task pool shutdown 之前取消。
    if external_skill_verify_scan_task is not None and not external_skill_verify_scan_task.done():
        external_skill_verify_scan_task.cancel()
        try:
            await external_skill_verify_scan_task
        except (asyncio.CancelledError, Exception):  # noqa: BLE001 - shutdown 阶段吞掉一切
            pass

    if external_skill_draft_gc_task is not None and not external_skill_draft_gc_task.done():
        external_skill_draft_gc_task.cancel()
        try:
            await external_skill_draft_gc_task
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass

    if verify_tick_task is not None and not verify_tick_task.done():
        verify_tick_task.cancel()
        try:
            await verify_tick_task
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass

    if ticket_recovery_task is not None and not ticket_recovery_task.done():
        ticket_recovery_task.cancel()
        try:
            await ticket_recovery_task
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass

    from atticus.infra.llm_task_pool import get_task_pool

    await get_task_pool().shutdown()

    # Drain Influx writer (time-bounded so a dead Influx can't block shutdown).
    try:
        from atticus.infra.influx_writer import get_influx_writer

        await get_influx_writer().stop(timeout=5.0)
    except Exception:
        logger.debug("InfluxWriter.stop raised during shutdown (ignored)", exc_info=True)

    # 释放本 pod 持有的所有 MCP 校验锁：兜底 pool.shutdown 强制取消 _run_verify
    # 时 finally 里 release 没跑完的情况，避免锁泄漏（Redis TTL 60s 也会兜一次）。
    try:
        from atticus.infra.mcp_verify_lock import release_all_local

        await release_all_local()
    except Exception:
        logger.warning("Failed to release local MCP verify locks on shutdown", exc_info=True)

    if executor is not None:
        executor.shutdown()

    # Flush and shutdown Langfuse (ensure all traces are sent)
    if is_langfuse_enabled():
        shutdown_langfuse()
        logger.debug("Langfuse shutdown complete")

    # Cleanup resources (e.g., close HTTP clients)
    from atticus.tools.feishu_mcp.tools import _client

    if _client:
        await _client.close()

    # Close LangGraph checkpointer (MongoDB client)
    try:
        from atticus.infra.checkpointing import close_checkpointer

        close_checkpointer()
    except Exception:
        logger.debug("Failed to close checkpointer", exc_info=True)

    # Close MCP client sessions
    try:
        from atticus.tools.mcp_client import close_all_mcp_sessions

        await close_all_mcp_sessions()
        logger.debug("MCP client sessions closed")
    except Exception as e:
        logger.error(f"Error closing MCP sessions: {e}")


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    app = FastAPI(
        title=dynamic_settings.app_name,
        description="Multi-Agent System for Online Debugging and Analysis",
        version="0.1.0",
        lifespan=lifespan,
    )

    # CORS middleware
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Trace ID middleware (must be added after CORS to run before it)
    @app.middleware("http")
    async def trace_id_middleware(request: Request, call_next):
        """Extract or generate trace_id for each request (similar to Java MDC)."""
        # Extract from headers or generate new one
        headers_dict = dict(request.headers)
        trace_id = extract_trace_id_from_headers(headers_dict) or generate_trace_id()

        # Set trace_id in context (like Java MDC.put)
        token = set_trace_id(trace_id)
        try:
            response = await call_next(request)
            # Add trace_id to response headers for debugging
            response.headers["X-Trace-Id"] = trace_id
            return response
        finally:
            # Clear trace_id after request (like Java MDC.clear)
            clear_trace_id(token)

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        errors = exc.errors()
        detail = (
            "; ".join(
                f"{'.'.join(str(p) for p in e['loc'])}: {e.get('msg', '')}" for e in errors[:3]
            )
            or "参数校验失败"
        )
        status = StatusInfo.error(detail, BizCode.PARAM_ERROR).model_dump()
        status["serverResponseTime"] = int(time.time() * 1000)
        body = {"status": status, "body": None}
        return JSONResponse(status_code=200, content=body)

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled exception: %s", exc)
        detail = str(exc) if str(exc) else "服务器内部错误"
        status = StatusInfo.error(detail, BizCode.INTERNAL_ERROR).model_dump()
        status["serverResponseTime"] = int(time.time() * 1000)
        body = {"status": status, "body": None}
        return JSONResponse(status_code=200, content=body)

    # Include routers (agent_config before agent so /atticus/agent/config/* is matched first)
    app.include_router(router)
    app.include_router(agent_config_router)
    app.include_router(external_skill_router)
    app.include_router(rag_binding_router)
    app.include_router(agent_router)
    app.include_router(alert_analysis_router)
    app.include_router(inspection_router)
    app.include_router(ticket_router)
    app.include_router(biz_router)
    app.include_router(chat_router)
    app.include_router(open_chat_router)
    app.include_router(open_chat_mcp_router)
    app.include_router(service_chat_router)
    app.include_router(chat_history_router)
    app.include_router(share_router)
    app.include_router(datasource_router)
    app.include_router(mcp_proxy_router)
    app.include_router(skill_proxy_router)
    app.include_router(dashboard_router)
    app.include_router(quality_risk_router)
    app.include_router(sop_router)
    app.include_router(reports_router)
    app.include_router(ops_concurrency_router)
    app.include_router(ops_model_routing_router)

    frontend_dir = Path(__file__).resolve().parents[2] / "frontend"
    if frontend_dir.exists():
        app.mount("/frontend", StaticFiles(directory=frontend_dir), name="frontend")

    from atticus.executor.config import get_executor

    executor = get_executor()
    if executor is not None:
        executor.mount(app)

    return app


# Create application instance
app = create_app()

if __name__ == "__main__":
    import uvicorn

    # log_config=None disables uvicorn's default logging config,
    # so it uses our logging_config.py setup instead
    uvicorn.run(
        "atticus.main:app",
        host=dynamic_settings.host,
        port=dynamic_settings.port,
        log_config=None,
    )
