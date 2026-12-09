---
type: tech-doc
summary: 工具执行管线与大结果 offload：ToolDef→LangChain 投影、/large_tool_results/ 经 CompositeBackend 路由到磁盘绕开 checkpoint 16MB 限制、batch_tool 把 N 次调用压成一次并三阶段并发重试
sources:
- src/atticus/tools/base.py#ToolDef
- src/atticus/tools/adapters/langchain.py#to_langchain()
- src/atticus/agents/core/backend.py#create_agent_backend()
- src/atticus/tools/batch_tool/__init__.py#get_batch_tools()
- src/atticus/tools/batch_tool/executor.py#BatchToolExecutor
- src/atticus/tools/batch_tool/executor.py#execute_batch()
- specs/offload-large-tool-results/sketch.md
links:
- tools/client-pattern.md
- tools/code-exec-sandbox.md
hash: 3f88fedc0fe93b358982ad5f57fcc7216c252970d1ab69886662465589dc9a9c
---

# 工具执行管线与大结果 Offload

Atticus 的工具调用面临一个结构性约束：Agent 状态随 checkpoint 序列化进 MongoDB，而 MongoDB 单文档上限 16MB。大体量工具结果（批量校验上百项、拉多主机指标、分页 API 全量拉取）若直接进 Agent 上下文/state，会撑爆 checkpoint 并污染 LLM 上下文窗口。本页说明工具如何被 Agent 调用、结果如何 offload 到磁盘、以及 `batch_tool` 如何把"调一个工具 N 次"压成一次调用。理解这条管线才能正确处理大结果，避免重新引入 checkpoint 膨胀。

## Scope

覆盖三件相互咬合的事：ToolDef → LangChain 工具的统一抽象（`tools/base.py`、`tools/adapters/langchain.py`）、大结果落盘的 CompositeBackend 路由（`agents/core/backend.py` + `/large_tool_results/` 虚拟路径）、批量分发器 `batch_tool`（`tools/batch_tool/`）。单个集成如何访问外部 API 见 [[tools/client-pattern.md]]；本地 Python 执行见 [[tools/code-exec-sandbox.md]]。

## 工具抽象与 Agent 契约

`ToolDef`（`tools/base.py`）是框架无关的工具定义：`name`/`description`/`parameters`(pydantic)/`handler`(async)，再加几个对管线重要的 hint 字段——`concurrency_hint`（告诉模型该工具是否可并行）、`requires_confirmation` + `confirmation_message`（执行前是否需用户确认）、`max_result_size`（默认 50_000 字符，超出截断）。`to_langchain()` 把它投影成 LangChain `StructuredTool`；已经是 `StructuredTool` 的直接透传。

MCP 工具的结果会被 `_prettify_result` 处理：剥掉 `## Original Response\n` 前缀并对 JSON 做 pretty-print，使 LLM 看到的输出干净一致。

## 大结果 Offload：虚拟路径 + CompositeBackend 路由

核心机制是把 `/large_tool_results/` 这个虚拟路径前缀从 Agent state 路由到本地磁盘，从而让大结果**不进 checkpoint**。

`agents/core/backend.py::create_agent_backend` 作为 `create_deep_agent(backend=...)` 的 factory，构造一个 `CompositeBackend`：

- `/large_tool_results/` → `FilesystemBackend(root_dir=session_dir, virtual_mode=True)`，落本地磁盘；
- 其余路径 → `StateBackend`（随 checkpoint 进 MongoDB）。

关键行为差异：`FilesystemBackend.write()` 返回 `files_update=None`，**不更新 `state["files"]`**，所以这部分内容不被序列化进 checkpoint。`session_dir` 按 `thread_id` 分子目录（`{artifacts_dir}/{thread_id}/`），天然隔离并发 session 与多线程文件冲突；session 完成后在 `finally` 块同步 `cleanup_session_artifacts()` 删整个子目录（三层兜底：主动 rmtree → K8s emptyDir 随 Pod 清除 → OS /tmp 清理）。

