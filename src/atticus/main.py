# 通过 server.py 启动时，Uvicorn 按 "atticus.main:app" 导入本模块，
# 执行模块顶层代码，再读取模块变量 app。阅读时可以顺着这几个阶段找代码：
# 1. 导入模块并配置日志，执行文件末尾的 app = create_app()。
# 2. 创建 FastAPI 对象，注册生命周期、中间件、异常处理器和路由。
# 3. 框架进入 lifespan，执行到 yield，随后开始处理 HTTP 请求。
# 4. 正常关闭时，框架从 yield 后继续执行，停止后台任务并释放资源。

import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

# 各业务模块在导入时构建自己的路由对象，后面由 create_app() 统一接入应用。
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

# 这段代码位于模块顶层，导入时就会配置日志。优先使用显式配置的级别，
# 其次按 debug 选择 DEBUG 或 INFO。日志结构类似 Java 的 Logback。
log_level = dynamic_settings.log_level or ("DEBUG" if dynamic_settings.debug else "INFO")
setup_logging(
    log_dir=dynamic_settings.log_dir,
    log_level=log_level,
    enable_console=True,  # 本地开发时可在终端直接查看日志
)

# 提高第三方库的日志阈值，减少 HTTP 客户端和文件监控等组件的日志噪声。
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logging.getLogger("openai").setLevel(logging.WARNING)
logging.getLogger("watchfiles").setLevel(logging.WARNING)  # 热重载时用于监控文件变化
logging.getLogger("opentelemetry.context").setLevel(
    logging.CRITICAL
)  # 减少 Langfuse 使用 OpenTelemetry 时的跨线程日志噪声

logger = logging.getLogger(__name__)


