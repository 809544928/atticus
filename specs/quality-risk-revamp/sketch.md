**Workspace**: `quality-risk-revamp`
**Created**: 2026-04-17
**Input**: 用户描述: "重做质量分析功能：1. 为 Langfuse 分析单独做一个 Agent；2. 不再逐条分析，先粗筛再统一分析出一份报告；3. 解决大 trace 获取失败问题；4. 前端跟随适配"

---

## 目标

重构质量分析（quality-risk）功能，从"逐条 trace/session 各跑一次 Agent 各出一份报告"改为"代码粗筛 + 单 Agent 三阶段分析（内部 Triage → 深度分析 → 写报告），每次扫描产出一份综合报告"。同时彻底解决大 trace 导致 Langfuse `GET /traces/{id}` 返回 500 的问题（通过 tRPC 内部端点替代）。

## Langfuse 访问层（决策已定）

本期使用**双路访问**，按场景分离：

| 场景 | 端点 | 认证 | 理由 |
|------|------|------|------|
| 扫描 trace/observation 列表 | 公开 API `GET /api/public/traces` / `GET /api/public/observations` | Basic Auth（API Key） | 定时任务要极稳定；公开 API 已在生产跑通 |
| Agent 拿 trace 全貌 | tRPC `traces.byIdWithObservationsAndScores` | Session Cookie（管理员账号） | 一次返回 trace + 所有 observations 骨架（服务端已裁 input/output），大 trace 可用 |
| Agent 拿单条 observation 详情 | tRPC `observations.byId` | Session Cookie | 含完整 input/output，供深度分析 |

**tRPC 路线的前提与风险**（已确认）：
- 管理员账号**不退出**，session token 活跃不过期
- Langfuse 域名本身受企业内网权限控制，session token 泄露不会扩大影响
- Session token 和 project id 存配置中心，可动态刷新
- 本期**不做 fallback 机制**：session token 失效视为运维故障直接告警

## 推荐方案

### 整体流程

```
Phase 1: 扫描 + 规则粗筛（合并为一步，流式处理）
  collect_candidates(start, end, config)
  - 分页遍历 Langfuse traces（保留 self_trace_ids 排除机制）
  - 边扫边应用绝对阈值判定 + session 成本累加
  - 分页遍历 long SPAN observations
  - finalize 阶段应用聚合 / 去重 / 严重度排序 / 数量上限 / 黑名单
  → ScanResult { candidates: list[CaseSummary], total_traces_scanned, stats }

Phase 2: Langfuse Analyst Agent（单 Agent 三阶段 prompt）
  输入 candidates（由 Phase 1 产出）
  - Stage A（内部 Triage）：对每个 candidate 用 langfuse_get_trace 看概览
                           调用 record_triage_result(worthy_cases, dropped_cases)
                           落下审计痕迹（工具调用日志即是审计来源）
  - Stage B（深度分析）：对 worthy_cases 基于 Stage A 骨架定位可疑 observation，
                         用 langfuse_get_observation 看完整 input/output
  - Stage C（产出报告）：调用 write_report 保存综合 Markdown 报告

Phase 3: 持久化
  - 综合报告写入 reports 集合（report_type=quality_risk, ticket_id=scan_id）
  - Analyst Agent 一次 request_log（source=quality_risk, ticket_id=scan_id）
    metadata = stats + candidates 摘要 + 从 record_triage_result 工具调用抽取的 triage 结果
  - 扫描批次视图 = Analyst request_log.metadata + reports（不新建集合）
```

**为什么合并 Triage 和 Analyst？**
- Triage 探查 trace 得到的上下文可直接复用到深度分析，避免重复工具调用
- 节省一轮 system prompt + 中间 JSON 序列化开销
- `record_triage_result` 工具调用替代独立 Agent 的结构化输出，同样达到可观测/审计效果

**为什么扫描 + 粗筛不交给 Agent？**
- 数据量大（上千 trace）直接塞进 context 会 token 爆炸
- 阈值判定、session 成本累加是确定性逻辑，LLM 做不稳定且浪费
- `stats`（Dashboard 依赖）需要可靠的计数，代码保证 > Agent 保证
- 确定性交给代码 + 推理交给 Agent，各司其职

