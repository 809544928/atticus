---
summary: 业务逻辑层：外部 skill 引入与校验、巡检任务规则与生命周期、告警预验真、质量风险扫描与 Langfuse 可观测性，按子域聚合规则与协议。
hash: c7d9d6e6953410e8d96d48fb2e5158c46f775242612a3412a349e1475e1bd042
---
# INDEX: services

## Module Summary

业务逻辑层。覆盖外部 skill 引入与可用性、巡检任务规则与生命周期、告警预验真，以及质量风险与 Langfuse 可观测性。这一层承载真正的业务规则（auto-adoption 阈值、freeze 提醒、verifier 跳过、scan 自反馈环规避），单读 service 文件大多看不到完整规则——索引按子域聚合。

## Modules

| Module ID | Summary | When To Read |
| --- | --- | --- |
| `services/external-skill` | 外部 SKILL.md 引入与可用性：跨服务生命周期 + 两层校验，fail-closed 终态。 | 修改 skill 引入流程、ref_count、校验规则；排查 skill 状态。 |
| `services/inspection` | 巡检任务规则：生命周期与 Yjob 双 job 同步、自动采纳/劣化判定、冻结提醒；scheduled 与 burst 同类入采纳漏斗，manual 为试跑边界。 | 修改巡检规则、自动采纳口径、提醒升级链；解释巡检行为不一致。 |
| `services/alert` | 告警预验真：规则化 verifier 短路 RCA，三态结果注入 prompt。 | 新增/修改 verifier、调整 RCA 短路条件。 |
| `services/quality-risk` | 质量风险扫描 + Langfuse 指标：两阶段扫描、trace→InfluxDB、实时指标 REST 代理、读侧口径。 | 修改 anomaly 类型、metric 口径、dashboard 数据源。 |
