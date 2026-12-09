---
type: flow
summary: 告警根因分析流程：首次分析与重分析入口、按 alertType 的模型路由、预验真 confirmed/not_confirmed 三分支短路、重分析的 Rhino 取数与 SOP 模板组装
sources:
- src/atticus/api/agent/run_routes.py#_run_in_background()
- src/atticus/api/agent/run_routes.py#_short_circuit_not_confirmed()
- src/atticus/api/agent/run_routes.py#_parse_trigger_time_ms()
- src/atticus/api/alert_analysis/routes.py#reanalyze_ticket()
- src/atticus/api/alert_analysis/routes.py#get_analysis_result()
links:
- api/agent-async-run-flow.md
- services/alert/pre-verification.md
hash: 52f6db744d9d626a6bb2f2609c279b2cbe5c95249d14fa60d24d0e5e246bd479
---
## Actors & 触发

- **Actor**：告警中心（alert center）自动派单、运营人员手动重分析。
- **入口**：
  - 首次分析走 `POST /atticus/agent/{agent_name}/run`，`from=alert_center`（`request_from` 经 `_resolve_source_from_request` 映射为 `source=alert_analysis`）。
  - 重分析走 `POST /atticus/alert-analysis/reanalyze`（`source=alert_reanalyze`），复用 `run_routes._run_in_background`。

两者都遵循 [[api/agent-async-run-flow]] 的提交-轮询机制；本卡聚焦告警特有的模型路由、预验真短路与重分析取数。

## 告警模型路由

当 source 为 `alert_analysis` 且调用方未显式指定 `model` 时，按 `payload.alertType`（兼容 `alert_type`）调 `resolve_alert_analysis_model(alert_type)` 选模型。重分析路径同样在缺省时按 Rhino 工单的 `alertType` 解析。解析出的 model 进 metadata 并传入背景任务。

## 预验真短路（Pre-verification）

仅在背景任务 `_run_in_background` 内、且满足全部条件时触发：配置开关 `alert_pre_verification_enabled` 打开、`source ∈ {alert_analysis, alert_reanalyze}`、payload 非空。

流程：从 payload 提取 `configName` / `appName`（多字段兜底）/ `alertType` / 触发时间，调 `pre_verify_alert(...)`。`_parse_trigger_time_ms` 把北京时间（字符串或 epoch 秒/毫秒）统一归一为 epoch ms；各 verifier 自行依据告警规则配置计算回溯窗口。

按验真结果分三支：

| VerificationStatus | 行为 |
| --- | --- |
| `confirmed` | 若 `alert_pre_verification_append_query_enabled` 打开，把验真证据 `to_prompt_block()` 追加到 query 末尾，再继续完整 Agent 分析 |
| `not_confirmed` | `_short_circuit_not_confirmed`：直接写一份"疑似误报"报告（摘要+验真详情+处置建议）到 ReportStore，更新 request_logs answer，`unregister_trace` 并提前返回，**跳过完整 Agent 分析** |
| 其它 / verifier 异常 | 吞掉异常（仅告警日志），继续完整 Agent 分析 |

短路写报告失败时回退到完整分析（不提前 return）。这是告警路径相对通用 Agent run 的关键差异：误报在跑昂贵的多 Agent 分析前被拦下。

## 重分析取数路径

`reanalyze_ticket` 在提交前做的取数与组装：

1. **风控前置**：`check_agent_disabled` 命中时直接返回错误码给前端，不写 request_logs / report（与首次分析在背景任务内处理不同）。
2. **取工单**：透传 Cookie（`X-Prod-Admin-Cookie` 或 `cookie` 头）调 `fetch_ticket_detail` 取 Rhino 工单项；取不到则报错返回。
3. **取告警详情**：`fetch_ticket_detail_raw` + `extract_alert_details_summary` 提炼证据文本（失败仅告警，不阻断）。
4. **组装 query**：`_reanalyze_payload_from_rhino_item` 用模板生成 query；工单 metadata 带 `sopLink` 时改用 SOP 模板（要求按指定 SOP 分析）。`alertConfigId` 写入 metadata 供背景任务预验真使用。

组装完成后与首次分析共用 `_run_in_background`，优先级 `PRIORITY_ALERT_ANALYSIS`。

## 结果读取

`GET /atticus/alert-analysis/result?ticketId` 的取数优先级：request_logs 存在且 answer 为空 → 判为 pending；否则取 reports 表最新 `alert_report` 内容；再退回 request_log。`version` 取该 ticket 的报告计数（至少为 1）。
