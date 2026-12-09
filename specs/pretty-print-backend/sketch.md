## 目标

在 `create_agent_backend` 中用一个自定义子类包装 `FilesystemBackend`，override `write` 方法：写入时自动 pretty-print JSON 内容。同时剥离 MCP 返回中 LLM 不需要的解释性前缀（`## Original Response` 之前的部分）。

对 atticus 侧改动最小 — 只改 `backend.py` 一个文件。

## 推荐方案

1. 在 `backend.py` 中新建 `PrettyPrintFilesystemBackend(FilesystemBackend)`
2. Override `write` — 在调用 `super().write()` 之前：
   - 剥离 MCP 解释性前缀（按 `## Original Response\n` 分割，取后半段）
   - 尝试 `json.loads` → `json.dumps(indent=2, ensure_ascii=False)`
   - 失败则保持原内容不变
3. Override `awrite` — 同理（async 版本）
4. `create_agent_backend` 中将 `FilesystemBackend(...)` 替换为 `PrettyPrintFilesystemBackend(...)`

## 改动点

- `src/atticus/agents/core/backend.py`
  - 新增 `PrettyPrintFilesystemBackend` 类（~30 行）
  - `create_agent_backend` 中实例化改为 `PrettyPrintFilesystemBackend`

## 关键设计决策

**前缀剥离逻辑**：以 `## Original Response\n` 为分割标记。如果内容中不存在该标记，跳过剥离步骤直接进入 pretty-print。这样对非 MCP 来源的 large tool result 也兼容。

**JSON pretty-print 策略**：
- `json.loads` 成功 → indent=2 输出
- 失败 → 原文写入（可能是 plain text / YAML / 已格式化内容）
- 不做 YAML 或其他格式的 pretty-print，只处理 JSON

**不影响 read 路径**：agent 读回时看到的就是格式化后的内容，无需额外处理。

## 验证方式

- 触发一个返回大 JSON 的 MCP 工具调用，检查 `/tmp/atticus_artifacts/{session}/large_tool_results/` 中写入的文件：
  - 解释性前缀已被剥离
  - JSON 已格式化（indent=2）
- 对一个返回非 JSON 内容的工具结果，确认原文不被破坏
- 对一个不带解释性前缀的普通 large tool result，确认正常 pretty-print