### 扫描 + 粗筛规则（Phase 1）

`collect_candidates` 内部按以下规则层次产出候选 `CaseSummary` 列表：

1. **绝对阈值**（来自 `quality_risk_thresholds` 配置）：
   - trace 耗时 > 300s → `LONG_TRACE`
   - trace 成本 > $7 → `HIGH_COST_TRACE`
   - session 总成本 > $14 → `HIGH_COST_SESSION`
   - SPAN 耗时 > 60s → `LONG_TOOL_CALL`
2. **self_trace_ids 排除**：扫描阶段就地跳过带 `quality_risk` tag 的 trace
3. **同 session 聚合**：命中阈值的 trace 若属同一 session → 合并为一个 session 级候选
4. **同 trace 合并**：同一 trace 触发多类阈值 → 合并为一个候选，保留全部 `risk_types`
5. **严重度排序**：CRITICAL > WARNING，按指标超阈比例次级排序
6. **数量上限**：候选数上限由配置控制（默认 20），超出则按严重度截断
7. **黑名单排除**：`agent_name` / `user_id` 黑名单（通过 `quality_risk_thresholds` 配置扩展）

**设计取舍**：扫描和粗筛合并为一步（流式处理），不保留全量 trace 骨架，减小内存占用。相对规则（top-N / p95 等）作为后续优化，本期不做。

### 大 trace 解决方案（tRPC 路线）

**已验证**（Langfuse v3.160.0 生产环境实测）：

公开 API（Basic Auth）：
- `GET /traces/{id}` 对大 trace 返回 500（`Observations in trace are too large: 80MB`）→ **弃用**
- `GET /traces?fromTimestamp=...` 列表扫描 → **可用，不含 observations 大字段**
- `GET /observations?fromStartTime=...` 列表扫描 → **可用，生产已验证**
- `orderBy` / `fields` 参数 → **❌ 静默忽略**

tRPC 内部端点（Session Cookie）：
- `traces.byIdWithObservationsAndScores`（大 trace `a8b1e9...`，605 obs）→ **✅ 1.37MB / 697ms**，服务端已裁 observations 的 input/output/metadata（仅保留骨架含 latency/cost/level/parent）；trace 顶层 input/output 保留完整需客户端裁剪
- `traces.byIdWithObservationsAndScores`（小 trace，85 obs）→ **✅ 1.64MB / 200ms**，同上；说明 payload 大小和 obs 数量非线性相关，更取决于 trace.output 大小
- `observations.byId`（GENERATION 类型）→ **✅ 397KB**，含完整 input 392KB，需客户端裁剪
- `timestamp` 参数 → **可省略**（不传时服务端全分区扫描，仍可用）

**影响**：
- Agent 工具层**必须** trim trace.input/output/observations[].input/output/metadata 三类大字段，截断到 8000 字符并加 `_truncated` / `_original_size` 元数据
- 不需要 trace 大小分支策略（tRPC 对大小 trace 行为一致），Agent 心智简化
- 不需要 `langfuse_list_observations` 分页工具（一次拿全部）

**Agent 探索策略**（简化版）：
1. `langfuse_get_trace(trace_id)` 一次拿到 trace 元数据 + 全部 observations 骨架（含 latency/cost/level/parent/toolCallNames 等指标）
2. Agent 在这份骨架上做客户端排序/过滤找可疑 observation
3. 对可疑 observation 调 `langfuse_get_observation(observation_id, trace_id)` 看完整 input/output

**后续可选升级路径**（本次不做）：若 tRPC 也成瓶颈，可引入 Langfuse PostgreSQL 直连，Agent 工具层不动。

## 改动点

### 后端：新建文件

