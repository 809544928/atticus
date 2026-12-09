---
summary: 工具集成通用模式与高风险工具：dedicated client 约定、code_exec 双层沙箱、大结果 offload 执行管线；其他工具是 client-pattern 实例不单独成页。
hash: 163b7d023f5fd7eeef14c27665c662b358d9f3649711de66656aa5c9de06f74b
---
# INDEX: tools

## Module Summary

工具集成层。本模块只沉淀通用模式与高风险工具：dedicated client 约定（连接池+重试+TTL+单例）、code_exec 的双层沙箱、以及大结果 offload 的执行管线。其他十几个具体工具集成都是这套 client-pattern 的实例，不需要逐工具成页；要改的话先看这三页。

## Documents

| Doc ID | Summary | When To Read |
| --- | --- | --- |
| `tools/client-pattern.md` | dedicated client 约定：httpx 池 + with_retry 瞬时重试 + TTL 缓存 + 单例工厂；何时要新建 client。 | 新增外部系统集成、改重试/缓存策略、统一既有零散 httpx 调用。 |
| `tools/code-exec-sandbox.md` | code_exec 两层防护：AST 黑名单拦逃逸 + 子进程超时执行；allow_filesystem 只放宽文件项。 | 修改 code_exec 校验黑白名单、调整 filesystem 模式、解释代码被拒原因。 |
| `tools/execution-pipeline.md` | ToolDef→LangChain 投影 + 大结果经 CompositeBackend 路由到磁盘 + batch_tool 三阶段并发重试。 | 改工具装配、大结果路由、batch_tool 并发/重试策略。 |
