---
type: tech-doc
summary: Langfuse trace 缝合：跨 agent.run() 共享 trace_id + root span 回填 + trace_name_scope 防覆盖，OTel detach 良性噪声过滤，媒体上传默认关闭
sources:
- src/atticus/infra/observability.py#get_langfuse_callback()
- src/atticus/infra/observability.py#trace_name_scope()
- src/atticus/infra/observability.py#create_langfuse_trace_id()
- src/atticus/infra/observability.py#_OtelDetachErrorFilter
links: []
hash: d00ec32ff7cf031d9a2cc95ba085af417360dcafa7c1d1f1e7a0a6bcfda431df
---
Langfuse 可观测性接入中两个非显然的约束：如何把多次 `agent.run()` 缝合进同一条 trace，以及为什么要过滤一条 OTel 报错。普通的 callback 用法（`get_langfuse_callback` / `get_langfuse_config`）从代码直读即可，本页只沉淀容易出错的部分。

## 优雅降级是默认契约

Langfuse 未启用 / 未装包 / 初始化失败时，所有入口（`get_langfuse_callback`、`get_langfuse_config`、`trace_name_scope`、`observe_async`）都返回 `None` 或 no-op，调用方可以无条件使用。`is_langfuse_enabled` 要求 `langfuse_enabled` + secret_key + public_key 三者齐全。

## 跨 await 边界缝合同一条 trace

默认每个 `CallbackHandler` 实例一条 trace。当一次业务流程要跨多个 `agent.run()`（典型：巡检主 coordinator + `FastTaskAgent` 摘要生成器）并希望它们落在同一条 Langfuse trace 上时，用三件套：

1. `create_langfuse_trace_id()` 先生成一个 32 字符 hex trace_id，失败返回 `None`（调用方透传 None 退回默认"一 handler 一 trace"）。
2. 把该 id 作为 `langfuse_trace_id` 传给后续每次 `get_langfuse_callback` / `get_langfuse_config`，observation 会追加到这条已有 trace 而不是新建。
3. 传 `out` 可变 dict 给第一个 callback：第一条 root observation 创建后会回填 `root_span_id` / `trace_id`，后续 run 用 `parent_span_id` 挂到第一个 run 的 root 下，UI 才显示正确的父子层级（实现见 `_build_root_capturing_handler_cls`）。

## trace name 会被"最后一个 run"覆盖

当多次 run 共享一个 trace_id 时，Langfuse UI 从**最近创建的** root-level observation 推导 trace name，于是最后一个 `agent.run()` 会"赢"，trace 被错标。解法是在第一个 run 之前进入 `trace_name_scope(name)`，它用 `propagate_attributes` 把稳定的 `langfuse.trace.name` 钉在 OTel context 上，所有下游 span 继承。

## OTel "Failed to detach context" 是良性噪声

Langfuse v4（OTel-backed）+ LangGraph 异步执行 + Python `contextvars` 的已知交互：span 在与 attach 时不同的 contextvars context 里结束，detach token 重置失败，OTel 把它记成 ERROR。trace 数据本身导出正常。`_install_otel_detach_filter` 幂等地只过滤这一条消息（其余 `opentelemetry.context` 日志放行）。看到这条 ERROR 不要当成 trace 丢失去排查。

## 媒体上传默认关闭

初始化时若未显式设置，会把 `LANGFUSE_MEDIA_UPLOAD_ENABLED` 置为 `false`，避免自托管 Langfuse 的对象存储在 pod 不可达时报 "Cannot assign requested address"。核心 trace 数据不受影响，仅跳过多模态媒体附件。
