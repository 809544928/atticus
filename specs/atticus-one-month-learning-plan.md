# Atticus 一个月学习计划（30 天 · 从跑通到能改）

> 目标：用 30 天、约 80–90 小时，完整建立 Atticus 的心智模型，做到「能跑、能讲、能改、能定位跨层问题」。
>
> 适用对象：已具备 Python / FastAPI / Vue 基础，但没有深度接触过多 Agent 编排、LangGraph、异步任务队列与可观测性体系的工程师。
>
> 当前项目规模（用于校准节奏）：
>
> | 范围 | 规模 |
> | --- | --- |
> | 后端 Python | 290 个文件，约 72,300 行 |
> | 前端 TS/TSX/Vue | 113 个文件，约 49,500 行 |
> | 测试 | 140 个 Python 测试文件 |
> | Wiki 架构文档 | 约 40 篇，约 2,000 行 |
>
> 结论：**不可能逐行读完**。正确策略是「先主干、后枝叶；先链路、后模块；先契约、后实现」。本计划的核心是每天围绕一条真实调用链阅读代码，而不是按目录平铺。

---

## 0. 使用方式

### 0.1 三条学习主线

1. **主链路（必须吃透）**
   `HTTP 请求 → FastAPI 路由 → 异步任务池 → 路由选择 Agent → 工具/子 Agent → 流式事件 → Mongo 落库 → 前端轮询展示`
2. **业务链路（按需吃透）**
   告警分析、巡检、质量风险、工单、评测、外部 Skill。
3. **支撑链路（理解边界即可）**
   配置三级回退、Mongo/Redis、Langfuse、YJob、MCP、OSS、InfluxDB。

### 0.2 每天固定节奏（工作日 2–2.5h，周末 4–6h）

| 时间段 | 内容 | 产出 |
| --- | --- | --- |
| 25 min | 读当日 wiki / README / spec，先建立问题 | 3–5 个问题 |
| 70–90 min | 按计划走读代码，只追一条调用链 | 调用链笔记 |
| 30–45 min | 动手实验：跑测试、打日志、写脚本、画图 | 可验证证据 |
| 15 min | 写 learning log：今天改变了哪个认知 | 5–10 行 |

### 0.3 每个文件只回答 5 个问题

读任何核心文件时，不要从第一行读到最后一行，先回答：

1. **谁调用它？**（上游入口）
2. **输入是什么？**（参数、上下文、状态）
3. **输出/副作用是什么？**（返回值、DB、Redis、HTTP、文件、事件）
4. **失败模式是什么？**（异常、超时、空值、降级、重试）
5. **有哪些不变量？**（顺序、幂等、并发、配对调用）

### 0.4 三遍阅读法

- **第一遍（30 分钟）**：只看模块 docstring、类名、公开方法签名、`__init__.py` 导出，画出模块边界。
- **第二遍（60 分钟）**：跟踪一个具体请求/任务，从入口走到出口，记录每次跨层调用。
- **第三遍（30 分钟）**：做一个小改动或写一个测试，用运行结果验证理解。

### 0.5 笔记模板（建议每天一份）

```markdown
## Day N — 主题

### 今日链路
入口：... → ... → 出口：...

### 关键文件
- path:line — 作用

### 3 个不变量
1. ...
2. ...
3. ...

### 1 个疑问
...

### 动手证据
命令 / 输出 / 图 / 测试结果
```

### 0.6 约定

- 长期设计文档统一放 `specs/`，本文件即位于该目录。
- 不要提交代码；所有练习改动只留在本地，必要时用临时分支或 `/tmp`。
- 不要打印 `.env` 中的任何 secret；验证配置时只打印布尔值、长度或脱敏值。
- 本项目以 Python 为主，代码注释遵循现有 docstring 风格；若未来改动 Java 侧代码，再遵循 `AGENTS.md` 的 JavaDoc 要求。

---

## 1. 项目画像：Atticus 到底是什么

### 1.1 一句话定位

Atticus 是一个面向**线上排障与分析**的多 Agent 系统：它把告警、日志、APM、拓扑、代码、GitLab、飞书、Langfuse 等外部系统封装成工具，由协调器 Agent 根据任务类型选择子 Agent 和工具，异步执行并通过流式事件把过程与结论返回给前端。

### 1.2 技术栈

| 层 | 技术 |
| --- | --- |
| 后端框架 | Python 3.11+、FastAPI、Pydantic |
| Agent 编排 | LangChain、LangGraph、DeepAgents |
| LLM | Azure OpenAI、Anthropic Claude |
| 存储 | MongoDB（业务数据、request_logs、checkpoint 辅助）、Redis（流式事件、锁、缓存） |
| 可观测性 | Langfuse、OpenTelemetry、InfluxDB |
| 后台任务 | YJob（同步 worker + 主事件循环桥接） |
| 外部集成 | SLS、APM/Rhino、Grafana、GitLab、Phabricator、飞书、OSS、Topology、ai-hub |
| 前端 | Vue 3、Ant Design Vue、`@yqg/max` |
| 包管理 | 后端 `uv`，前端 `pnpm` |

### 1.3 仓库地图

| 路径 | 职责 | 学习优先级 |
| --- | --- | --- |
| `src/atticus/main.py` | FastAPI 应用入口、lifespan、中间件、路由注册 | P0 |
| `src/atticus/agents/` | Agent 抽象、协调器、子 Agent、路由、Prompt、外部 Skill | P0 |
| `src/atticus/api/` | HTTP 入口：chat、agent、alert、inspection、quality_risk、ticket、eval 等 | P0 |
| `src/atticus/services/` | 业务规则：告警、巡检、质量风险、Skill、工单、Langfuse 指标 | P1 |
| `src/atticus/executor/` | YJob 事件循环与各类后台 handler | P1 |
| `src/atticus/tools/` | 18 类外部系统工具与通用 client 模式 | P0 |
| `src/atticus/infra/` | 配置、DB、Redis、LLM、任务池、trace、锁、存储 | P0 |
| `src/atticus/models/` | Pydantic / Mongo 模型与跨模块契约 | P1 |
| `src/atticus/business/` | `agent_config` → DeepAgents subagent 的装配 | P2 |
| `src/atticus/mcp_server/` | 以 MCP 形式暴露 APM/飞书/GitLab/日志/Phabricator 工具 | P2 |
| `frontend/src/` | Vue 3 管理台与对话界面 | P1 |
| `tests/` | 140 个测试文件，按模块组织 | P1 |
| `wiki/` | 架构 wiki，按模块组织 | P0 |
| `specs/` | 各特性的 SDD 文档（sketch/spec/plan） | P2 |
| `docs/superpowers/` | 补充文档 | P3 |

### 1.4 后端分层

```mermaid
flowchart TD
    A[agents<br/>编排与 Agent] --> B[api<br/>HTTP 入口]
    B --> C[services<br/>业务规则]
    C --> D[executor<br/>后台任务]
    C --> E[tools<br/>外部系统]
    D --> E
    A --> E
    E --> F[models / business / infra<br/>横切支撑]
```

实际依赖并不严格单向：`api` 会直接调 `agents` 与 `services`，`agents` 会直接调 `tools` 与 `infra`。理解时以**调用链**为准，不要死记分层箭头。

### 1.5 核心模块职责速查

| 模块 | 入口 / 核心文件 | 职责 | 关键依赖 | 学习要点 |
| --- | --- | --- | --- | --- |
| `agents` | `core/base_agent.py`、`core/coordinator_base.py`、`routing/` | Agent 执行、路由、工具/子 Agent/Prompt 装配 | tools、infra、prompt_template | 生命周期、流式过滤、装配缓存 |
| `api` | `main.py`、`api/chat/`、`api/agent/`、`api/alert_analysis/` | HTTP 契约、鉴权、异步任务提交 | agents、services、infra | 同步/异步边界、错误契约 |
| `services` | `alert_analysis_service.py`、`inspection_service.py`、`quality_risk_*` | 业务规则、状态机、扫描/校验 | tools、models、infra | 幂等、状态流转、外部依赖 |
| `executor` | `event_loop.py`、`handlers/` | YJob job → async handler 的桥接 | services、infra | 线程/loop、单飞、重试 |
| `tools` | `base.py`、`adapters/`、各子目录 `client.py` | 外部系统集成与工具契约 | infra | client 模式、超时/缓存、大结果 |
| `infra` | `config.py`、`database.py`、`redis_client.py`、`llm_task_pool.py` | 配置、存储、LLM、任务池、trace、锁 | 无（基础设施） | 三级回退、并发、恢复 |
| `models` | `*_schemas.py`、`mongo_base_model.py` | 请求/响应/状态机/持久化模型 | pydantic | 枚举语义、可空约束、版本兼容 |
| `business` | `config.py`、`custom_agent.py` | `agent_config` → subagent/tool 的装配 | tools、agents | 配置驱动、动态 MCP |
| `mcp_server` | `server.py`、`apm.py`、`logs.py` | 把内部能力以 MCP 暴露 | tools | 协议边界、鉴权、入参 schema |
| `frontend` | `app.ts`、`resources/`、`pages/` | 管理台、对话、配置、报告页面 | 后端 HTTP | 轮询、状态恢复、错误处理 |
| `tests` | `tests/*` | 单元/集成验证 | 全部 | 测试隔离、参数化、故障注入 |

---

## 2. 核心架构与不变量

### 2.1 请求主链路（以 Chat 流式为例；Agent Run 为非流式变体）

