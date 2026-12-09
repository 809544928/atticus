---
type: tech-doc
summary: Executor 后台 job 的调度分发模型：YJob worker 线程通过 run_on_main_loop 复用 uvicorn 主 event loop，handler 注册链路与各类单飞/并发/跨Pod幂等约束
sources:
- src/atticus/executor/event_loop.py
- src/atticus/executor/event_loop.py#run_on_main_loop()
- src/atticus/executor/event_loop.py#set_main_loop()
- src/atticus/executor/config.py
- src/atticus/executor/config.py#get_executor()
- src/atticus/executor/handlers/__init__.py
- src/atticus/infra/yjob_client.py#INSPECTION_JOB_CLASS_NAME
links:
- executor/inspection-auto-adoption.md
- executor/inspection-run.md
- executor/langfuse-trace-collect.md
- executor/mongo-execution.md
- executor/trace-recovery.md
hash: 2c4a5d6bcd5ee8dccd43d627bda4182cebc9b4bb45195bbe0ac4ec57b9bc8b77
---

# Executor 事件分发模型

Executor 是后台 job 的执行层：YJob 调度中心（外部进程）按 cron 或事件触发，调用注册在 `YJobExecutor` 上的 handler。本页说明从调度到 handler 执行的分发链路与线程边界，单个 job 的业务语义见各 handler 页。

## Scope

覆盖 `atticus.executor` 包内的调度入口、handler 注册、以及 YJob worker 线程与主 event loop 的协作。不覆盖 YJob Admin 侧的 Bean 注册与 cron 配置（外部职责），也不覆盖各 handler 的业务规则。

## Invariants / Do-not-break

- handler 是注册在 `YJobExecutor.handler(<class_name>)` 上的**同步**回调，运行在 YJob 的 worker 线程池里，不是 asyncio 协程。所有异步工作（Mongo、Redis、httpx、Agent 运行）必须通过 `run_on_main_loop(coro)` 提交回主 loop 执行，不能在 worker 线程里自建 event loop。
- 每个 handler 进入时必须先调用 `reset_thread_mongo()`，再提交异步协程。Mongo 客户端按线程缓存，worker 线程复用会绑定到已关闭的 loop，导致 `Future attached to a different loop`。
- `class_name` 是 Atticus 与 YJob Admin 之间的契约。常量集中在 `infra/yjob_client.py`（`INSPECTION_JOB_CLASS_NAME` 等）和各 handler 模块顶部（如 `com.atticus.quality_risk.QualityRiskScanJob`）。改名会使 Admin 侧已注册的 Bean 失配，job 不再被路由。

## 线程边界与主 loop 复用

`event_loop.py` 解决的根本问题：YJob handler 跑在线程池，而 Atticus 的异步客户端（Redis、httpx 等）在应用启动时绑定到 uvicorn 主 loop。若 handler 自建临时 loop，这些客户端持有的 future 会附着到错误的 loop 上抛错。

机制：

- 应用启动时 `main.py` 调用 `set_main_loop(asyncio.get_running_loop())`，把 uvicorn 主 loop 存入模块级全局 `_main_loop`。
- handler 用 `run_on_main_loop(coro)` 把协程 `asyncio.run_coroutine_threadsafe` 提交到主 loop，并**阻塞 worker 线程**直到 `future.result()` 返回（异常原样 re-raise）。
- 若 `_main_loop` 为 None 或已关闭（如 executor 在 uvicorn 之外独立起进程而未注册 loop），`run_on_main_loop` 直接抛 `RuntimeError`。

因此 worker 线程是"提交并等待"模型：YJob 看到的执行时长 = 协程在主 loop 上的真实耗时，handler 内的并发控制（如巡检并发槽）本质是在限制同时占用主 loop 的协程数。

## 注册链路

`get_executor()`（`config.py`）是 executor 的 singleton 工厂：

1. 缺失 `yjob_executor` 依赖或未配置 `scheduler_url` 时返回 `None`，executor 静默禁用——本地开发 / 无 YJob 环境下后台 job 不会注册也不会触发。
2. 否则构造 `YJobExecutor(app_name, scheduler_url, port)`，并调用 `handlers.register_all(executor)` 注册全部 handler。
3. 配置走"环境变量优先，回填 `get_yjob_config()`"；`ENV_TAG` 未设置时从 `ENV` 同步，让 YJobExecutor 据此判定 dev_mode。

`register_all` 逐个调用各 handler 模块的 `register(executor)`，每个 `register` 内部用装饰器把同步回调绑定到对应 `class_name`。`get_executor()` 在 `main.py` 多处被调用，但 singleton 保证只构造一次。

## 单飞与幂等约束的两种实现

handler 自身不假设串行——YJob 可能在上一次未完成时再次触发，或多 Pod 同时收到。各 handler 据此自带保护：

- **进程内单飞**：`quality_risk` 和 `langfuse_trace_collect` 用模块级 `threading.Lock + _running` 布尔，前一次在跑就跳过本次（同进程内）。
- **并发槽**：巡检用 `threading.Condition` 维护 `_inspection_running` 计数，上限来自 `dynamic_settings.inspection_max_concurrent`（默认 10），等待超时 600s 则放弃本次。
- **跨 Pod 抢占**：[[executor/trace-recovery.md]] 用 Redis `SET NX EX` claim key 保证同一 trace 只被一个 Pod 恢复。

写回侧的幂等不在 executor 层保证，由下游决定（如 langfuse 采集靠 `measurement+tags+timestamp` replace，见 [[executor/langfuse-trace-collect.md]]）。

各 job 的触发条件与业务语义：[[executor/inspection-run.md]]、[[executor/inspection-auto-adoption.md]]、[[executor/trace-recovery.md]]、[[executor/langfuse-trace-collect.md]]、[[executor/mongo-execution.md]]。