- **`tools/langfuse_query/client.py`** — Langfuse 访问客户端（按 `CLAUDE.md` 的 HTTP Client 规范）
  - `LangfuseClient` 类，封装双路访问：
    - 公开 API 方法：`list_traces(start, end, ...)`、`list_observations(start, end, ...)`（Basic Auth）
    - tRPC 方法：`trpc_get_trace_with_observations(trace_id)`、`trpc_get_observation(observation_id, trace_id)`（Session Cookie）
  - 共享 `httpx.AsyncClient`、连接池、`@with_retry` 指数退避重试
  - 配置来源：
    - 公开 API：沿用现有 `dynamic_settings.langfuse_host` / `langfuse_public_key` / `langfuse_secret_key`
    - tRPC：新增 `dynamic_settings.langfuse_admin_session_token` / `langfuse_project_id`
  - Singleton factory：`get_langfuse_client()`
  - **内置字段裁剪**：tRPC 方法返回前统一 trim `input`/`output`/`metadata`（默认 8000 字符）

- **`agents/endpoints/langfuse_analyst.py`** — Langfuse Analyst Agent（唯一的 Agent）
  - 继承 `CoordinatorBaseAgent`，`_build_subagents` 返回空列表
  - 工具集：`langfuse_get_trace` + `langfuse_get_observation` + `record_triage_result` + `write_report`
  - 三阶段 prompt 指令（Triage → 深度分析 → 产出报告），详见下文 Prompt 要点

- **`models/quality_risk_schemas.py`** — 新增模型（纯 Pydantic，内存/API 响应用，不对应独立集合）
  - `QualityRiskScan`：API 响应的扫描批次视图（`scan_id`、`scan_start`、`scan_end`、`anomaly_stats`、`candidates`、`triage_result`、`report_id`、`status`、`created_at`）——由 Analyst request_log.metadata + reports 组合而来
  - `TriageResult` / `TriageCase`：`record_triage_result` 工具的入参 schema（worthy_cases / dropped_cases）
  - `CaseSummary`：Phase 1 产出的 case 摘要（喂给 Analyst Agent 的单元结构，含 ticket_id、risk_types、Langfuse URL、关键指标）
  - `ScanResult`：`collect_candidates` 返回值（candidates 列表 + total_traces_scanned + stats）

### 后端：重写文件

- **`tools/langfuse_query/tools.py`** — 完全重写，**两个**核心工具 + 一个 triage 打点：
  1. **`langfuse_get_trace(trace_id)`** — 调用 tRPC `traces.byIdWithObservationsAndScores`：
     - 返回结构：`{ trace: {...}, observations: [...], scores: [...] }`
     - 服务端已裁 observations 的 input/output/metadata（只给骨架）
     - 客户端额外裁剪：
       - `trace.input` / `trace.output`：截断到 8000 字符 + `input_truncated` / `input_original_size` 等元数据
       - `trace.metadata`：截断到 2000 字符
     - observations 骨架字段保留：`id`、`name`、`type`、`parentObservationId`、`startTime`、`endTime`、`latency`、`level`、`statusMessage`、`model`、`usage`、`calculatedTotalCost`
     - **trace 大小不分支**：无论 85 条还是 605 条 observations，同一策略（服务端裁剪后 payload 都在 1-2MB 内可控）
     - 返回前排序：observations 按 `startTime` 升序（保留原始时序，Agent 可自行找 latency top-N）
     - 为降低 Agent context 压力，若 observations 数 > 200，返回时可额外附上 `top_slow` / `top_cost` 索引（从骨架里挑，无需额外请求）
  2. **`langfuse_get_observation(observation_id, trace_id)`** — 调用 tRPC `observations.byId`：
     - `input`/`output` 截断到 8000 字符 + `input_truncated` / `input_original_size` / `output_truncated` / `output_original_size`
     - `metadata` 截断到 2000 字符
     - `trace_id` 用于 tRPC 入参构造，不对外暴露
  3. **`record_triage_result(worthy_cases: list[TriageCase], dropped_cases: list[TriageCase])`** — 轻量打点工具：
     - 接收结构化入参原样返回，不执行副作用
     - 真实价值在于工具调用进入 `request_log` 对话轨迹，便于从轨迹中抽取 triage 审计数据
     - `TriageCase` 包含：`ticket_id`、`category`、`reason`