```mermaid
sequenceDiagram
    participant FE as 前端
    participant API as FastAPI
    participant LOG as MongoDB request_logs
    participant POOL as LLMTaskPool
    participant R as static_router / chat_router
    participant AG as BaseAgent / CoordinatorBaseAgent
    participant LG as LangGraph / DeepAgents
    participant RD as Redis stream
    participant LF as Langfuse

    FE->>API: POST /atticus/chat/send（流式）
    API->>API: 生成 trace_id / session_id
    API->>API: try_acquire_send_lock（同一 session 串行）
    API->>API: register_trace(enforce_limit=True)
    API->>LOG: 写占位记录（answer 为空）
    API->>POOL: submit(coro, priority)
    API-->>FE: 立即返回 traceId / sessionId
    POOL->>R: 后台执行
    R->>AG: 按 source / agent_type 选择 Agent
    AG->>LF: 关联 trace / span
    AG->>LG: run / stream
    LG->>LG: 工具调用、子 Agent task 派发
    LG-->>AG: 事件流（token、tool、subagent）
    AG->>RD: 写流式事件（双层 token 过滤）
    LG-->>AG: 最终文本
    AG->>LOG: 先写最终 answer
    AG->>RD: 再 mark_done
    AG->>AG: finally: unregister_trace + 清理 session 产物 + 释放 send lock
    FE->>API: 轮询 pendingTrace
    API->>RD: 读事件 / 状态
    API->>LOG: 读最终 answer
    API-->>FE: 渲染过程与结论
```

> **Agent Run 的差异**：`POST /atticus/agent/{agent_name}/run` 复用 trace、任务池、路由与 `agent.run()`，但它是**非流式**的：不写 Redis 流、不 `mark_done`，只在结束时把 answer（或错误文本）写入 `request_logs`，然后 `unregister_trace`。调用方通过 `request_logs` 判断是否完成。

**必须记住的 6 个不变量：**

1. **成功路径上，最终 answer 先落 MongoDB，再向 Redis 发 `mark_done`。** 反序会让前端拿到完成信号却读不到答案。
   - 观察点：`src/atticus/api/chat/chat.py` 的异常分支目前是「先 `mark_done`，再写错误 answer」（约第 404–411 行），与成功路径相反。学习时把它记录为一个**待确认的竞态点**，不要默认它同样安全。
2. **正常处理完成的 trace 必须 `unregister_trace`；崩溃/未完成的 trace 则保留给 recovery 扫描。** 不要简单理解为「所有路径都立即配对注销」：`chat.py` 的 `finally` 只在 `completed=True` 时注销，其余情况依赖心跳超时与 `TraceRecoveryJob`。
3. **子 Agent 的 token 不能混入协调器输出。** `BaseAgent` 用 `_active_tool_count` 与 `_coordinator_llm_runs` 做双层过滤。
4. **工具装配在一次构图周期内缓存。** 避免重复 MCP 握手；但配置变更后必须让缓存失效。
5. **同一 session 的发送通过 send lock 串行化。** 避免同一会话并发写 checkpoint / 历史。
6. **Agent 并发上限由 `register_trace(enforce_limit=True)` 控制。** 拿不到配额要释放 send lock 并返回限流错误。

### 2.2 Agent 三层结构

```mermaid
flowchart LR
    A[BaseAgent<br/>run / stream / context / checkpoint / Langfuse] --> B[CoordinatorBaseAgent<br/>工具 + 子 Agent + Prompt]
    B --> C[create_deep_agent]
    C --> D[DeepAgentsOrchestrator]
    D --> E[LangGraph 执行]
    E --> F[协调器 LLM]
    F -->|task 工具| G[子 Agent]
    G -->|仅最终文本| F
```

关键文件：

- `src/atticus/agents/core/base_agent.py`：统一执行入口、流式事件、trace、上下文。
- `src/atticus/agents/core/coordinator_base.py`：装配业务工具、子 Agent、提示词；缓存工具集合。
- `src/atticus/agents/core/base.py`：`SubagentDef` 等抽象契约。
- `src/atticus/agents/orchestration.py`：`OrchestratorProtocol`。
- `src/atticus/agents/adapters/deepagents.py`：DeepAgents 适配器。

**重要认知：** `CoordinatorAgent` 当前只装配一个 `explore` 子 Agent，并把业务工具列表传入（见 `agents/endpoints/coordinator_agent.py` 的 `_build_subagents`）。不同 endpoint 的子 Agent 组合可能不同。子 Agent 通过 `task` 工具单向接收任务，只把最终文本回传，不与协调器共享完整消息历史。

### 2.3 Agent 路由规则

入口：`src/atticus/agents/routing/static_router.py`、`chat_router.py`。

决策顺序（以 `static_router.py` 当前实现为准）：

1. **source-driven 优先**：`source` 命中映射表时直接返回专用 Agent；当前映射主要是 `experiment_harness → ExperimentHarnessAgent`。
2. 否则按 `agent_name` 查 `agent_config`：
   - 查不到配置：`agent_name` 命中 `langfuse-analyst` 名称时返回 `LangfuseAnalystAgent`，否则回退 `CoordinatorAgent`。
   - 查到配置：读 `agent_type`（缺省按 `custom` 处理）：
     - `custom` → `CustomDebugAgent`
     - `langfuse-analyst` → `LangfuseAnalystAgent`
     - 其他 → `CoordinatorAgent`
3. `ChatAgent` 只通过 `chat_router` / `/atticus/chat/open-send` 暴露，不读 `agent_type`、不分发到其他 endpoint。

可用 endpoint：

- `CoordinatorAgent`
- `CustomDebugAgent`
- `ChatAgent`
- `LangfuseAnalystAgent`
- `ExperimentHarnessAgent`

### 2.4 后台任务链路

```mermaid
flowchart TD
    Y[YJob 同步 worker 线程] --> E[executor/event_loop.py]
    E -->|run_on_main_loop| L[主 asyncio loop]
    L --> H[handler]
    H --> R[reset_thread_mongo]
    R --> S[services]
    S --> T[tools / DB / Redis]
```

**必须记住：** YJob worker 是同步线程，所有 async 任务必须通过 `run_on_main_loop(coro)` 桥接到主 loop；handler 进入后先 `reset_thread_mongo()`，避免线程间复用错误的 Mongo 客户端/会话。

主要 handler：

- 巡检：`inspection_handler.py`、`inspection_burst_handler.py`
- 自动采纳 / 冻结提醒：`inspection_auto_adoption_handler.py`、`inspection_adoption_reminder_handler.py`
- 告警反馈提醒：`alert_feedback_reminder_handler.py`
- Langfuse：`langfuse_trace_collect_handler.py`、`langfuse_trace_cleanup_handler.py`
- trace 恢复：`trace_recovery_handler.py`
- Mongo 写执行：`mongo_execution_handler.py`
- 质量风险：`quality_risk_handler.py`
- 其他：`verify_tick_handler.py`、`lifesaver_record_sync_handler.py`

### 2.5 配置三级回退

```text
Config Center（远端）
      ↓ 缺失时
环境变量
      ↓ 缺失时
代码默认值（config_definitions.py）
```

- 本地模式：`USE_DOTENV=1` 或 `--local`。
- 本地模式只读 `.env` + 环境变量，不连 Config Center。
- 关键文件：`src/atticus/infra/config.py`、`config_definitions.py`。

### 2.6 工具执行管线

```mermaid
flowchart LR
    A[ToolDef<br/>名称/描述/入参/实现] --> B[to_langchain 适配]
    B --> C[LangChain Tool]
    C --> D[Agent 调用]
    D --> E[client.py<br/>httpx 连接池 + 重试 + TTL 缓存]
    E --> F[外部系统]
    D --> G[大结果 offload]
    G --> H[/large_tool_results/ FilesystemBackend]
```

统一外部 API 模式：

- `client.py`：`httpx` 连接池 + 重试 + TTL 缓存 + 单例工厂。
- `tools.py`：LangChain 工具封装，输入/输出面向 Agent。
- 大结果不写进 LangGraph checkpoint，落到 `/large_tool_results/`，按 session/thread 隔离并清理。

### 2.7 架构评估：优点、风险与待验证问题

**做得好的地方**

1. **统一 Agent 骨架**：`BaseAgent` 把上下文、Langfuse、checkpoint、流式事件收敛到一处，新增 Agent 的成本可控。
2. **编排与实现解耦**：`OrchestratorProtocol` + `DeepAgentsOrchestrator` 让底层图引擎可替换。
3. **工具元数据 SSOT**：`ToolSourceMeta` 同时驱动工具实例与 Prompt 描述，降低「Prompt 说有、实际没有」的漂移。
4. **异步契约清晰**：立即返回 traceId，后台执行，前端轮询；故障恢复有 trace 心跳与 recovery job 兜底。
5. **大结果 offload**：避免 LangGraph checkpoint 被大文档撑爆，是按实际踩坑演进出的设计。
6. **业务域边界清楚**：告警、巡检、质量风险、工单、Skill 各自有 service/store/handler，wiki 与 specs 可追溯。
7. **外部集成模式统一**：client 层统一连接池、重试、缓存、单例，降低新增集成的认知成本。

**主要复杂度与风险**

