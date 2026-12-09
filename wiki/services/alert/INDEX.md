---
summary: 告警预验真子域：规则化 verifier 在 RCA 前拿到能确定结论的告警，三态结果短路下游分析；改这里要小心 verifier 注册表匹配协议、CUSTOMIZE 跳过和阈值提取约定。
hash: 57c3c026c9d1cf18b079ed1ec09d041fb5aca1dd12200bfbdf386da8f4e3fa60
---
# INDEX: services/alert

## Module Summary

告警分析的预验真子域：在调用大模型前用规则化 verifier 抓住能确定结论的告警，三态结果（confirmed/not_confirmed/error）注入 prompt 短路后续 RCA。改这里时容易踩的点是 verifier 注册表匹配协议、CUSTOMIZE 类告警的硬跳过，以及阈值提取约定——这些都不是看单个 verifier 文件就能拼出来的。

## Documents

| Doc ID | Summary | When To Read |
| --- | --- | --- |
| `services/alert/pre-verification.md` | verifier 注册表匹配、三态结果注入、阈值提取与 CUSTOMIZE 跳过约定。 | 新增/修改告警 verifier、调整 RCA 是否短路逻辑、排查告警预验真行为不一致。 |