**被删除的旧工具**：
- `langfuse_list_observations`（原设计用公开 API 翻页拿骨架） → tRPC `traces.byIdWithObservationsAndScores` 已一次性拿全
- `langfuse_get_session`（session 维度分析不在本期范围，Phase 1 已把 session 聚合为单 case）

- **`services/quality_risk_scan.py`** — 核心重写：
  - 删除 `_process_one_group`（逐组 Agent 模式）
  - 删除 `_build_agent_query`（旧的单 trace/session query 构建）
  - 删除 `_run_single_target`（不再支持单 target 模式）
  - 删除 `anomaly_ticket_id` / `_group_anomalies`（不再按 trace/session 分组）
  - 保留并复用：`build_langfuse_url`、`_TZ_SH` 等
  - 新增 Analyst Agent 调用逻辑（直接实例化 `LangfuseAnalystAgent`，不走 `get_agent_for_request`）
  - 新增 `_build_analyst_query()`：把 `ScanResult` 序列化为 Agent 的初始消息（candidates 列表 + stats + 分析指令）
  - `run_quality_risk_scan()` 流水线：`collect_candidates` → `LangfuseAnalystAgent.run` → persist
  - 新增 `QualityRiskScan` 记录持久化（通过 request_log.metadata + reports 组合）
  - 从 Analyst 运行产生的消息轨迹中抽取 `record_triage_result` 工具调用入参 → 写入 `metadata.triage_result`
  - **保留 `langfuse_extra_tags=["quality_risk"]`**：Analyst run context 打 `quality_risk` tag，以便 self_trace_ids 机制下次扫描时排除

- **`services/quality_risk_service.py`** — 大幅重写：
  - **删除** `scan_anomalies()`（拆分阶段不再需要）
  - **删除** `_fetch_trace_anomalies()` / `_fetch_long_tool_observations()`（阈值判定分散，逻辑并入 `collect_candidates`）
  - **删除** `fetch_trace_detail()` / `fetch_session_traces()`（依赖会 500 的 `GET /traces/{id}`）
  - **删除** `detect_anomalies_for_trace()` / `detect_anomalies_for_session()` / `_detect_trace_anomalies_with_cost()`（不再支持单 target）
  - **新增** `collect_candidates(start, end, config) -> ScanResult`：
    - 通过 `LangfuseClient`（公开 API 方法）分页流式遍历 traces + observations
    - 应用绝对阈值 + session 成本累加
    - finalize 阶段应用聚合/去重/排序/截断/黑名单
    - 产出 `ScanResult { candidates: list[CaseSummary], total_traces_scanned, stats }`
  - **保留** `_fetch_self_trace_ids()` / `_get_thresholds()` / `_parse_langfuse_datetime` 等辅助函数
  - **迁移** `_get_langfuse_api_base()` 的逻辑到 `LangfuseClient`（外部调用方不直接拼 URL）

### 后端：修改文件

- **`agents/prompt_template/tool_assembly.py`** — `BIZ_BASED_TOOL_SOURCES` 去掉 `LANGFUSE` 常量引用；`assemble_tools` 保留 `LANGFUSE` 分支（供内部 Agent 显式声明使用）
- **`agents/routing/static_router.py`** — 保持不变（Analyst Agent 不通过 static_router 路由，由 `quality_risk_scan.py` 直接实例化）
- **`api/quality_risk/routes.py`** — 在现有路由基础上**新增**：
  - `GET /scans` — 扫描批次列表（分页）
  - `GET /scans/{scan_id}` — 批次详情（含综合报告 + 原始异常数据）
  - 现有 `GET /stats` 适配：返回值仍用于 Dashboard 卡片 + 趋势图，但内部改为基于 `request_logs` 中 Analyst log 聚合（而非 reports 行数）
  - 现有 `/viewers`、`/targets/*`、`/reports*`、`/actions*` 保持不变
