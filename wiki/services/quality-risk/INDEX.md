---
summary: 线上质量风险与 Langfuse 可观测性子域：两阶段扫描产报告、trace 落 InfluxDB 与实时指标读侧，含 self-feedback-loop 规避和 fire-and-forget 写副作用约束。
hash: c9f6d47615dc4cdf4c3c794b1ab8f0fbf6e05e8b4bc27bff23a75a25ec9105d2
---
# INDEX: services/quality-risk

## Module Summary

线上质量风险扫描与 Langfuse 可观测性子域：两阶段扫描（规则候选 → LLM Triage 出报告）、自反馈环规避、以及 Langfuse trace 落 InfluxDB + 实时指标 REST 代理 + 质量看板读侧的口径。容易踩的是 RiskType 同时承担去重锚点、scan 流水线 fire-and-forget 写 InfluxDB 不阻塞主链路、以及读侧的降级/delta 语义。

## Documents

| Doc ID | Summary | When To Read |
| --- | --- | --- |
| `services/quality-risk/scan-pipeline.md` | 两阶段扫描、异常类型/阈值、去重排序与 self-feedback-loop 规避、持久化契约。 | 增加新的 anomaly 类型、调整候选去重/排序、修改 LLM Analyst prompt。 |
| `services/quality-risk/langfuse-metrics.md` | trace→InfluxDB 落点、实时指标 REST 代理、质量看板读侧口径与 delta 语义。 | 增加 metric、改 dashboard 数据源、解释 metric 口径与 raw trace 不一致。 |