# async def 中包含 yield，因此这里是异步生成器。装饰器把它包装成
# 可供框架用 async with 进入和退出的上下文管理器。
@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan handler."""
    # 启动阶段。框架进入生命周期时，从这里顺序执行到 yield。
    import asyncio

    from atticus.executor.event_loop import set_main_loop

    # 保存 Uvicorn 正在使用的事件循环，供 YJob 工作线程提交异步操作。
    set_main_loop(asyncio.get_running_loop())

    logger.info(f"🚀 Starting {dynamic_settings.app_name}")
    logger.info(f"   Debug mode: {dynamic_settings.debug}")
    logger.info(f"   API docs: http://{dynamic_settings.host}:{dynamic_settings.port}/docs")

    # 逐组等待 MongoDB 索引准备完成。下面的 try 块捕获到异常时，
    # 记录警告并继续下一组。工单和工单事件的索引共用一个 try 块。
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

    # 初始化用于记录 LLM 调用链路的 Langfuse，并按结果输出启动日志。
    if init_langfuse():
        logger.info(f"   Langfuse: enabled ({dynamic_settings.langfuse_host})")
    else:
        if dynamic_settings.langfuse_enabled:
            logger.warning("   Langfuse: enabled but failed to initialize")
        else:
            logger.info("   Langfuse: disabled")

    # 启动 Pod 心跳，定期在 Redis 更新存活标记，供 trace 恢复逻辑使用。
    from atticus.infra.trace_heartbeat import start_pod_heartbeat, stop_pod_heartbeat

    await start_pod_heartbeat()

    # 启动 trace 续期循环，批量更新本进程正在处理的 trace 的活动时间。
    from atticus.infra.trace_lifecycle import start_renewal_loop, stop_renewal_loop

    await start_renewal_loop()

    # 启动 LLM 任务池，处理排队任务并控制单个 Pod 的并发。
    from atticus.infra.llm_task_pool import get_task_pool

    await get_task_pool().start()

    # 有有效配置时，启动 Influx 后台任务，批量写入指标。
    # 缺少有效配置时以空操作模式运行。重复调用 start() 会直接返回。
    from atticus.infra.influx_writer import get_influx_writer

    await get_influx_writer().start()

    # 恢复因进程重启而中断的 MCP 校验任务，并通过周期扫描找回遗漏的任务。
    # 内层 async def 定义扫描逻辑。下方 create_task() 把它交给事件循环调度，
    # lifespan 可以继续往下走，首轮扫描可能在应用启动完成后才结束。
    mcp_verify_scan_task: asyncio.Task | None = None
    try:
        from atticus.infra.mcp_verify_service import scan_pending_and_reschedule

        async def _mcp_verify_periodic_scan() -> None:
            # 后台任务获得执行机会后，先扫一轮再进入循环。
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

        # 保存任务对象，使其在运行期间保持可引用，并在关闭时用它取消任务。
        mcp_verify_scan_task = asyncio.create_task(
            _mcp_verify_periodic_scan(), name="mcp_verify_periodic_scan"
        )
    except Exception:
        logger.warning("Failed to schedule MCP verify scan on startup", exc_info=True)

    # 恢复外部 Skill 的 LLM 校验。首轮直接扫描，此后每轮结束后等 300 秒。
    # 将状态为 verifying 的条目重新提交到 LLM 任务池，Redis 锁负责跨 Pod 去重。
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

    # 定期回收超过 24 小时的孤立外部 Skill 草稿，包括版本记录和 OSS 文件。
    # 为用户保留试用草稿再保存的时间，回收任务每轮结束后等待一小时。
    external_skill_draft_gc_task: asyncio.Task | None = None
    try:
        from atticus.services.external_skill_diff import gc_orphan_drafts

        async def _external_skill_draft_gc_periodic() -> None:
            await asyncio.sleep(60)  # 错开启动阶段的 I/O 高峰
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

    # 没有 YJob 配置时，使用本地周期任务检查到期工单。
    # run_first 默认为 False，所以首轮检查前也会等待 60 秒。
    verify_tick_task: asyncio.Task | None = None
    try:
        from atticus.infra.yjob_client import get_yjob_config

        if not get_yjob_config():
            from atticus.executor.handlers.verify_tick_handler import run_due_verifications

            verify_tick_task = _spawn_periodic("verify_tick_periodic", 60, run_due_verifications)
            logger.info("verify_tick local fallback enabled (no yjob_config)")
    except Exception:
        logger.warning("Failed to schedule verify_tick local fallback", exc_info=True)

    # 工单分析任务可能因进程退出而中断。run_first=True 让恢复任务先扫一轮，
    # 之后每轮结束后等待 300 秒，继续检查卡住的工单分析。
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

    # create_app() 中的 mount() 挂载了 YJob 路由。应用使用 lifespan，
    # 因此在这里显式启动 YJob 的心跳、状态上报和任务拉取。
    from atticus.executor.config import get_executor

    executor = get_executor()
    if executor is not None:
        executor._deferred_start()

    # 执行到 yield 时，框架收到启动阶段已完成的信号，Uvicorn 随后开始提供服务。
    # lifespan 暂停在这里，保留任务对象等局部变量，框架在正常关闭时让它继续。
    yield

    # 关闭阶段。先停后台任务，再逐步释放它们使用的资源。
    logger.info(f"👋 Shutting down {dynamic_settings.app_name}")

    await stop_pod_heartbeat()
    await stop_renewal_loop()

    # 先停 MCP 校验扫描，避免关闭任务池时继续向池中投递任务。
    # cancel() 发出取消请求，await 等该任务处理取消并退出。
    if mcp_verify_scan_task is not None and not mcp_verify_scan_task.done():
        mcp_verify_scan_task.cancel()
        try:
            await mcp_verify_scan_task
        except (asyncio.CancelledError, Exception):  # noqa: BLE001 - shutdown 阶段吞掉一切
            pass

    # 外部 Skill 校验扫描也会投递任务，因此在关闭任务池前一并取消。
    if external_skill_verify_scan_task is not None and not external_skill_verify_scan_task.done():
        external_skill_verify_scan_task.cancel()
        try:
            await external_skill_verify_scan_task
        except (asyncio.CancelledError, Exception):  # noqa: BLE001 - shutdown 阶段吞掉一切
            pass

    # 清理草稿回收、工单复查和工单恢复的后台任务。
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

    # 标记 LLM 任务池停止并记录当前运行和排队的任务数。
    await get_task_pool().shutdown()

    # 给 Influx 写入器最多 5 秒尝试发送剩余指标，限制排空队列的等待时间。
    try:
        from atticus.infra.influx_writer import get_influx_writer

        await get_influx_writer().stop(timeout=5.0)
    except Exception:
        logger.debug("InfluxWriter.stop raised during shutdown (ignored)", exc_info=True)

    # 释放本 Pod 持有的 MCP 校验锁，清理尚未释放的锁。
    # Redis 的锁过期时间还会为进程异常退出提供兜底。
    try:
        from atticus.infra.mcp_verify_lock import release_all_local

        await release_all_local()
    except Exception:
        logger.warning("Failed to release local MCP verify locks on shutdown", exc_info=True)

    if executor is not None:
        executor.shutdown()

    # 关闭已启用的 Langfuse，并尝试发送仍在缓冲区的 trace。
    if is_langfuse_enabled():
        shutdown_langfuse()
        logger.debug("Langfuse shutdown complete")

    # 关闭已经创建的飞书 HTTP 客户端。
    from atticus.tools.feishu_mcp.tools import _client

    if _client:
        await _client.close()

    # 关闭 LangGraph 保存执行状态时使用的 MongoDB 客户端。
    try:
        from atticus.infra.checkpointing import close_checkpointer

        close_checkpointer()
    except Exception:
        logger.debug("Failed to close checkpointer", exc_info=True)

    # 关闭已建立的 MCP 客户端会话。
    try:
        from atticus.tools.mcp_client import close_all_mcp_sessions

        await close_all_mcp_sessions()
        logger.debug("MCP client sessions closed")
    except Exception as e:
        logger.error(f"Error closing MCP sessions: {e}")


# 应用工厂。普通 def 函数被调用时会立即执行，登记生命周期和请求回调。
def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    app = FastAPI(
        title=dynamic_settings.app_name,
        description="Multi-Agent System for Online Debugging and Analysis",
        version="0.1.0",
        lifespan=lifespan,  # 传入函数对象，由框架在应用启动和关闭时驱动
    )

    # 注册 CORS 中间件，用于处理浏览器跨域请求和预检请求。
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # 装饰器在 create_app() 执行时登记下面的函数。每次 HTTP 请求到达这一层时，
    # Starlette 才传入 request 和 call_next，并 await 这个 async 函数。
    # 后注册的中间件位于外层，所以 Trace 在 CORS 之前处理进入应用的请求。
    @app.middleware("http")
    async def trace_id_middleware(request: Request, call_next):
        """Extract or generate trace_id for each request (similar to Java MDC)."""
        # 优先使用请求头里的 Trace ID，取不到时生成一个新 ID。
        headers_dict = dict(request.headers)
        trace_id = extract_trace_id_from_headers(headers_dict) or generate_trace_id()

        # 写入当前执行上下文，便于下游日志记录同一个 ID，类似 Java 的 MDC.put。
        # token 记录写入前的状态，供 finally 恢复。
        token = set_trace_id(trace_id)
        try:
            # 交给后续中间件和路由处理，等到下游交回响应对象再继续。
            response = await call_next(request)
            # 响应头带回 Trace ID，方便客户端用它查找对应的服务日志。
            response.headers["X-Trace-Id"] = trace_id
            return response
        finally:
            # 返回响应或下游抛异常时都恢复上下文原值。
            clear_trace_id(token)

    # 注册参数校验错误回调，收到该异常时会整理最多三条错误。
    # HTTP 状态按项目约定返回 200，调用方使用 status.code 判断业务结果。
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

    # 注册未处理异常的兜底回调，负责记录异常并返回内部错误的业务码。
    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled exception: %s", exc)
        detail = str(exc) if str(exc) else "服务器内部错误"
        status = StatusInfo.error(detail, BizCode.INTERNAL_ERROR).model_dump()
        status["serverResponseTime"] = int(time.time() * 1000)
        body = {"status": status, "body": None}
        return JSONResponse(status_code=200, content=body)

    # 按顺序把各业务路由接入应用。Agent 配置路由放在通用 Agent 路由前面，
    # 让 /atticus/agent/config/* 优先匹配。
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

    # 从当前文件向上找到项目根目录，目录存在时在 /frontend 提供静态文件。
    frontend_dir = Path(__file__).resolve().parents[2] / "frontend"
    if frontend_dir.exists():
        app.mount("/frontend", StaticFiles(directory=frontend_dir), name="frontend")

    from atticus.executor.config import get_executor

    executor = get_executor()
    # YJob 启用时挂载执行器路由，后台服务随后由 lifespan 启动。
    if executor is not None:
        executor.mount(app)

    return app


# 模块导入时调用应用工厂，把返回的实例绑定到 Uvicorn 要读取的 app。
app = create_app()

# 直接运行本模块时走下面的 Uvicorn 入口。从 server.py 启动时由 server.py
# 调用 Uvicorn，随后本模块以 atticus.main 的名字被加载。
if __name__ == "__main__":
    import uvicorn

    # log_config=None 让 Uvicorn 沿用上面配置好的日志。
    uvicorn.run(
        "atticus.main:app",
        host=dynamic_settings.host,
        port=dynamic_settings.port,
        log_config=None,
    )
