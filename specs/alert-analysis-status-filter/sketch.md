**Workspace**: `alert-analysis-status-filter`
**Created**: 2026-07-10
**Input**: 用户描述: "/sketch 告警分析页面在反馈状态后新加个搜索条件：全部/已分析/未分析"

---

## 目标

在告警分析页面（`/alert-analysis`）现有“反馈状态”筛选后新增“分析状态”筛选：

- `全部`：不按分析状态过滤
- `已分析`：仅展示已有分析报告的工单
- `未分析`：展示无分析报告或分析仍在进行中的工单

筛选应参与服务端分页，避免只过滤当前页导致总数和分页不准确。

## 推荐方案

前端新增独立 `analysisFilter` 状态，与现有 `feedbackFilter` 并列：持久化到 localStorage、切换时重新请求第一页、请求 `/atticus/alert-analysis/tickets` 时透传。

后端在 `list_alert_tickets` 增加 `analysisFilter=all|analyzed|not_analyzed` 参数。筛选口径是“是否已产出完整分析结果”：

- `已分析`：存在完整告警分析报告（`done`）
- `未分析`：分析仍在进行或从未发起分析（`pending + none`）

为保证 Rhino 服务端分页和 `total` 正确，不能拉取当前页后再在 Atticus 本地过滤。应先从 Atticus 查询时间窗内“已分析 ticket ID 集”，再与反馈筛选产生的 ticket ID 集做集合运算，最终通过 Rhino 已有的 `ticketIds` / `excludeTicketIds` 参数完成过滤和分页：

- 正向条件（`已反馈`、`已分析`）之间取交集
- 负向条件（`未反馈`、`未分析`）之间取并集后排除
- 同时存在正向与负向条件时，先计算“正向交集 - 负向并集”，只传 `ticketIds`
- 仅有负向条件时传 `excludeTicketIds`
- 计算结果为空时直接返回空列表

`analysisFilter=all` 不追加分析状态约束。非法值按 `all` 处理，保持旧调用兼容。

## 关键探索发现

- 前端已有“反馈状态”筛选：`feedbackFilter = all | feedback | no_feedback`，位置在 `frontend/src/pages/alert-analysis/index.tsx` 的筛选栏。
- 后端 `/atticus/alert-analysis/tickets` 目前只支持 `feedbackFilter`，没有分析状态参数。
- `AlertAnalysisItem` 已有 `reportStatus?: done | pending | none` 字段，但本需求只做二元筛选，不要求列表回填该字段。
- 告警分析详情页已有细分状态口径：有 `traceId` 且无 `answer` 表示 pending；有报告正文表示 done。筛选层将 `pending + none` 统一归入“未分析”，列表详情仍可继续展示“分析中”。
- Rhino 的 `ticketIds` 与 `excludeTicketIds` 互斥，反馈状态与分析状态组合时必须先在 Atticus 完成集合运算，不能分别透传。

## 测试 TC 表

| TC ID | Given/When/Then | 预期结果 |
|-------|----------------|----------|
| TC-001 | 给定告警分析页已选择值班组，当分析状态选择“全部”并查询 | 请求参数包含 `analysisFilter=all` 或缺省等价，列表不按分析状态过滤 |
| TC-002 | 给定某些工单已有完整 `alert_report`，当选择“已分析”查询 | Rhino 仅返回已产出完整报告的工单，总数与分页结果一致 |
| TC-003 | 给定某些工单分析仍在进行、尚无完整报告，当选择“未分析”查询 | 列表包含这些 pending 工单 |
| TC-004 | 给定某些工单从未发起分析、无完整报告，当选择“未分析”查询 | 列表包含这些 none 工单 |
| TC-005 | 给定同时选择“已反馈/未反馈”和“已分析/未分析”，当点击查询 | 两个筛选条件同时生效，返回交集语义结果 |
| TC-006 | 给定用户切换分析状态筛选 | 当前页重置为第 1 页，筛选值写入 localStorage，刷新页面后恢复 |
| TC-007 | 来源: B线（后端参数兜底）给定 `analysisFilter` 传入非法值 | 后端按 `all` 处理，不报错、不影响原有查询 |
| TC-008 | 来源: B线（本地数据缺失）给定 MongoDB 无 reports/request_logs 命中 | 相关工单状态归为 `none`，`not_analyzed` 可命中 |

## 改动点

- [X] `frontend/src/pages/alert-analysis/index.tsx` — 新增 `AnalysisFilter` 类型、localStorage key、`analysisFilter` 状态、watch 触发查询；在“反馈状态”后新增“分析状态” Select，选项为 `全部/已分析/未分析`；`fetchTickets` 透传 `analysisFilter`。
- [X] `src/atticus/api/alert_analysis/routes.py::list_alert_tickets` — 新增 Query 参数 `analysisFilter`；在调用 Rhino 前合并反馈与分析筛选的正向/负向 ticket ID 集，生成互斥的 `ticketIds` 或 `excludeTicketIds`。
- [X] `src/atticus/infra/report_store.py::ReportStore` — 新增按时间窗查询已产出完整 `alert_report` 的 ticket ID 方法，作为“已分析”的唯一数据源。
- [X] `src/atticus/models/alert_analysis_schemas.py` — 无字段变更；保留现有 `reportStatus`，本需求不强制列表回填。
- [X] `tests/api/alert_analysis/` 或现有告警分析路由测试 — 覆盖 `analysisFilter` 三种合法值、非法值兜底，以及与 `feedbackFilter` 组合的交集语义。
- [X] `tests/infra/` — 覆盖已分析 ticket ID 查询的报告类型、内容非空、时间窗与空结果。

## 门禁

- [ ] [Gate] 运行告警分析 API 单测 → 验证 TC-001 至 TC-005、TC-007、TC-008
- [ ] [Gate] 运行 ReportStore 已分析 ticket ID 查询单测 → 验证 TC-002 至 TC-004、TC-008
- [ ] [Gate] 前端本地验证 `/alert-analysis`：分析状态 Select 展示在反馈状态后方，三种选项切换后请求参数正确、分页回到第一页、刷新后恢复筛选值
- [ ] [Gate] 静态代码扫描 → Blocker/High = 0（仅新引入 issue）
