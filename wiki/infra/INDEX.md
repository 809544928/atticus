---
summary: 基础设施跨服务约束：配置三级回退、MCP server 异步去重校验状态机（fail-open）、Langfuse trace 缝合（共享 trace_id + 根 span 回填）。
hash: a896f7a45ed467de010f66fa0fcf8eec58ed46c19593aa1915e967bed478b345
---
# INDEX: infra

## Module Summary

基础设施层中非显然的跨服务约束：动态配置三级回退、MCP server 异步去重校验状态机、Langfuse trace 缝合。这些都不是看单个文件能拼出的，且任一约束变更会牵动全局（例如 fail-open 让缺失校验的 MCP 默认可用，trace 缝合保证跨 agent.run 的 trace_id 不被覆盖）。

## Documents

| Doc ID | Summary | When To Read |
| --- | --- | --- |
| `infra/config-resolution.md` | Config Center→env→代码默认三级回退、USE_DOTENV 本地模式、强制刷新代价、启动期校验。 | 新增配置项、改 USE_DOTENV 行为、解释配置生效顺序与刷新延迟。 |
| `infra/mcp-verification-state.md` | MCP server 异步去重校验状态机：fail-open、verifying 自愈、Redis 抢锁幂等、arrayFilters 写回、启动重投。 | 修改 MCP 校验流程、调整 fail-open/fail-close 边界、排查 MCP 状态卡住。 |
| `infra/langfuse-trace-stitching.md` | 跨 agent.run 共享 trace_id + root span 回填 + trace_name_scope 防覆盖；OTel detach 噪声过滤、媒体上传默认关闭。 | 改 trace 创建/嵌套语义、调整 root span 行为、解释 trace 合并/分裂异常。 |