- **`executor/handlers/quality_risk_handler.py`** — 适配新 `run_quality_risk_scan` 签名：
  - 去掉 `target_id` 参数支持
  - 扫描频率、`lookback_hours`、`end_time_back_minutes` 等参数**保持不变**

### 前端

- **`frontend/src/pages/dashboard/index.tsx`**（quality_risk Tab）
  - 列表从"逐条异常报告"改为"扫描批次"维度（新增列：扫描时间、异常总数、筛选后数量、报告状态）
  - 点击批次 → 打开 Drawer 展示综合报告（Markdown 渲染）
  - **兼容旧报告**：表格中仍可显示历史的逐条报告（通过 `ticket_id` 格式或扫描批次关联性识别，作为"历史数据"小标签展示）
  - 讨论功能：Drawer 内的讨论入口 `ticketId` 改为 `scan_id`，复用现有 `getQualityRiskDiscussHistory` 接口（后端 chat 侧无需改动）
  - 统计卡片适配新的 stats 接口字段
- **`frontend/src/resources/dashboard.ts`**（`QualityRiskResource`）
  - 新增 `getScans(params)` → `GET /quality-risk/scans`
  - 新增 `getScanDetail(scanId)` → `GET /quality-risk/scans/{scan_id}`
  - 现有 `getStats` 保持，返回结构适配
- **`frontend/src/resources/chat.ts`** — 无需改动（`getQualityRiskDiscussHistory` 仅 `ticketId` 语义变化）

### Chat / Discuss 相关（保持不变）

- `api/chat/chat.py`、`api/chat/chat_history.py`、`api/chat/share.py` 中 `quality_risk_discuss` 相关代码**不动**
- `ticket_id` 语义从 `trace_id/session_id` 改为 `scan_id`，由前端传入，后端透传，无需后端改动

### 保持不变

- `infra/report_store.py` — report 模型兼容，`report_type` 统一用 `quality_risk`
- `infra/quality_risk_store.py`（risk actions）
- `infra/risk_control_cache.py`
- `pages/risk-control/` — 风控台不变
- 旧的 `quality_risk` 报告在前端作为"历史逐条报告"正常展示

## 数据库集合设计（仅复用现有集合，不新增）

### `reports`（现有，复用）
- `report_type=quality_risk`
- 新报告：`ticket_id=scan_id`，`content` 为综合 Markdown 报告
- 旧报告：`ticket_id=trace_id/session_id`，保留不动

### `request_logs`（现有，复用）— 作为扫描批次元数据载体

一次扫描只写 **1 条** `request_log`（Analyst Agent），挂 `source=quality_risk`、`ticket_id=scan_id`：

**Analyst Agent log 的 metadata**：
```
{
  "scan_id": "...",
  "scan_start": "...",
  "scan_end": "...",
  "anomaly_stats": { long_traces, long_tool_calls, high_cost_traces, high_cost_sessions, total },
  "total_traces_scanned": 3200,
  "candidates": [
    {"ticket_id": "...", "risk_types": ["..."], "langfuse_url": "...", "key_metric": {...}}
  ],
  "triage_result": {
    // 从 record_triage_result 工具调用的入参抽取
    "worthy_cases": [{"ticket_id": "...", "category": "...", "reason": "..."}],
    "dropped_cases": [{"ticket_id": "...", "reason": "..."}]
  },
  "report_id": "..."   // Analyst 写完报告后回填
}
```

**刻意不放的**：
- 原始全量 anomaly 列表（只放计数 + 规则粗筛后的 candidates 摘要）
- 每条 candidate 的完整 trace 数据（Analyst 自己按需拉取）
- 被 drop 的 case 只保留 `dropped_cases` 摘要，不展开

目标：单条 `request_log.metadata` 控制在几 KB 量级（主要开销是 candidates 和 triage_result，各 20 条以内，每条百来字节）。

## 新 API 设计

