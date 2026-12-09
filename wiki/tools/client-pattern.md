---
type: tech-doc
summary: 外部系统集成的 dedicated client 约定：httpx 连接池 + with_retry 瞬时重试 + TTL 缓存 + 单例工厂 get_{service}_client，及两种错误返回风格与新建 client 的判据
sources:
- src/atticus/tools/phabricator/client.py
- src/atticus/tools/phabricator/client.py#get_client()
- src/atticus/tools/alert_api/client.py
- src/atticus/tools/alert_api/client.py#get_alert_client()
- src/atticus/tools/retry.py#with_retry()
- src/atticus/tools/retry.py
- CLAUDE.md
links:
- tools/code-exec-sandbox.md
- tools/execution-pipeline.md
hash: 3ff63641073df1e918d4c6b77c772c0dae290c7d64e695dba429e23500d2244f
---

# 外部系统集成的 Dedicated Client 约定

`src/atticus/tools/**` 下约 18 个外部系统集成（phabricator、alert_api、apm、grafana、gitlab、logs、topology 等）共享一套统一的 HTTP 客户端约定。每个集成把"如何访问外部服务"收敛到一个专用 client class，把"暴露给 Agent 的工具"放在 `tools.py`，二者通过单例工厂连接。理解这套约定后，新增集成或排查某个集成的连接/重试问题不需要逐个读实现。

## Scope

适用于 `src/atticus/tools/{service}/` 下需要访问外部 HTTP API 的集成。`code_exec`（本地 Python 沙箱，见 [[tools/code-exec-sandbox.md]]）、`batch_tool`（工具分发器，见 [[tools/execution-pipeline.md]]）、`feishu_mcp`/`mcp_client`（走 MCP 协议而非裸 HTTP）不属于这套裸 client 约定。

参考实现是 `phabricator/client.py` 与 `alert_api/client.py`；项目根 `CLAUDE.md` 的 "HTTP Client Patterns" 给出该约定的规范性陈述。

## 目录结构契约

```
src/atticus/tools/{service}/
├── __init__.py
├── client.py    # 专用 client class + 单例工厂
└── tools.py     # 用 client 的 LangChain 工具
```

`client.py` 只负责"访问外部服务"，不感知 Agent；`tools.py` 把 client 方法包装成工具（输入/输出语义见 [[tools/execution-pipeline.md]]）。

## Client class 的四个组成部分

一个合规 client 同时具备：

1. **连接池**：实例持有一个长生命周期的 `httpx.AsyncClient`，统一配 `httpx.Limits(max_connections=10, max_keepalive_connections=5)`。不要每个请求 `async with httpx.AsyncClient()`——那会丢失 keep-alive 并放大握手开销。`close()` 用于显式释放底层连接。

2. **重试退避**：底层请求方法（`_post`/`_get`/`_post_multipart`）用 `@with_retry(max_retries=2)` 装饰（`src/atticus/tools/retry.py`）。重试只覆盖 `TRANSIENT_EXCEPTIONS` = `(ConnectError, ConnectTimeout, ReadTimeout, PoolTimeout)`，退避为 `base_delay * 2**attempt`（默认 1s 起，指数翻倍）。`max_retries=2` 表示最多 1 次首发 + 2 次重试 = 3 次尝试。非瞬时异常（如 `HTTPStatusError`、`TimeoutException`、业务错误码）不重试，直接上抛或转成错误返回。

3. **TTL 缓存**：仅对"很少变化"的数据做进程内缓存（alert_api 的 groups/employees、phabricator 的 revision 元数据），`_CACHE_TTL = 300`（5 分钟）。缓存以模块级 dict 存 `key -> (expires_monotonic, value)`，`_cache_get` 命中即返回、过期即删，`time.monotonic()` 计时。ticket 详情、原始 diff 等会变化或体量大的结果不进缓存。

4. **单例工厂**：`get_{service}_client()` 返回进程内单例，未配置时返回 `None`（不抛异常）。配置从 `dynamic_settings`（`atticus.infra.config`）读取——alert_api 读 `alert_api_base_url`，phabricator 读 `phabricator_instance`（JSON，需含 `url`+`token`，缺失或非法 JSON 时工厂返回 `None`）。`tools.py` 在工厂返回 `None` 时应优雅降级（不注册该集成的工具），而非崩溃。

## 错误返回的两种风格

参考实现展示了两种与上层契约一致的错误处理，新增 client 应明确选一种并保持一致：

- **Phabricator 风格——错误转 JSON**：底层异常和 Conduit `error_code` 都被收敛成 `{"error": ..., "detail": ...}` 的 dict / JSON 字符串返回，调用方靠检查 `"error" in resp` 分支。适合工具直接把字符串结果交给 LLM 的场景。
- **Alert API 风格——抛领域异常**：瞬时异常和 `HTTPStatusError` 转成 `AlertApiError` 抛出；业务层用 `_check_response` 检查响应体 `status.code != 0` 再抛。适合 `tools.py` 需要区分失败类型做不同处理的场景。

两种风格的共同点：**瞬时网络异常先由 `@with_retry` 兜底重试，重试耗尽后才进入上面的错误转换**。

## Do-not-break

- `with_retry` 只对 `TRANSIENT_EXCEPTIONS` 重试。若把 `HTTPStatusError` 之类加入重试，会对非幂等写操作（如 alert_api 的 `process_ticket`/`resolve_tickets`）造成重复提交风险——这些写方法当前依赖"4xx/5xx 不重试"的前提。
- TTL 缓存是模块级单例，跨请求共享。只缓存读且低频变化的数据；给会变的数据加缓存会让 Agent 读到陈旧状态。
- 工厂返回 `None` 是"未配置"的正常信号，不是错误。调用方按 `None` 跳过，不要假设 client 一定存在。

## 何时新建 client

`CLAUDE.md` 给出的判据：同一外部 API 有 3+ 函数调用、需要重试瞬时失败、或有适合缓存的低频数据（配置、用户列表）。低于该门槛的一次性调用不必套这套结构。