| 风险点 | 说明 | 学习时重点验证 |
| --- | --- | --- |
| `chat.py` 分支膨胀 | 同步/流式/blocked/实验 harness 多分支集中在一个文件 | 各分支的写入顺序与 trace 清理是否一致 |
| 异常路径顺序 | 成功路径 answer → mark_done；异常路径当前相反 | 是否存在前端先 done 后读答案的窗口 |
| 同步/异步桥接 | worker 线程 `future.result()` 阻塞，主 loop 承担所有 async 任务 | 长任务是否可能拖慢主 loop |
| 工具缓存 | 一次构图周期缓存，配置/MCP 变化后需失效 | 缓存 key 是否覆盖租户/agent/config 版本 |
| 多 Pod 幂等 | 巡检、自动采纳、trace 恢复依赖锁与单飞 | 锁过期、重复投递、补偿逻辑 |
| 轮询模型 | 实现简单，但有延迟与无效请求 | 长任务超时、页面切换、网络抖动 |
| 大数据统计 | `stats_store.py` 体量大，聚合查询多 | 索引、分页、超时、降级 |
| 外部依赖多 | SLS/APM/GitLab/飞书/Langfuse 等故障域大 | 超时、重试、熔断、降级返回 |

**带着这些问题学习**

- 异常分支的 `mark_done` 与 answer 写入能否做到与成功路径一致？
- 任务池队列满时，是否有超时/拒绝策略，而不是无限排队？
- trace recovery 与正常完成同时发生时，answer 会不会被覆盖？
- 工具缓存跨请求复用时，如何避免不同 agent_config 之间串工具？
- 前端轮询在 10 分钟以上的长任务中如何避免超时与资源泄漏？
- Langfuse 采集失败是否会影响主业务，采样率与成本如何平衡？

> 这些不是「必答题」，而是阅读时的探针。能带着它们读代码，比记住实现细节更有价值。


---

## 3. 必读清单（按优先级）

### 3.1 P0：不读就无法理解系统

| 文件 | 为什么读 |
| --- | --- |
| `README.md` | 项目定位、启动方式、目录结构 |
| `Makefile` | 所有开发/测试/基础设施命令的权威来源 |
| `pyproject.toml` | 依赖、Python 版本、工具链配置 |
| `src/atticus/main.py` | 应用装配、lifespan、路由注册、异常处理 |
| `wiki/INDEX.md` | 架构文档导航 |
| `wiki/agents/*.md` | Agent 编排、路由、子 Agent、Prompt、harness |
| `wiki/api/*.md` | 异步契约、chat、告警流程 |
| `src/atticus/agents/core/base_agent.py` | 所有 Agent 的统一执行骨架 |
| `src/atticus/agents/core/coordinator_base.py` | 工具/子 Agent/Prompt 装配核心 |
| `src/atticus/agents/routing/static_router.py` | Agent 选择规则 |
| `src/atticus/agents/prompt_template/tool_assembly.py` | 工具能力元数据 SSOT |
| `src/atticus/tools/base.py` | 工具契约 |
| `src/atticus/tools/adapters/langchain.py` | 工具适配 |
| `src/atticus/infra/config.py` | 配置解析与本地模式 |
| `src/atticus/infra/llm_task_pool.py` | 异步任务池与优先级 |
| `src/atticus/api/chat/chat.py` | chat 异步契约入口 |
| `src/atticus/api/agent/run_routes.py` | agent run 异步契约入口 |
| `src/atticus/executor/event_loop.py` | 同步 worker → 异步 loop 的桥 |
| `src/atticus/infra/trace_lifecycle.py` | trace 注册/注销/恢复 |

### 3.2 P1：业务与稳定性

- `services/alert_analysis_service.py`、`services/alert_verification/`
- `services/inspection_service.py`、`inspection_auto_adoption.py`、`inspection_adoption_reminder.py`
- `services/quality_risk_service.py`、`quality_risk_scan.py`、`langfuse_metrics_service.py`
- `services/external_skill_service.py`、`external_skill_validator.py`、`external_skill_llm_validator.py`
- `services/ticket_service.py`、`ticket_agent_service.py`、`ticket_notify.py`
- `infra/chat_stream_store.py`、`chat_history_store.py`、`request_context.py`
- `infra/checkpointing.py`、`conversation_lock.py`、`mcp_verify_service.py`
- `agents/core/backend.py`（大结果 offload）
- `tools/code_exec/`、`tools/batch_tool/`
- 前端 `resources/*.ts`、`hooks/use-interceptor.ts`、`hooks/use-polling.ts`、`components/ChatInput.tsx`

### 3.3 P2：按需深入

- `business/config.py`、`custom_agent.py`、`datasource_service.py`
- `mcp_server/*`
- `models/*` 中的状态机/枚举
- `infra/stats_store.py`、`inspection_store.py`、`quality_risk_store.py`
- `specs/<feature>/sketch.md | spec.md | plan.md`
- `docs/superpowers/`

### 3.4 复杂度热力图（不要一开始硬啃）

| 文件 | 行数 | 建议 |
| --- | ---: | --- |
| `infra/stats_store.py` | 2,767 | 最后按查询需求读，不逐行 |
| `api/dashboard/routes.py` | 1,598 | 只看聚合口径 |
| `tools/logs/tools.py` | 1,242 | 看输入输出与 offload |
| `api/inspection/routes.py` | 1,231 | 对照 service 读 |
| `infra/config_definitions.py` | 1,203 | 当字典查，不背 |
| `infra/llm.py` | 1,103 | 看 provider 选择与重试 |
| `api/quality_risk/routes.py` | 1,061 | 对照 scan pipeline 读 |
| `api/agent/agent_config_routes.py` | 1,035 | 看配置校验 |
| `services/ticket_service.py` | 947 | 看状态机 |
| `api/alert_analysis/routes.py` | 936 | 看 RCA 流程 |

---

## 4. 30 天总览

| 周 | 天数 | 主题 | 阶段项目 | 验收标准 |
| --- | --- | --- | --- | --- |
| W1 | Day 1–7 | 跑通环境、配置、入口、数据层、Agent 骨架 | 单请求全链路追踪报告 | 能画出入门到 Agent 的完整调用图 |
| W2 | Day 8–14 | 工具、Prompt、子 Agent、流式、路由、Skill/MCP | 接入一个只读工具 mini demo | 能解释工具如何被装配与调用 |
| W3 | Day 15–21 | API 异步契约、告警、巡检、Executor、Trace | 异步状态机与故障演练报告 | 能定位「卡住/无答案/重复执行」类问题 |
| W4 | Day 22–28 | 质量风险、工单、评测、前端、测试 | 端到端小特性或架构评审 | 能独立完成跨层小需求 |
| 收尾 | Day 29–30 | 架构复盘、答辩、查漏补缺 | 一页纸架构 + 40 问答 | 能对外讲清系统并指出改进点 |

时间预算：工作日每天 2–2.5h，周末每天 4–6h，合计约 80–90h。

---

## 5. Week 1（Day 1–7）：跑通与 Agent 骨架

### Day 1（2026-12-03，周四）环境、启动与全景

**目标**：让后端、前端、Mongo、Redis 全部跑起来，知道每个进程/端口/依赖的作用。

**阅读**
- `README.md`
- `Makefile`（`help`、`infra-up`、`server-local`、`web`、`dev-local`）
- `pyproject.toml`
- `.env.example`（只看键名，不看值）
- `src/atticus/main.py`（先看 lifespan 与路由注册）
- `start.sh`

**动手**
0. `uv sync`；`cd frontend && pnpm install && cd ..`（首次需要）。
1. `make infra-up && make infra-status`，确认 Mongo/Redis 容器。
2. `make server-local`，访问 `/docs`，记录 health/根路由。
3. 另开终端 `make web`，确认前端可访问。
4. 画一张「进程/端口/依赖」图：FastAPI、Vue dev server、Mongo、Redis、Config Center（本地模式不连）。
5. 若没有可用的 LLM key，不要卡在真实调用上：优先用测试里的 fake/mock 走通链路，真实调用留到有环境时再补。

**自测**
- 本地模式为什么不连 Config Center？
- `lifespan` 启动时做了哪些事？哪一步失败会只告警不阻塞？
- 前端开发服务器如何代理到后端？

**产出**：`notes/day01-startup.md`，含启动命令、端口、常见报错。

---

### Day 2（2026-12-04，周五）配置、日志与请求上下文

**目标**：掌握配置三级回退、本地模式、结构化日志与 trace_id 注入。

**阅读**
- `src/atticus/infra/config.py`
- `src/atticus/infra/config_definitions.py`（按需查，不背）
- `src/atticus/infra/logging_config.py`
- `src/atticus/infra/request_context.py`
- `src/atticus/infra/timezone.py`
- `wiki/infra/config-resolution.md`

**动手**
1. 写一个 10 行脚本，导入 `dynamic_settings`，只打印非敏感字段（如 `debug`、`app_name`、host/port、各开关的布尔值）。
2. 找到 `USE_DOTENV` / `--local` 的判断位置，画出「Config Center → env → 默认值」的回退分支。
3. 在本地发起一次请求，观察日志中的 trace_id 如何生成、透传、清理。

**自测**
- 同一个配置项同时存在于 Config Center 和环境变量时，谁生效？
- 为什么不能把 `dynamic_settings` 当普通全局变量随意修改？
- trace_id 在异步任务切换线程后如何保持？

**产出**：配置回退流程图 + 脱敏配置快照。

---

### Day 3（2026-12-05，周六）FastAPI 入口、路由表与异常契约

