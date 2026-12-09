---
summary: 外部 SKILL.md 的引入与可用性子域：跨服务生命周期 + 同步/异步两层校验，fail-closed 终态保证未通过校验的 skill 不可见。
hash: 39f94af03283eee73f139f6e426c5bfad97fcb90b6bbe006202d675999962a45
---
# INDEX: services/external-skill

## Module Summary

外部 SKILL.md 的引入与可用性判定子域：覆盖从 ai-hub 添加/刷新到 ref_count/OSS 回收的跨服务生命周期，以及上线前两层校验（同步硬校验 + 异步单轮 LLM 内容安全与 MCP 依赖匹配）。容易踩坑的是 fail-closed 终态语义（未通过校验默认不可见）和 verifying 中间态自愈，绝大多数细节在多文件协作里，单读一个 service 文件看不全。

## Documents

| Doc ID | Summary | When To Read |
| --- | --- | --- |
| `services/external-skill/lifecycle.md` | 生命周期：添加/刷新、ref_count、OSS GC、单文件不变量、verifying 不收敛守卫。 | 引入/修改外部 skill 的引用流程、ref_count 计费、清理策略；排查 skill 状态卡住。 |
| `services/external-skill/validation-rules.md` | 同步硬校验 + 异步 LLM 内容安全/MCP 依赖判定、证据可追溯、终态规则。 | 修改 skill 校验流程、解释 skill 被拒原因、引入新的校验维度。 |