```
GET  /atticus/quality-risk/scans
     - query: startTime, endTime, page, pageSize
     - response: { scans: [QualityRiskScan], total }
     - 实现：query request_logs where source=quality_risk，按时间倒序分页
             每条 log 组合 metadata 即是 QualityRiskScan 摘要

GET  /atticus/quality-risk/scans/{scan_id}
     - response: {
         scan: QualityRiskScan,          // Analyst log.metadata（含 candidates + triage_result）
         report: { ... }                  // reports where ticket_id=scan_id
       }
     - 实现：并行查 Analyst log + report

GET  /atticus/quality-risk/stats    （现有，内部实现调整）
     - 聚合来源：request_logs 的 Analyst log.metadata.anomaly_stats
     - 趋势图：按天 group by Analyst log
```

## Langfuse Analyst Agent Prompt 要点

Agent 按 **三阶段** 工作，prompt 中明确要求按顺序完成：

```
角色：Langfuse 质量分析专家，分析 AI Agent 运行质量异常

输入：一组经过规则粗筛的 candidates（trace_id/session_id、risk_types、关键指标、Langfuse URL）

领域知识：
- 常见异常模式：工具调用死循环、LLM 重试风暴、prompt 过大导致高成本、
  外部 API 超时传导、token 用量失控
- 归因方法论：
  - 耗时异常 → 找 top-N 耗时 span → LLM 慢还是工具慢
  - 成本异常 → 看 generation token 分布 → prompt 大还是轮次多
  - 工具超时 → 具体哪个外部调用 → 是否可重试/可优化

工作流程（严格按三阶段）：

=== Stage A: Triage（内部分诊，轻量） ===
- 对每个 candidate 用 langfuse_get_trace 看一眼概览
  - 返回值含 trace 元数据 + 全部 observations 骨架（含 latency/cost/level/parentObservationId/model）
  - observations 骨架按 startTime 升序；若总数 > 200，工具会附带 top_slow/top_cost 索引帮你快速定位
- 在骨架上判断：
  - 是否有 level=ERROR 的 observation
  - 最慢的几条 observation（按 latency 排序）
  - 最贵的几条 observation（按 calculatedTotalCost 排序）
  - 链路结构（parentObservationId 形成的树）是否有明显深链/循环
- **禁止**在此阶段用 langfuse_get_observation 深入单条 input/output
- 判断每个 case 的归属：
  - worthy：多个异常叠加 / CRITICAL / 有 error observation / 指标严重超阈
  - dropped：明显的重复/已知问题 / 指标刚超阈且无伴随异常 / 明显误报
- 本阶段结束时**必须**调用一次 record_triage_result(worthy_cases, dropped_cases)
  入参格式：
  {
    "worthy_cases": [{"ticket_id": "...", "category": "latency|cost|tool_timeout|...", "reason": "..."}],
    "dropped_cases": [{"ticket_id": "...", "reason": "..."}]
  }

=== Stage B: 深度分析 ===
- 仅针对 worthy_cases 深入
- 基于 Stage A 在骨架上定位的可疑 observation，用 langfuse_get_observation(observation_id, trace_id) 看完整 input/output
- input_truncated=true 本身就是分析线索（内容过大，往往是 prompt 膨胀或工具返回巨大），可结合 input_original_size 做定性判断
- 复用 Stage A 已经看过的骨架数据，避免重复调用 langfuse_get_trace

=== Stage C: 产出报告 ===
调用 write_report 保存报告，Markdown 格式：

# 质量风险分析报告
## 扫描概况（时间窗、扫描总数、异常总数、深度分析数）
## 异常分析
### 1. 耗时异常（N 个 case）
#### Case 1: trace xxx - Agent "abc" 运行 X 分钟
- 原因分析 / 关键调用链 / Langfuse 链接
### 2. 成本异常（M 个 case）
...
## 已排除 case 概览（可选）
## 综合建议

```

## 验证方式

### 单元/集成验证