**目标**：能从一个 URL 找到对应 router、handler、response model。

**阅读**
- `src/atticus/main.py`（middleware、CORS、异常处理、静态文件）
- `src/atticus/api/routes.py`
- 各模块 `__init__.py` 中的 router 汇总
- `src/atticus/models/common_schemas.py`、`response_schemas.py`

**动手**
1. 打开 `/docs`，导出所有 tag 与 endpoint，按模块归类成表。
2. 选 3 个端点（chat、inspection、quality_risk），从 URL 追到 router 函数。
3. 用 `curl` 调一个只读端点，观察统一响应结构（`BizCode` / `StatusInfo`）。
4. 故意传错参数，观察 `RequestValidationError` 如何被转换成统一错误。

**自测**
- 全局异常处理器覆盖了哪些异常？哪些会漏出 500？
- 为什么 API 层不应该承载复杂业务规则？
- 新增一个 router 需要改哪几处？

**产出**：`notes/day03-endpoint-map.md`（模块 → 前缀 → 代表端点 → 文件）。

---

### Day 4（2026-12-06，周日）MongoDB、Redis 与数据模型

**目标**：知道核心集合的职责、索引、读写时机，以及 Redis 存了什么。

**阅读**
- `src/atticus/infra/database.py`（`RequestLogStore`）
- `src/atticus/models/mongo_base_model.py`
- `src/atticus/infra/redis_client.py`
- `src/atticus/infra/chat_history_store.py`
- `src/atticus/infra/chat_stream_store.py`
- `src/atticus/infra/checkpointing.py`
- `wiki/models/*.md`

**动手**
1. 用 MongoDB MCP 或 `mongosh` 列出数据库与集合，抽样看 `request_logs`、`agent_config`、`inspection_tasks` 的文档形状。
2. 找 `ensure_indexes()` 的所有调用点，列出索引与用途。
3. 在 Redis 中观察一次 chat 请求产生的 key：stream、状态、TTL。
4. 画「一次对话在 Mongo 与 Redis 各写什么」的表。

**自测**
- 为什么流式事件放 Redis 而不是 Mongo？
- checkpoint 与 `request_logs` 的职责边界是什么？
- 哪些集合是「状态机载体」，哪些只是「日志/统计」？

**产出**：数据存储地图（集合/Key → 写入方 → 读取方 → TTL/索引）。

---

### Day 5（2026-12-07，周一）Agent 抽象：BaseAgent 与 Orchestrator

**目标**：理解所有 Agent 的共同骨架：`run()`、`stream()`、上下文、Langfuse、checkpoint。

**阅读**
- `src/atticus/agents/base.py`
- `src/atticus/agents/orchestration.py`
- `src/atticus/agents/core/base.py`
- `src/atticus/agents/core/base_agent.py`（重点）
- `tests/agents/test_base.py`
- `wiki/agents/orchestration.md`

**动手**
1. 在 `BaseAgent` 中标注：入口、上下文构建、orchestrator 调用、事件处理、异常处理、清理。
2. 找到 `astream_events` 的事件类型分支，列出你们实际消费了哪些事件。
3. 跑 `uv run pytest tests/agents/test_base.py -v`，对照测试理解契约。
4. 用一个假 orchestrator（或测试里的 fake）跑通最小 `run()`。

**自测**
- `run()` 与 `stream()` 的复用关系是什么？
- request context 在并发请求间如何隔离？
- Agent 抛异常时，谁负责写错误答案、谁负责 mark_done？

**产出**：`BaseAgent` 生命周期时序图。

---

### Day 6（2026-12-08，周二）CoordinatorBaseAgent 与 DeepAgents 适配

**目标**：理解「工具 + 子 Agent + Prompt」如何组装成一张可执行图。

**阅读**
- `src/atticus/agents/core/coordinator_base.py`（重点：`_assemble_biz_tools`）
- `src/atticus/agents/adapters/deepagents.py`
- `src/atticus/agents/endpoints/coordinator_agent.py`
- `src/atticus/agents/endpoints/custom_debug.py`
- `src/atticus/agents/endpoints/langfuse_analyst.py`
- `src/atticus/agents/endpoints/chat_agent.py`
- `wiki/agents/subagents.md`

**动手**
1. 列出 `create_deep_agent()` 的全部入参，标注每个参数来自哪里。
2. 找到工具缓存的 key 与失效条件，解释为什么必须缓存。
3. 对比 `CoordinatorAgent` 与 `CustomDebugAgent` 的差异（工具、Prompt、路由）。
4. 画「配置 → 工具集合 → 子 Agent → Prompt → Graph」的装配图。

**自测**
- `CoordinatorAgent` 为什么只装一个 `explore` 子 Agent？它如何拿到业务工具？
- 工具缓存如果跨请求复用，会有什么风险？
- 新增一个子 Agent 需要改哪些文件？

**产出**：Agent 装配清单（每个 Agent 的工具/子 Agent/Prompt/入口）。

---

### Day 7（2026-12-09，周三）Week 1 复盘 + 项目 1：单请求全链路追踪

**目标**：把前 6 天串成一条真实链路，形成第一份可复用的排障文档。

**任务**
1. 发起一次 chat 或 agent run 请求，记录 `trace_id`、`session_id`。
2. 按时间顺序收集：API 日志 → 任务池日志 → 路由日志 → Agent 日志 → 工具日志 → Mongo 最终记录 → Redis 事件。
3. 画出完整时序图，标出至少 5 个可能失败的点。
4. 写一页「如果这次请求卡住，我会按什么顺序排查」。

**验收**
- 能在 10 分钟内从 `trace_id` 找到最终 answer 与流式事件。
- 能解释为什么 API 先返回、答案后到。
- 能指出 answer 落库与 `mark_done` 的先后关系。

**产出**：`notes/project1-request-trace.md`。

---

## 6. Week 2（Day 8–14）：工具、Prompt、子 Agent 与路由

### Day 8（2026-12-10，周四）工具基座：ToolDef、适配器与重试

**目标**：掌握一个工具从定义到被 Agent 调用的完整路径。

**阅读**
- `src/atticus/tools/base.py`
- `src/atticus/tools/adapters/langchain.py`
- `src/atticus/tools/retry.py`
- `src/atticus/tools/__init__.py`
- `tests/tools/test_base.py`、`tests/tools/adapters/`
- `wiki/tools/execution-pipeline.md`

**动手**
1. 写一个最小 `echo` 工具（`ToolDef` + `to_langchain`），在临时测试中调用它。
2. 观察参数 schema 如何生成、错误如何返回给 LLM。
3. 给工具加一次可控失败，验证重试策略与最终错误文本。

**自测**
- 工具描述（description）为什么直接影响 LLM 选择？
- 同步工具与异步工具在适配层如何统一？
- 工具异常应该抛给谁？会不会中断整个 Agent？

**产出**：`notes/day08-custom-tool/`（工具代码 + 测试 + 调用截图/日志）。

---

### Day 9（2026-12-11，周五）client.py 模式：连接池、重试、TTL、单例

**目标**：能独立新增一个符合项目规范的外部系统 client。

**阅读**
- `src/atticus/tools/phabricator/client.py`
- `src/atticus/tools/alert_api/client.py`
- `src/atticus/tools/gitlab/`（client 与 tools）
- `src/atticus/tools/logs/`（client 与 tools）
- `wiki/tools/client-pattern.md`

**动手**
1. 对比 2 个 client 的初始化、超时、重试、缓存、关闭逻辑，列成表。
2. 找到单例工厂与线程安全措施。
3. 画一个「缓存命中 / 未命中 / 失败重试」的状态图。

**自测**
- TTL 缓存 key 应该包含哪些维度？漏掉哪个会导致串数据？
- 连接池在多线程/多事件循环下有什么风险？
- 什么时候应该重试？哪些错误绝不能重试？

**产出**：client 模式对照表 + 新增 client 的 checklist。

---

### Day 10（2026-12-12，周六）工具目录巡航与能力矩阵

**目标**：知道系统「能查什么」，以及每个工具对应哪个外部系统、什么输入输出。

**阅读（按需）**
- `tools/logs/tools.py`（重点看大结果处理）
- `tools/alert_api/`
- `tools/apm/`
- `tools/topology/`
- `tools/grafana/`
- `tools/gitlab/`、`tools/phabricator/`
- `tools/feishu_mcp/`
- `tools/langfuse_query/`
- `tools/report/`、`tools/time_range/`、`tools/custom_metrics/`、`tools/web_search/`

**动手**
1. 做一张能力矩阵：工具名 → 外部系统 → 典型问题 → 输入 → 输出 → 是否可能返回大结果。
2. 选 3 个工具，各写一个真实/模拟调用示例。
3. 标注哪些工具只读、哪些有副作用（发消息、建工单、写报告）。

**自测**
- 排障「接口 5xx」时，你会按什么顺序用哪些工具？
- 哪些工具的结果必须 offload？
- 工具之间的时间范围/时区如何统一？

**产出**：`notes/tool-capability-matrix.md`。

---

### Day 11（2026-12-13，周日）大结果、batch_tool 与 code_exec

**目标**：理解大结果为什么不能进 checkpoint，以及批处理/代码执行的安全边界。

**阅读**
- `src/atticus/agents/core/backend.py`
- `src/atticus/tools/batch_tool/`
- `src/atticus/tools/code_exec/`
- `tests/tools/code_exec/`
- `wiki/tools/code-exec-sandbox.md`
- `specs/offload-large-tool-results/sketch.md`
- `specs/batch-tool-call/sketch.md`、`specs/batch-tool-call-enhanced/sketch.md`

