---
type: term
summary: 质量风险链路核心枚举：RiskType(异常类型/去重锚点)、RiskLevel、ScanStatus、RiskActionType，及两段式扫描流水线契约
sources:
- src/atticus/models/quality_risk_schemas.py#RiskType
- src/atticus/models/quality_risk_schemas.py#RiskActionType
- src/atticus/models/quality_risk_schemas.py#ScanStatus
- src/atticus/models/quality_risk_schemas.py#TriageCase
- src/atticus/models/quality_risk_schemas.py#CaseSummary
links:
- models/chat-blocked-reason.md
hash: 5e788121864712334c2fa53810afc866851398ae24390738427bed14eee0b8fd
---
质量风险（quality risk）链路的核心枚举与跨模块契约。这些枚举不是普通字段，它们决定了扫描流程的状态流转、候选去重的桶标签，以及风控动作能作用到的对象类型。

## RiskType — 异常类型，同时是去重锚点

`RiskType` 既用于标注单条异常（`AnomalyItem.risk_type`），也作为 Stage A 候选去重的**静态桶标签**（`TriageCase.category`）。取值：`long_trace`、`long_tool_call`、`long_generation`、`high_cost_trace`、`high_cost_session`、`trace_failed`、`user_behavior`。

关键语义：`TriageCase.category` 必须对齐 `RiskType` 取值，但它**只是 Stage A 的去重锚点，不是最终业务分类**。Analyst Agent 把同一 category 的多个候选折叠到一个 representative（其余进入 `same_category_sample_ids`），避免对同类问题重复深入分析。

## RiskLevel — 仅两档

`warning` / `critical`。无 `info` 之类的更低档，候选只要进入流程即至少 `warning`。

## ScanStatus — 扫描批次状态

`pending` → `analyzing` → `completed`，异常分支 `failed`，以及无候选时的终态 `no_candidates`。注意 `QualityRiskScan` 不是独立 collection——它在 API 读取时由 Analyst 的 `request_log.metadata` + reports 现场组装（见类 docstring "NOT a standalone collection — assembled on read"），所以这个状态反映的是组装出来的批次视图，而非某条持久化记录的字段。

## RiskActionType — 风控动作的作用对象

`disable_inspection`（停用巡检任务）、`disable_agent`（停用 Agent）、`freeze_user`（冻结用户）。这是风控能施加的全部三类限制；`RiskActionLog` 是写入 `quality_risk_actions` 的审计记录，`permanent=True` 表示无过期时间，否则用 `start_time` / `expires_at` 界定生效窗口。`freeze_user` / `disable_agent` 的运行期效果对应到 chat 入口的 `BlockedReason.USER_FROZEN` / `AGENT_DISABLED`（见 [[models/chat-blocked-reason.md]]）。

## 扫描流水线契约

两段式：Phase 1 `collect_candidates` 产出 `ScanResult`（含 `CaseSummary` 候选列表、`dropped_by_cap` 被上限/黑名单裁掉的数量、`AnomalyStats` 统计）；Stage A 由 Analyst Agent 调 `record_triage_result` 工具回写 `TriageResult`（`worthy_cases` / `dropped_cases`）作为审计。`CaseSummary.ticket_id` 是稳定标识（trace_id 或 session_id），`severity_score` 越高越严重，用于排序。
