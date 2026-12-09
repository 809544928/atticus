---
summary: 业务侧 Agent 配置与数据源装配：agent_config→deepagents subagent 的解析装配、MCP 去重门控对 prompt 的影响、external_skills 仅存引用。
hash: aa6c2fb341597aa75f456fa7bd5412615a1b010d8c8ea4aa240d89c5625d3259
---
# INDEX: business

## Module Summary

业务侧 Agent 配置与数据源装配层。核心是 `agent_config` 如何被解析、注入领域知识、与 MCP 去重门控配合，最终装配成可运行的 deepagents subagent；改 agent_config 字段或外部 skill 引用方式时容易触发链路上多个隐式约束。

## Documents

| Doc ID | Summary | When To Read |
| --- | --- | --- |
| `business/agent-config-assembly.md` | agent_config→deepagents subagent 的装配链路：prompt JSON 解析、领域知识注入、MCP 去重门控、external_skills 仅存引用、config_hash 口径。 | 修改 agent_config 字段、调整 prompt 装配、改 external_skill 引用解析或 config_hash 计算。 |