**动手**
1. 找到哪些工具/路径会把结果写入 `/large_tool_results/`，区分「工具内截断」（如 logs 的 `_truncate_output`）与「offload 到虚拟路径」两种策略，画决策树：直接返回 / 截断 / 落文件 / 摘要。
2. 跑 `make test-code-exec`，观察沙箱限制（超时、依赖、网络、文件）。
3. 用 batch_tool 跑 2–3 个并发查询，观察结果聚合与错误隔离。

**自测**
- 为什么大结果写入 LangGraph checkpoint 会触发 `DocumentTooLarge`？
- offload 文件按什么维度隔离？何时清理？
- code_exec 的信任边界在哪里？哪些输入必须校验？

**产出**：大结果决策树 + code_exec 风险清单。

---

### Day 12（2026-12-14，周一）Prompt 装配：ToolSourceMeta、Jinja2 与渐进 Skill

**目标**：理解「工具能力元数据是 SSOT」，Prompt 如何按 Agent/场景渲染。

**阅读**
- `src/atticus/agents/prompt_template/config.py`
- `src/atticus/agents/prompt_template/tool_assembly.py`（重点）
- `src/atticus/agents/prompt_template/renderer.py`
- `src/atticus/agents/prompt_template/env_resolver.py`
- `src/atticus/agents/prompt_template/skill_loader.py`
- `src/atticus/agents/prompt_template/domain_knowledge_loader.py`
- `src/atticus/agents/prompt_template/templates/*.jinja2`
- `wiki/agents/prompt-assembly.md`

**动手**
1. 选一个模板，追踪它引用的每个变量从哪来。
2. 找到 `assemble_tools()` 同时产出「工具实例」与「ToolSpec」的位置，解释为什么要一起产出。
3. 用 renderer 渲染一个 Prompt（脱敏），对比不同 Agent 的差异。
4. 找到内置 skill 的渐进加载逻辑：何时只给摘要、何时加载全文。

**自测**
- 新增一个工具时，为什么必须同时更新 `ToolSourceMeta`？
- Prompt 里的工具描述与真实工具不一致会发生什么？
- 外部 skill 的 `(item_id, commit_sha)` 引用解决什么问题？

**产出**：Prompt 渲染变量表 + 工具元数据到 Prompt 的映射图。

---

### Day 13（2026-12-15，周二）子 Agent、流式事件与 token 过滤

**目标**：吃透「协调器 → 子 Agent → 最终文本」的单向派发，以及流式输出为什么不串台。

**阅读**
- `src/atticus/agents/subagents/*.py`（重点 `explore_agent.py`、`apm_agent.py`、`code_analysis_agent.py`）
- `src/atticus/agents/core/base_agent.py`（`_active_tool_count`、`_coordinator_llm_runs`）
- `src/atticus/agents/core/harness_tools.py`
- `src/atticus/agents/internal/fast_task_agent.py`
- `tests/agents/` 中与 streaming/subagent 相关的测试
- `wiki/agents/harness-graphs.md`

**动手**
1. 画一条「协调器调用 task → 子 Agent 执行 → 只回传最终文本」的时序图。
2. 构造/定位一个流式测试，打印事件序列，标出哪些 token 被过滤。
3. 解释 `_active_tool_count` 与 `_coordinator_llm_runs` 各自解决什么问题，为什么需要两层。

**自测**
- 子 Agent 的中间 token 如果漏到前端，用户会看到什么？
- 子 Agent 与协调器共享工具实例吗？共享会带来哪些状态/上下文风险？
- harness 图与主 Agent 图的关系是什么？

**产出**：流式事件过滤流程图 + 事件样例日志。

---

### Day 14（2026-12-16，周三）路由、外部 Skill、MCP + Week 2 项目

**目标**：把「请求选哪个 Agent」「Skill 如何校验」「MCP 工具如何暴露」三件事串起来。

**阅读**
- `src/atticus/agents/routing/static_router.py`
- `src/atticus/agents/routing/chat_router.py`
- `src/atticus/agents/external_skills/loader.py`、`tool.py`
- `src/atticus/services/external_skill_service.py`
- `src/atticus/services/external_skill_validator.py`
- `src/atticus/services/external_skill_llm_validator.py`
- `src/atticus/services/external_skill_verify_service.py`
- `src/atticus/services/external_skill_diff.py`
- `src/atticus/infra/mcp_verify_service.py`、`mcp_verify_lock.py`
- `src/atticus/mcp_server/server.py`
- `wiki/agents/routing.md`
- `wiki/services/external-skill/*.md`
- `wiki/infra/mcp-verification-state.md`

**动手**
1. 做一张路由决策表：source / agent_type / 入口 → Agent 类。
2. 画外部 Skill 生命周期：拉取 → 单文件约束 → 同步硬校验 → 异步 LLM 审计 → 引用计数 → OSS GC。
3. 启动/检查 MCP server，列出暴露的工具与入参。
4. **Week 2 项目**：接入一个只读工具 mini demo（见第 7 节 P2）。

**自测**
- `ChatAgent` 为什么不能走普通 `agent_type` 分发？
- 外部 Skill 校验失败时，已有引用会怎样？
- MCP 校验状态机有哪些状态？失败如何重试？

**产出**：路由决策表 + Skill 生命周期图 + mini demo。

---

## 7. Week 3（Day 15–21）：API 异步契约、业务与后台任务

### Day 15（2026-12-17，周四）Chat 异步契约与任务池

**目标**：彻底理解「立即返回 traceId，后台执行，前端轮询」的契约。

**阅读**
- `src/atticus/api/chat/chat.py`（重点）
- `src/atticus/api/chat/chat_history.py`
- `src/atticus/infra/llm_task_pool.py`
- `src/atticus/infra/chat_stream_store.py`
- `src/atticus/infra/trace_lifecycle.py`
- `src/atticus/infra/trace_heartbeat.py`
- `wiki/api/chat-send-flow.md`

**动手**
1. 画出请求从进入到返回的 10 个步骤，标出 Mongo/Redis 写入点、send lock 与并发配额检查。
2. 找到任务池的优先级定义，列出告警/chat/agent run/后台校验的相对顺序。
3. 找到 `register_trace` / `unregister_trace` 的所有调用点，区分「已处理完成」与「崩溃/未完成」两类路径，理解后者为什么保留给 recovery。
4. 模拟一次 Agent 失败，观察 answer、错误信息、`mark_done`、trace 状态。
5. 对比成功路径与异常路径的写入顺序（`chat.py` 约 391–411 行），判断异常路径是否存在「前端先看到 done、后读到答案」的窗口。

**自测**
- 为什么不能等 Agent 跑完再返回？
- 前端轮询 `pendingTrace` 时，如何区分「还在跑」「已完成」「失败」？
- 任务池满时会发生什么？有没有背压？

**产出**：Chat 异步契约状态机（含异常分支）。

---

### Day 16（2026-12-18，周五）Agent Run、Open Chat、Share 与 Service Chat

**目标**：理解 chat 之外的几个入口及其差异，避免把所有入口当成同一条链路。

**阅读**
- `src/atticus/api/agent/run_routes.py`
- `src/atticus/api/agent/_dry_run.py`
- `src/atticus/api/chat/open_chat.py`
- `src/atticus/api/chat/open_chat_mcp.py`
- `src/atticus/api/chat/service_chat.py`
- `src/atticus/api/chat/share.py`
- `src/atticus/infra/share_store.py`
- `wiki/api/agent-async-run-flow.md`

**动手**
1. 做入口对比表：鉴权方式、请求体、是否流式、是否落 request_logs、是否支持分享。
2. 找到 open chat 的限流/鉴权/租户隔离逻辑。
3. 走读 share 的创建与读取，确认敏感信息是否脱敏。

**自测**
- 内部 chat 与 open chat 的最大差异是什么？
- share 链接的权限边界在哪里？
- agent run 与 chat 在任务池优先级/超时上有何不同？

**产出**：入口对比表 + 鉴权边界说明。

---

### Day 17（2026-12-19，周六）告警分析全链路

**目标**：从告警入口走到 RCA 报告，理解预验真、模型路由、SOP、重分析。

**阅读**
- `src/atticus/api/alert_analysis/routes.py`
- `src/atticus/services/alert_analysis_service.py`
- `src/atticus/services/alert_analysis_model_routing.py`
- `src/atticus/services/alert_verification/`
- `src/atticus/tools/alert_api/`
- `src/atticus/tools/lifesaver/`
- `wiki/api/alert-analysis-flow.md`
- `wiki/services/alert/pre-verification.md`
- `specs/alert-analysis-status-filter/sketch.md`
- `specs/alert-multi-vendor-routing/`

**动手**
1. 画告警状态机：新建 → 预验真 → 分析中 → 完成/失败 → 重分析。
2. 找到「预验真失败直接短路」的位置，解释为什么能在昂贵 Agent 分析前省成本。
3. 列出告警分析用到的工具与数据源（Rhino/APM/日志/拓扑等）。
4. 找一个真实告警记录（脱敏），对照报告字段。

**自测**
- 预验真与正式分析分别解决什么问题？
- 多厂商告警如何路由到不同模型/策略？
- 重分析会复用哪些上下文？会不会重复副作用？

