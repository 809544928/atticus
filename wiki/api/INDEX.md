---
summary: FastAPI 关键业务流程入口：Agent 提交-轮询异步契约、/chat/send 多源/管理员/讨论分支、告警 RCA 预验真短路与重分析；不沉淀 CRUD/代理类端点。
hash: c1a286a1e5a1f3a052508fe038eec9c2ff2a6c0b8e35e15e264b6ddbb04e00f4
---
# INDEX: api

## Module Summary

FastAPI 路由层中承载关键业务流程的入口：Agent 执行入口的提交-轮询异步契约、`/chat/send` 的来源/管理员/讨论会话分支、告警 RCA 的预验真短路与重分析路径。本模块只沉淀跨层（controller→task pool→后台流式→Redis/MongoDB 双写→轮询读）的非显然行为；CRUD/代理类端点不在此。

## Documents

| Doc ID | Summary | When To Read |
| --- | --- | --- |
| `api/agent-async-run-flow.md` | Agent 提交-轮询异步契约：trace 注册、llm_task_pool、流式/非流式后台、pendingTrace 合并读。 | 修改 Agent 入口异步行为、`/run`/`/send` 的 trace 生命周期、轮询读语义。 |
| `api/chat-send-flow.md` | `/chat/send` 业务分支：source 路由、管理员鉴权、讨论会话 checkpoint 继承、模型路由、图片预取。 | 改 chat 入口分支、新增 source、调整 chat 模型路由或图片预取。 |
| `api/alert-analysis-flow.md` | 告警 RCA：首次/重分析入口、按 alertType 路由、预验真三分支短路、Rhino + SOP 模板组装。 | 修改告警分析路由、预验真短路条件、Rhino/SOP 取数策略。 |
