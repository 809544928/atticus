# Code Explore Hint — Atticus Backend

Atticus 是一个面向线上排障与分析的多 Agent 系统（FastAPI + LangChain/LangGraph，
LLM 走 Azure OpenAI / Anthropic，存储 MongoDB + Redis，可观测性 Langfuse）。

沉淀目标：把"读单个文件或临时搜索拿不到"的知识固化成 page —— Agent 编排方式、
turn/事件循环机制、工具执行管线、路由决策、跨模块协议、状态机、外部 skill 校验、
巡检（inspection）与质量风险（quality risk）的业务规则。

通用注意点：

- 优先沉淀架构约束、状态机、跨层调用链、异步写回、降级/重试、幂等与并发边界。
- 跳过逐函数解释、CRUD、参数翻译、`__init__.py`、纯 pydantic schema 字段罗列。
- 一个模块通常产出少量高价值 page，而不是每个文件一篇。

## 模块：agents

路径：`src/atticus/agents/**`

系统核心。覆盖：

- `orchestration.py`、`core/coordinator_base.py`、`core/base_agent.py`：Agent 编排与协调的顶层骨架。
- `routing/`（`chat_router.py`、`static_router.py`）：请求如何路由到不同 Agent。
- `subagents/`：各专用 subagent（apm、code_analysis、execution、explore、general_purpose 等）的职责边界与触发条件。
- `core/harness_tools.py`：harness 层暴露给 Agent 的工具。
- `prompt_template/`、`adapters/`、`internal/`、`external_skills/`、`endpoints/`：提示词组织、模型适配、外部 skill 接入。

重点说清：一次对话/任务从入口到 Agent 选择、子 Agent 派发、工具调用回收的整体 turn 机制；
Agent 之间如何传递上下文与结果。

## 模块：executor

路径：`src/atticus/executor/**`

事件驱动的异步执行层。`event_loop.py` + `handlers/` 是各类后台任务（巡检、突发巡检、
自动采纳、质量风险、langfuse trace 采集与恢复、mongo 执行）的处理器。

重点说清：事件循环如何调度 handler、handler 的触发条件与幂等/重试约束、与 services 层的边界。

## 模块：services

路径：`src/atticus/services/**`

业务逻辑层。高价值区域：

- 外部 skill 体系：`external_skill_service.py`、`external_skill_validator.py`、
  `external_skill_llm_validator.py`、`external_skill_verify_service.py`、`external_skill_diff.py`
  —— 校验链路、LLM 异步校验、diff 与验证语义。
- 巡检体系：`inspection_service.py`、`inspection_auto_adoption.py`、
  `inspection_adoption_reminder.py`、`inspection_notify.py`、`inspection_model_options.py`
  —— 巡检生命周期、trial vs prod 自动采纳规则、采纳提醒。
- 告警：`alert_analysis_service.py`、`alert_analysis_model_routing.py`、`alert_verification/`。
- 质量风险与 Langfuse 指标：`quality_risk_service.py`、`quality_risk_scan.py`、
  `langfuse_metrics_service.py`、`langfuse_quality_read_service.py`、`langfuse_trace_collector.py`。

重点说清：每条链路的业务规则、状态流转、跨服务协议，而非逐方法签名。

## 模块：tools

路径：`src/atticus/tools/**`

~18 个外部系统集成（alert_api、apm、grafana、gitlab、phabricator、logs、profiling、
topology、code_exec、custom_metrics、feishu_mcp、langfuse_query、batch_tool、report、
time_range、web_search、adapters）。

重点：沉淀**工具执行管线的通用模式**（dedicated client class + 连接池 + 重试 + TTL 缓存 +
singleton factory，见 `phabricator/client.py`、`alert_api/client.py`），以及每个工具与 Agent
的契约（输入/输出语义、何时被调用、大结果 offload 机制）。不要为每个工具的每个函数生成 page；
按工具或按管线主题聚合。`code_exec` 的沙箱与校验约束值得单独成页。

## 模块：api

路径：`src/atticus/api/**`

FastAPI 路由层（agent、agent_ops、chat、inspection、alert_analysis、quality_risk、
reports、sop、dashboard、biz）。

重点：只沉淀承载关键业务流程的 API 流程（controller → service → model → 异步任务的整体行为），
跳过简单的读写端点。

## 模块：models / business / infra

路径：`src/atticus/models/**`、`src/atticus/business/**`、`src/atticus/infra/**`

- models：只在 schema 承载状态机、状态枚举语义或跨模块契约时成页；普通字段定义跳过。
- business：`custom_agent.py`、`datasource_service.py`、`parsers.py`、`config.py` —— 业务侧 Agent 配置与数据源装配。
- infra：配置、可观测性、metrics 装配中的非显然约束。