**产出**：告警 RCA 全链路图 + 状态机。

---

### Day 18（2026-12-20，周日）巡检：任务生命周期与自动采纳

**目标**：理解巡检任务的创建、调度、执行、报告、自动采纳、冻结提醒。

**阅读**
- `src/atticus/api/inspection/routes.py`
- `src/atticus/services/inspection_service.py`
- `src/atticus/services/inspection_auto_adoption.py`
- `src/atticus/services/inspection_adoption_reminder.py`
- `src/atticus/services/inspection_notify.py`
- `src/atticus/services/inspection_model_options.py`
- `src/atticus/models/inspection_schemas.py`
- `wiki/services/inspection/*.md`
- `wiki/models/inspection-task-model.md`
- `specs/inspection-trial-vs-prod-auto-adoption/`
- `specs/inspection-cron-jitter/`

**动手**
1. 画巡检任务状态机，标出 trial / prod 的差异。
2. 找到 cron 抖动（jitter）的实现与目的。
3. 找到自动采纳的判定条件与幂等保护。
4. 走读冻结提醒：何时触发、通知谁、如何避免重复。

**自测**
- 同一个巡检任务为什么需要两个 YJob job？
- 自动采纳失败会不会导致重复执行？如何防？
- trial 与 prod 的采纳规则差异是什么？

**产出**：巡检状态机 + 自动采纳决策表。

---

### Day 19（2026-12-21，周一）Executor 调度模型与巡检 Handler

**目标**：理解同步 worker 如何安全地跑异步业务代码。

**阅读**
- `src/atticus/executor/event_loop.py`
- `src/atticus/executor/config.py`
- `src/atticus/executor/handlers/__init__.py`
- `src/atticus/executor/handlers/inspection_handler.py`
- `src/atticus/executor/handlers/inspection_burst_handler.py`
- `src/atticus/executor/handlers/inspection_auto_adoption_handler.py`
- `src/atticus/executor/handlers/inspection_adoption_reminder_handler.py`
- `wiki/executor/dispatch-model.md`
- `wiki/executor/inspection-run.md`
- `wiki/executor/inspection-auto-adoption.md`

**动手**
1. 画出 YJob → handler → `run_on_main_loop` → service → DB 的调用图。
2. 找到 `reset_thread_mongo()` 的位置，解释不调用会怎样。
3. 找到单飞/幂等/重试机制，列出每类 job 的约束。
4. 本地手动触发一个巡检 handler（若可行），观察日志与 DB 变化。

**自测**
- 为什么不能在 worker 线程里直接 `asyncio.run()`？
- handler 抛异常后由谁重试？会不会无限重试？
- 多个 Pod 同时收到同一 job 时如何避免重复执行？

**产出**：Executor 调度图 + job 约束表。

---

### Day 20（2026-12-22，周二）其他后台 Handler 与 Trace 恢复

**目标**：掌握 Langfuse 采集/清理、trace 恢复、Mongo 写执行、质量风险等后台链路。

**阅读**
- `handlers/langfuse_trace_collect_handler.py`
- `handlers/langfuse_trace_cleanup_handler.py`
- `handlers/trace_recovery_handler.py`
- `handlers/mongo_execution_handler.py`
- `handlers/quality_risk_handler.py`
- `handlers/alert_feedback_reminder_handler.py`
- `handlers/verify_tick_handler.py`
- `handlers/lifesaver_record_sync_handler.py`
- `wiki/executor/langfuse-trace-collect.md`
- `wiki/executor/langfuse-trace-cleanup.md`
- `wiki/executor/trace-recovery.md`
- `wiki/executor/mongo-execution.md`
- `wiki/infra/langfuse-trace-stitching.md`

**动手**
1. 画 trace 恢复的判定条件：心跳、状态、超时、重入。
2. 找到 Langfuse 采集的增量游标与去重 key。
3. 找到清理策略（TTL/批量/归档），解释为什么不能直接删。
4. 对比「Mongo 写执行」与其他 handler 的职责差异。
5. 若有 Langfuse MCP/skill，查一条真实 trace 的 span 结构，核对 Atticus 侧 trace_id 的缝合点。

**自测**
- Pod 崩溃后，未完成的 trace 如何被发现并恢复？
- 恢复时如何避免重复写 answer？
- Langfuse 采集失败会不会影响主链路？

**产出**：后台任务全景表（触发条件 → 幂等键 → 失败处理）。

---

### Day 21（2026-12-23，周三）Week 3 项目：异步状态机与故障演练

**目标**：把 API、任务池、Agent、Executor、trace 串成故障排查能力。

**任务**
1. 画一张统一的异步状态机：request → queued → running → streaming → answered/failed → done。
2. 列出 8 个故障场景及排查顺序：
   - API 返回了 traceId 但永远无答案
   - 有流式 token 但最终 answer 为空
   - answer 有值但前端一直 loading
   - 同一任务执行两次
   - trace 在 Langfuse 缺失
   - Redis stream 丢失/过期
   - Mongo 写入成功但 mark_done 失败
   - 任务池排队过久
3. 为每个场景写出：看哪个日志、查哪个集合/Key、对应代码入口。
4. 若环境允许，实际制造 1–2 个故障（如 mock 抛异常）验证排查路径。

**验收**
- 能解释每个状态由谁写、谁读、何时清理。
- 能在不看代码的情况下说出 3 个最可能的根因。

**产出**：`notes/project3-async-state-machine.md`。

---

## 8. Week 4（Day 22–28）：业务扩展、前端与测试

### Day 22（2026-12-24，周四）质量风险扫描与 Langfuse 指标

**目标**：理解两阶段扫描、LLM Triage、报告与风控动作。

**阅读**
- `src/atticus/api/quality_risk/routes.py`
- `src/atticus/services/quality_risk_service.py`
- `src/atticus/services/quality_risk_scan.py`
- `src/atticus/services/langfuse_metrics_service.py`
- `src/atticus/services/langfuse_quality_read_service.py`
- `src/atticus/services/langfuse_trace_collector.py`
- `src/atticus/infra/quality_risk_store.py`
- `src/atticus/models/quality_risk_schemas.py`
- `wiki/services/quality-risk/*.md`
- `wiki/models/quality-risk-enums.md`
- `specs/quality-risk-revamp/sketch.md`
- `specs/langfuse-quality-metrics/`

**动手**
1. 画两阶段扫描流程：粗筛 → LLM Triage → 风险归档 → 报告/动作。
2. 找到风险类型枚举与阈值来源。
3. 找到 InfluxDB/Langfuse 指标的写入与读取路径。
4. 选一条风险记录，追踪它从 trace 到报告的字段映射。

**自测**
- 为什么要两阶段，而不是每条 trace 都直接 LLM 判断？
- 指标口径变化会影响哪些下游？
- 风控动作的幂等与回滚如何保证？

**产出**：质量风险扫描流程图 + 指标口径表。

---

### Day 23（2026-12-25，周五）工单系统与通知

**目标**：理解工单创建、分析、通知、验证的完整生命周期。

**阅读**
- `src/atticus/api/ticket/`（routes）
- `src/atticus/services/ticket_service.py`
- `src/atticus/services/ticket_agent_service.py`
- `src/atticus/services/ticket_notify.py`
- `src/atticus/infra/ticket_store.py`
- `src/atticus/models/ticket_models.py`、`ticket_schemas.py`
- `specs/ticket-system/sketch.md`

**动手**
1. 画工单状态机与事件表（`TicketEventStore`）。
2. 找到 Agent 分析工单的触发条件与输入上下文。
3. 找到通知渠道、模板、失败重试。
4. 检查工单与告警/巡检的关联字段。

**自测**
- 工单事件为什么单独存一个集合？
- Agent 分析失败时工单如何流转？
- 通知重复发送如何避免？

**产出**：工单状态机 + 事件/通知时序图。

---

### Day 24（2026-12-26，周六）评测中心（Eval）：前端 + Lifesaver 外部能力

**目标**：理解评测中心的数据与流程主要落在 Lifesaver 外部服务，Atticus 侧负责实验 Harness 对话与结果回写。

**阅读**
- `frontend/src/pages/eval/`（31 文件：实验、运行、样本、评审、报告）
- `frontend/src/resources/lifesaver.ts`（实验/运行/评审 API 封装）
- `src/atticus/tools/lifesaver/`（Atticus 侧 Lifesaver client）
- `src/atticus/services/lifesaver_record_sync.py`
- `src/atticus/agents/endpoints/experiment_harness_agent.py`
- `src/atticus/agents/prompt_template/templates/experiment_harness.jinja2`
- `src/atticus/api/chat/chat.py` 中 `experiment_harness` / `experimentSnapshot` 分支
- `specs/eval-frontend-runs/spec.md`、`verify-checklist.md`
- `specs/experiment-ai-assist/spec.md`

**动手**
1. 列出 eval 的核心实体：实验、样本、运行、评审、报告，标注每个实体由谁存储（Lifesaver 还是 Atticus）。
2. 画「创建实验 → 跑样本（experiment_harness 对话）→ 评审 → 汇总报告」的流程。
3. 找到 `experimentSnapshot` 如何进入 Agent 上下文，以及结果如何回写。
4. 找出一处前后端字段或状态不一致的潜在坑（只记录，不改）。

**自测**
- 评测中心的「运行」是一次普通 chat 还是专用 harness？两者如何区分？
- 为什么评测数据不全部落在 Atticus 的 Mongo？
- 一次实验运行的最小可复现信息有哪些？失败样本如何处理？