虚拟路径与磁盘路径的映射：Agent 看到的 `/large_tool_results/<rel>` 对应磁盘 `{session_dir}/<rel>`（`FilesystemBackend` 剥前缀后落在 `session_dir` 下）。`code_exec` 的 `CODE_EXEC_WORKDIR`、`batch_tool` 的 `session_dir` 指向同一目录，因此落盘的 NDJSON 可被 `read_file`/`grep`/`code_exec` 跨工具消费。

## batch_tool：把 N 次调用压成一次

`batch_tool_call`（`tools/batch_tool/`）在一个 Agent turn 内执行多个工具调用，把全部结果写成 NDJSON 落到 `/large_tool_results/`，**只回给 LLM 一段 summary + 文件路径 + 头部 sample**。这同时解决上下文膨胀和"调同一工具上百次"的 turn 浪费。它分发的工具来自传入的 whitelist（`allowed_tools`，通常是 MCP 工具），未授权工具名直接拒。

两种模式：

- **EXPLICIT**：直接给 `calls=[{tool, args}, ...]`。
- **TEMPLATED**：给 `tool` + `from_file`（已有 NDJSON）+ `args_template`，executor 逐行读 `from_file` 渲染出每行一个调用。适合行数据已落在前一次 `batch_tool_call` 产出的文件里，避免在输出里枚举上百个 arg dict。模板语法 `${field}`、`${a.b.c}` 走嵌套、还有 `split/before/after/default` 过滤器；**经 `result_path` 展开的行被包成 `{batch_idx, tool, args, status, item:{...}}`，业务字段要写 `${item.foo}` 而非 `${foo}`**。

`result_path` 用于拍平分页 wrapper：在每个结果上走点路径，若值是 list 则每个元素成一行（`item` 字段），省掉一轮 `code_exec` 解包。路径未命中或解析到空 list 时，executor 不是简单报错，而是回扫结果里所有 list-like 路径并按长度降序提示，让 LLM 一次纠正而非反复试探。

### 三阶段执行与重试

`concurrent` 模式（默认）执行有三阶段（`executor.py`，`_CONCURRENCY_LIMIT=5` 信号量限并发）：

1. **Phase 1**：并发执行，每调用 `_PHASE1_TIMEOUT=30s` 超时；
2. **Phase 2**：对失败项并发重试，最多 `_MAX_RETRIES=2` 轮，退避 `_RETRY_BACKOFF=(1s, 3s)`；
3. **Phase 3**：仍失败的逐个串行执行（`_PHASE3_TIMEOUT=60s`），应对限流类场景。

`sequential` 模式则全程逐个执行（每项内部仍带重试），用于禁止并发的分页 API。批量上限 `_MAX_BATCH_SIZE=500`，整批硬上限 `_BATCH_TOTAL_TIMEOUT=600s`。

## Do-not-break

- **大结果必须走 `/large_tool_results/` 前缀**才会被路由到磁盘。把大结果写到别的虚拟路径会回落 `StateBackend`、重新进 checkpoint，触发 `DocumentTooLarge`。`batch_tool` 的 `output_file`/`from_file` 强制以该前缀开头。
- `FilesystemBackend.write()` 返回 `files_update=None` 是"不进 state"的关键不变量；改动 backend 路由时不要让大结果路径回到 `StateBackend`。
- session 目录按 `thread_id` 隔离。Chat 是多轮共享同一 `thread_id`，每轮处理完 `finally` 即清理当轮 artifacts——下一轮若需要会重新拉取（eviction 已把 ToolMessage 换成 preview）。不要假设跨轮 artifacts 持久存在。
- `batch_tool` 只能分发 whitelist 内的工具；扩大分发范围等于扩大 Agent 在单 turn 内可触发的副作用面，写操作工具尤其要谨慎纳入。