1. **大 trace 不再 500**
   - 对已知大 trace（如 `a8b1e90afc064e544ac407192a625a2e`，605 obs）调用新的 `langfuse_get_trace` 工具，应成功返回 trace 元数据 + 全部 605 条 observations 骨架
   - 工具返回的 JSON 单次体积应 ≤ 2MB（tRPC 返回本身 ~1.37MB，加客户端裁剪 trace.input/output 后应更小）
   - 调用 `langfuse_get_observation(observation_id, trace_id)` 查单条 GENERATION 类 observation，应返回含截断标记的详情（input/output ≤ 8000 字符，`input_truncated=true` 且 `input_original_size` > 8000）
   - 对小 trace（85 obs）调用 `langfuse_get_trace`，同样成功返回全部 observations 骨架
   - **Session token 失效场景**：故意填错 session token 调用，应返回明确错误（非静默失败），Agent 层捕获后在报告中标明"Langfuse 访问异常"而非空报告

2. **扫描 + 粗筛（collect_candidates）**
   - 构造 mock Langfuse 响应：同 session 多 trace → 聚合为 1 case；同 trace 多 risk_type → 合并；数量超过上限 → 按严重度截断；黑名单命中 → 跳过
   - 验证 `ScanResult.stats` 计数与命中的阈值类型对应

3. **扫描流水线**
   - 通过 executor 手动触发一次 `QualityRiskScanJob`（已有 trigger），验证：
     - `collect_candidates` 通过 `LangfuseClient` 公开 API 方法正常返回 `ScanResult`
     - Analyst Agent 依次调用 `langfuse_get_trace`（tRPC） → `record_triage_result` → `langfuse_get_observation`（tRPC） → `write_report`
     - `request_logs` 写入 1 条 Analyst log，`metadata.triage_result` 能正确从 tool call 抽取
     - `reports` 写入综合报告一条

### 端到端验证

4. **综合报告质量**：报告按异常类别组织，每个类别下有具体 trace 引用、Langfuse 链接、改进建议
5. **前端展示**：
   - Dashboard quality_risk Tab 显示扫描批次列表
   - 点击批次可查看综合报告
   - 讨论功能可用（`ticketId=scan_id`，历史消息正确拉取）
6. **旧数据兼容**：历史的逐条 `quality_risk` 报告仍能通过现有 `/reports` 列表查询到并正常打开

### 回归验证

7. **通用 Coordinator Agent 不受影响**：去掉 `BIZ_BASED_TOOL_SOURCES` 中的 `LANGFUSE` 后，其他业务线（alert-analysis、inspection 等）正常运行
8. **self_trace_ids 排除机制**：新产生的 Analyst Agent trace 被打上 `quality_risk` tag，下一轮扫描时被正确排除

## 已知技术风险与假设

- **tRPC 契约稳定性**：`traces.byIdWithObservationsAndScores` / `observations.byId` 是 Langfuse 内部接口，升级可能破坏。缓解：Docker 单机部署版本受控，升级前先回归测试这两个端点；必要时在 `LangfuseClient` 内做响应字段兼容层
- **Session Token 运维**：管理员账号不退出就不过期，但仍可能因手动登出 / 会话清理失效。缓解：Token 存配置中心可动态刷新；失效时明确告警（不做自动 fallback）
- **Analyst Agent 的 context 大小**：单 Agent 三阶段要在一次对话中完成 Stage A（N 个 trace 骨架）+ Stage B（若干深入探索）+ Stage C（写报告）。假设 candidates ≤ 20、worthy ≤ 10、总工具调用 ≤ 60 轮，主流 LLM 的 200K context 足够。大 trace 骨架（605 obs 约 1MB）占 context 明显，必要时在工具层对骨架做二次裁剪（如 observations > 500 时只返回前 N 条 + top_slow + top_cost + errors）
- **Agent 跳过 Stage A 的风险**：Analyst 可能不按指令直接跳到 Stage B。缓解：prompt 中强制要求，以及在实现层检查 `record_triage_result` 是否被调用，若未调用则在 metadata 中标记并告警（不中断流程）
- **旧报告与新报告的 UI 区分**：前端需根据 `ticket_id` 格式或 `scan_id` 关联性识别历史逐条报告，具体 UI 表现可在实现时定