**产出**：Eval 领域模型图 + 流程说明 + 与主 chat 链路的差异表。

### Day 25（2026-12-27，周日）前端基础设施：路由、请求、轮询、输入框

**目标**：理解前端如何组织页面、调 API、处理异步对话与错误。

**阅读**
- `frontend/src/app.ts`
- `frontend/src/hooks/use-interceptor.ts`
- `frontend/src/hooks/use-polling.ts`
- `frontend/src/hooks/use-region.ts`
- `frontend/src/resources/chat.ts`、`agent-config.ts`、`inspection.ts`、`alert-analysis.ts`
- `frontend/src/components/ChatInput.tsx`
- `frontend/src/components/RichTextEditor/`
- `frontend/package.json`、构建配置

**动手**
1. 画前端请求链路：组件 → resource → interceptor → 后端 → 错误处理。
2. 找到 `pendingTrace` 轮询的实现：间隔、超时、停止条件、页面卸载清理。
3. 找到统一错误提示与鉴权失效处理。
4. 用浏览器 Network 面板观察一次 chat 的请求与轮询。

**自测**
- 轮询为什么不用 WebSocket/SSE？当前方案的代价是什么？
- 页面切换时如何避免泄漏定时器？
- `@yqg/max` 提供了哪些约定（路由/权限/布局）？

**产出**：前端基础设施图 + 轮询参数表。

---

### Day 26（2026-12-28，周一）前端业务页面走读

**目标**：能把一个页面上的操作映射到后端端点与数据模型。

**阅读（按页面分组）**
- `frontend/src/pages/alert-analysis/`（7 文件）
- `frontend/src/pages/config/`（16 文件，Agent 配置）
- `frontend/src/pages/inspection/`（6 文件）
- `frontend/src/pages/ticket/`（12 文件）
- `frontend/src/pages/eval/`（31 文件）
- `frontend/src/pages/dashboard/`、`console/`、`share/`、`sop-harness/`、`risk-control/`

**动手**
1. 选 2 个页面（建议 alert-analysis + inspection），做「UI 操作 → resource 方法 → 后端端点 → service → 集合」映射表。
2. 找到表单校验与后端校验的重复/差异。
3. 找出一处前端硬编码（状态、枚举、阈值），评估是否应由后端下发。

**自测**
- 页面刷新后，进行中的任务如何恢复展示？
- 前后端状态枚举不一致时会发生什么？
- 哪些页面是「配置型」，哪些是「任务型」，哪些是「报告型」？

**产出**：页面-端点-数据映射表。

---

### Day 27（2026-12-29，周二）测试体系与验证命令

**目标**：知道每类改动该跑哪些测试，能写符合项目风格的测试。

**阅读**
- `tests/conftest.py`
- `tests/agents/`、`tests/api/`、`tests/services/`、`tests/executor/`、`tests/infra/`、`tests/tools/` 的目录结构
- `Makefile` 中 test/verify 目标
- `pyproject.toml` 中 pytest 配置

**动手**
1. 统计各目录测试文件数与覆盖重点，做一张「改动类型 → 测试命令」表。
2. 跑 `make verify-quick`，记录耗时与失败项。
3. 分别跑 `make test-agents`、`make test-api`、`make test-infra`（可按时间取舍）。
4. 写一个参数化测试（优先测公开 API，不直接测私有函数），验证一个小边界。

**自测**
- 为什么项目偏好参数化 pytest？
- 哪些测试依赖 Mongo/Redis？如何隔离？
- `verify-quick` 与 `verify` 的差异是什么？

**产出**：测试地图 + 一条新增测试。

---

### Day 28（2026-12-30，周三）Week 4 项目：端到端小特性或架构评审

**目标**：用一次完整交付验证前 27 天的学习成果。

**二选一**

**方案 A：端到端小特性（推荐）**
- 选一个低风险只读需求，例如：新增一个「按 trace_id 查询某次运行的阶段耗时」只读端点。
- 要求：API → service → store → 前端 resource → 简单页面/面板 → 参数化测试。
- 不提交代码；只保留本地改动与验证记录。

**方案 B：架构评审报告**
- 选一个你认为风险最高的链路（如 chat 异步、巡检自动采纳、质量风险扫描）。
- 输出：现状图、失败模式、并发/幂等分析、3 条改进建议、验证方案。

**验收**
- 能说清改动影响了哪些层、哪些不变量。
- 有测试或可复现验证。
- 能指出至少 1 个权衡（性能/一致性/复杂度）。

**产出**：`notes/project4-*.md` + 本地代码/测试。

---

## 9. Day 29–30：收尾与答辩

### Day 29（2026-12-31，周四）架构复盘：6 张图 + 10 个不变量

**任务**
1. 独立画出 6 张图（不看文档）：
   - 系统上下文图（人/前端/后端/外部系统）
   - 后端分层与依赖图
   - Chat 异步时序图
   - Agent 装配图（工具/子 Agent/Prompt/Graph）
   - Executor 调度图
   - 数据存储图（Mongo 集合 + Redis Key）
2. 写出 10 个不变量，并各配一个「违反后会发生什么」。
3. 对照 `wiki/` 修正偏差，把错的地方记入「认知修正清单」。

### Day 30（2027-01-01，周五）答辩与后续路线

**任务**
1. 用 20 分钟向同事/自己讲清：Atticus 是什么、一次请求怎么走、如何新增一个 Agent/工具/Job、如何排障。
2. 回答下方 40 问（至少 35 问能答）。
3. 选 3 个最薄弱模块，制定后续 1–2 个月深入计划。
4. 输出最终学习总结：`notes/final-summary.md`。

---

## 10. 四个阶段项目（详细验收；可挪到最近周末集中完成）

### P1（Day 7）单请求全链路追踪报告

**交付**
- 时序图（Mermaid 或手绘拍照）
- 关键日志片段（脱敏）
- Mongo 文档形状（脱敏）
- Redis Key 列表与 TTL
- 「卡住时排查顺序」清单

**通过标准**
- 任意给一个 `trace_id`，你能在 10 分钟内定位到：入口、Agent、工具调用、最终答案、流状态。

### P2（Day 14）只读工具接入 mini demo

**范围**
- 选一个已有只读 API（或 mock server），新增 `client.py` + `tools.py`。
- 注册到工具装配（`ToolSourceMeta`），确保 Prompt 能看到。
- 写 1 个参数化单测 + 1 个失败路径测试。
- 不接入生产配置，不提交。

**通过标准**
- 工具能被 Agent 选中并返回结构化结果。
- 失败时错误文本对 LLM 可理解，不泄露 secret。
- 能解释缓存 key、超时、重试策略。

### P3（Day 21）异步状态机与故障演练

**交付**
- 统一状态机图
- 8 个故障场景的排查手册
- 至少 1 个实际故障复现记录（可用 mock/单测）

**通过标准**
- 能区分「任务没启动」「Agent 失败」「答案没落库」「完成信号丢失」「前端没轮询」五类问题。

### P4（Day 28）端到端小特性或架构评审

**交付**
- 方案 A：代码 + 测试 + 验证记录 + 影响面分析
- 方案 B：评审报告（现状/风险/建议/验证）

**通过标准**
- 改动不破坏既有不变量。
- 有可执行的验证步骤。
- 能说清至少一个权衡。

---

## 11. 学完验收清单

### L1：能跑能讲（Day 7 应达到）

- [ ] 能独立启动 infra/后端/前端
- [ ] 能说出 5 个核心目录的职责
- [ ] 能画出请求主链路
- [ ] 能解释 trace_id / session_id / request_logs 的关系
- [ ] 能从 `/docs` 找到一个端点并追到 handler

### L2：能改小需求（Day 14 应达到）

- [ ] 能新增一个只读工具并接入装配
- [ ] 能修改一个 Prompt 模板并验证渲染
- [ ] 能新增一个子 Agent 或调整路由
- [ ] 能写参数化 pytest
- [ ] 能解释工具缓存与 MCP 握手

### L3：能定位跨层问题（Day 21 应达到）

- [ ] 能排查「有 traceId 无答案」
- [ ] 能排查「重复执行/重复通知」
- [ ] 能解释 answer 落库与 mark_done 的顺序要求
- [ ] 能解释 YJob 同步线程与主 loop 的桥接
- [ ] 能解释 trace 恢复与幂等

### L4：能设计新能力（Day 28 应达到）

- [ ] 能设计一个新业务链路（API → service → store → Agent/tool → 前端）
- [ ] 能识别并发、幂等、一致性、可观测性风险
- [ ] 能给出测试与灰度/回滚方案
- [ ] 能对现有架构提出有依据的改进建议

### 40 问自测（Day 30）

1. Atticus 的核心用户价值是什么？
2. 为什么需要多 Agent，而不是一个大 Prompt？
3. 协调器与子 Agent 的职责边界？
4. 子 Agent 为什么只回传最终文本？
5. `BaseAgent` 与 `CoordinatorBaseAgent` 的分工？
6. `create_deep_agent()` 的关键参数有哪些？
7. 工具如何从 `ToolDef` 变成 LangChain Tool？
8. `ToolSourceMeta` 为什么是 SSOT？
9. 工具缓存的 key 与失效条件？
10. 大结果为什么要 offload？
11. offload 文件如何隔离与清理？
12. `code_exec` 的安全边界？
13. `batch_tool` 解决什么问题？
14. 静态路由的决策顺序？
15. `ChatAgent` 为什么单独走 `chat_router`？
16. 外部 Skill 的校验链路？
17. `(item_id, commit_sha)` 的作用？
18. MCP 校验状态机？
19. 配置三级回退顺序？
20. 本地模式如何工作？
21. 为什么 API 要立即返回 traceId？
22. 任务池优先级如何设计？
23. answer 与 mark_done 的顺序为什么不能反？
24. 正常完成的 trace 不 `unregister_trace` 会怎样？崩溃留下的 trace 又如何被回收？
25. 流式 token 双层过滤分别解决什么？
26. `request_logs` 与 checkpoint 的边界？
27. Redis stream 的 TTL 与清理？
28. 前端如何轮询 `pendingTrace`？
29. 告警预验真为什么能短路？
30. 告警多厂商如何路由？
31. 巡检为什么需要两个 job？
32. 自动采纳的幂等如何保证？
33. cron jitter 的目的？
34. YJob worker 为什么不能直接 `asyncio.run()`？
35. `reset_thread_mongo()` 解决什么问题？
36. trace 恢复如何避免重复写？
37. 质量风险为什么两阶段扫描？
38. 工单事件为什么单独存？
39. Eval 运行的最小可复现信息？
40. 如果让你重构一个模块，你选哪个，为什么？

---

## 12. 常见坑与调试手册

### 12.1 启动与环境

| 现象 | 优先检查 |
| --- | --- |
| 后端启动但接口 500 | `.env` 缺 key、Mongo/Redis 未起、Config Center 本地模式误连 |
| 本地读不到配置 | `USE_DOTENV=1` / `--local` 是否生效；变量名是否与 `config_definitions.py` 一致 |
| 前端请求 404/CORS | 代理配置、后端端口、CORS 白名单 |
| import 循环 | `make import-check`，检查 `__init__.py` 是否过度导出 |

### 12.2 异步与任务

| 现象 | 优先检查 |
| --- | --- |
| 有 traceId 无答案 | 任务池是否提交、Agent 是否异常、answer 是否落库、mark_done 是否发出 |
| 前端一直 loading | Redis 状态、`pendingTrace` 轮询、answer 是否存在 |
| 任务重复执行 | 幂等键、单飞锁、YJob 重试、多 Pod 竞争 |
| Mongo 跨线程报错 | handler 是否调用 `reset_thread_mongo()` |
| 事件循环阻塞 | 是否在 async 代码里跑了同步 IO/CPU 密集任务 |

### 12.3 Agent 与工具

| 现象 | 优先检查 |
| --- | --- |
| Agent 不调用工具 | 工具描述、Prompt、工具是否装配、参数 schema |
| 子 Agent token 串台 | `_active_tool_count` / `_coordinator_llm_runs` 过滤逻辑 |
| 工具结果太大 | offload 阈值、FilesystemBackend、checkpoint 大小 |
| MCP 握手慢/重复 | 工具缓存是否生效、MCP 连接是否复用 |
| 外部 Skill 不生效 | `(item_id, commit_sha)`、校验状态、ref_count |

### 12.4 常用命令

```bash
# 基础设施
make infra-up
make infra-status
make infra-down

# 后端 / 前端
make server-local
make web
make dev-local
make server-logs
make stop

# 验证
make verify-quick
make test-unit
make test-agents
make test-tools
make test-api
make test-infra
make test-code-exec
make lint
make typecheck
make import-check

# 单测示例
uv run pytest tests/agents/test_base.py -v
uv run pytest tests/api -v -k chat
uv run pytest tests/tools -v -k "not timeout"
```

### 12.5 调试原则

1. **先定位层，再读代码**：API / 任务池 / Agent / 工具 / 存储，一次只怀疑一层。
2. **先看不变量，再看实现**：顺序、配对、幂等、隔离。
3. **先复现，再修改**：用单测或脚本固定失败场景。
4. **先看日志与 trace，再猜**：trace_id 是贯穿全链路的钥匙。
5. **改完必须验证**：至少跑相关模块测试 + 一条真实链路。

---

## 13. 每日打卡表

| Day | 日期 | 主题 | 完成 | 产出 | 疑问 |
| ---: | --- | --- | :---: | --- | --- |
| 1 | 12-03 | 环境与全景 | ☐ | | |
| 2 | 12-04 | 配置与日志 | ☐ | | |
| 3 | 12-05 | FastAPI 入口 | ☐ | | |
| 4 | 12-06 | Mongo/Redis | ☐ | | |
| 5 | 12-07 | BaseAgent | ☐ | | |
| 6 | 12-08 | Coordinator/DeepAgents | ☐ | | |
| 7 | 12-09 | P1 全链路追踪 | ☐ | | |
| 8 | 12-10 | ToolDef/适配器 | ☐ | | |
| 9 | 12-11 | client 模式 | ☐ | | |
| 10 | 12-12 | 工具能力矩阵 | ☐ | | |
| 11 | 12-13 | 大结果/code_exec | ☐ | | |
| 12 | 12-14 | Prompt 装配 | ☐ | | |
| 13 | 12-15 | 子 Agent/流式 | ☐ | | |
| 14 | 12-16 | 路由/Skill/MCP + P2 | ☐ | | |
| 15 | 12-17 | Chat 异步契约 | ☐ | | |
| 16 | 12-18 | 多入口对比 | ☐ | | |
| 17 | 12-19 | 告警分析 | ☐ | | |
| 18 | 12-20 | 巡检生命周期 | ☐ | | |
| 19 | 12-21 | Executor 调度 | ☐ | | |
| 20 | 12-22 | 后台 Handler | ☐ | | |
| 21 | 12-23 | P3 故障演练 | ☐ | | |
| 22 | 12-24 | 质量风险 | ☐ | | |
| 23 | 12-25 | 工单系统 | ☐ | | |
| 24 | 12-26 | Eval 后端 | ☐ | | |
| 25 | 12-27 | 前端基础设施 | ☐ | | |
| 26 | 12-28 | 前端业务页面 | ☐ | | |
| 27 | 12-29 | 测试体系 | ☐ | | |
| 28 | 12-30 | P4 端到端 | ☐ | | |
| 29 | 12-31 | 架构复盘 | ☐ | | |
| 30 | 01-01 | 答辩与总结 | ☐ | | |

---

## 14. 附录

### 14.1 术语表

| 术语 | 含义 |
| --- | --- |
| Coordinator | 协调器 Agent，负责理解任务、调工具、派发子 Agent、汇总结果 |
| Subagent | 子 Agent，接收 `task` 派发，只回传最终文本 |
| Harness | 旁路图：SOP、巡检、Agent 助填等不直接走主对话链路的编排 |
| ToolSpec / ToolSourceMeta | 工具能力元数据，Prompt 与工具实例的共同来源 |
| Offload | 把大工具结果写到文件系统，避免进 checkpoint |
| Trace | 一次运行的可观测链路，关联 Langfuse 与 request_logs |
| Session | 一段对话/任务的会话标识，可包含多个 trace |
| YJob | 后台任务 worker 体系 |
| MCP | Model Context Protocol，工具/服务暴露协议 |
| Skill | 可复用的领域知识/操作说明，分内置与外部 |
| Triage | 对扫描结果做分级/归类，决定是否升级处理 |

### 14.2 Wiki 阅读顺序

1. `wiki/INDEX.md`
2. `wiki/agents/INDEX.md` → `orchestration.md` → `routing.md` → `subagents.md` → `prompt-assembly.md` → `harness-graphs.md`
3. `wiki/api/INDEX.md` → `chat-send-flow.md` → `agent-async-run-flow.md` → `alert-analysis-flow.md`
4. `wiki/executor/INDEX.md` → `dispatch-model.md` → `inspection-run.md` → `inspection-auto-adoption.md` → `trace-recovery.md` → `langfuse-trace-collect.md` → `langfuse-trace-cleanup.md` → `mongo-execution.md`
5. `wiki/services/INDEX.md` → 按业务子目录
6. `wiki/tools/INDEX.md` → `client-pattern.md` → `execution-pipeline.md` → `code-exec-sandbox.md`
7. `wiki/infra/INDEX.md` → `config-resolution.md` → `mcp-verification-state.md` → `langfuse-trace-stitching.md`
8. `wiki/models/INDEX.md` → 按需

### 14.3 建议产出目录

```text
notes/
├── day01-startup.md
├── day03-endpoint-map.md
├── day08-custom-tool/
├── tool-capability-matrix.md
├── project1-request-trace.md
├── project3-async-state-machine.md
├── project4-*.md
├── final-summary.md
└── learning-log.md
```

### 14.4 学习完成后的下一步

1. **纵向深入**：选一个业务域（告警/巡检/质量风险）做到能独立接需求。
2. **横向扩展**：研究 LangGraph 高级特性（checkpoint、interrupt、subgraph、并行）。
3. **稳定性**：补齐并发、幂等、故障恢复、压测与容量规划。
4. **可观测性**：完善 trace/metrics/log 三件套，建立 SLO。
5. **架构演进**：评估工具协议（MCP）、多租户、模型路由、成本控制的改进空间。

---

> 最后提醒：这份计划的重点是「每天有一条可验证的链路」，而不是「读完所有文件」。如果某天时间不够，优先完成代码走读与自测问题，笔记可以次日补。坚持 30 天，你会从「看得懂」进入「改得动、定位得快」。
