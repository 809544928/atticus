## 目标

增强 code_exec 工具，使其能读写 session 级别的离线文件（大型 tool result），并在系统提示词中清晰说明虚拟路径与实际路径的使用规则。同时修正 MCP tool result 的格式问题（strip prefix + pretty-print）。

## 推荐方案

1. **Filesystem mode**: 当 `session_dir` 可用时，code_exec 获得 filesystem 权限（`open`/`os`/`pathlib`），作用域限定在该 session 目录。
2. **Path convention in prompt**: 在 patrol_template 中明确两套路径语义——虚拟路径给 `ls/read_file/grep`，实际路径给 `code_exec` 中的 `open()`。
3. **Configurable timeout**: 通过 config center / .env 的 `code_exec_timeout` 控制（默认 120s）。
4. **Validator blacklist**: 从 module whitelist 切换为 blacklist，只阻止危险模块（subprocess/network/pickle 等），允许其余 stdlib。
5. **Prettify MCP results**: strip `## Original Response` prefix + JSON indent，处理 content blocks 格式。
6. **Tool description 重写**: 采用 blacklist 风格描述 + 输出大小提示 + 文件处理 pattern 示例。

## 改动点

- `src/atticus/tools/code_exec/server.py` — `run_code(code, *, timeout, workdir)` 带 filesystem 支持
- `src/atticus/tools/code_exec/__init__.py` — `get_code_exec_tools(*, session_dir, timeout)` 按有无 session_dir 切换描述模板；描述改为 blacklist 风格 + output size guidance
- `src/atticus/tools/code_exec/validator.py` — `BLOCKED_MODULES` blacklist 替代 `ALLOWED_MODULES` whitelist；`SecurityVisitor` 接收 `blocked_modules` 参数；`allow_filesystem` 从 blocked set 中移除 os/pathlib/shutil/tempfile
- `src/atticus/agents/prompt_template/tool_assembly.py` — `assemble_tools` 接收 `session_dir` 参数，传给 `get_code_exec_tools`
- `src/atticus/agents/core/coordinator_base.py` — `_assemble_biz_tools` 从 context 取 `_session_artifacts_dir` 传入
- `src/atticus/executor/handlers/inspection_handler.py` — 设置 `context["_session_artifacts_dir"]`
- `src/atticus/infra/config_definitions.py` — 新增 `code_exec_timeout` 配置项
- `src/atticus/agents/prompt_template/templates/patrol_template.jinja2` — "Filesystem & Large Results" + "When to Use read_file vs code_exec" 小节
- `src/atticus/tools/adapters/langchain.py` — `to_langchain` 包装 handler 以 strip prefix + pretty-print JSON
- `src/atticus/tools/mcp_client.py` — `_prettify_mcp_result` 增加 content blocks 处理（list + stringified 两种格式）

## 不做

- MCP tool bridge（call_tool from scripts）— 风险高，需单独讨论
- PathTranslatingCompositeBackend — 过度工程，改用 prompt 说明即可

## 验证方式

- 无 session_dir: code_exec 使用基础描述，`open()` 被 validator 拒绝
- 有 session_dir: code_exec 描述中包含 workdir 路径，`open()` 可读写该目录下文件
- `ls("/large_tool_results/")` 能看到 tool 自动 offload 的文件
- code_exec 中 `open(os.path.join(os.environ['CODE_EXEC_WORKDIR'], 'X'))` 能读到同一文件
- timeout 可通过 .env / config center 动态配置
- `import textwrap` 等 stdlib 不再被 validator 拒绝
- MCP tool result 中 `## Original Response` prefix 被 strip，JSON 被 indent
- LLM 收到 prettified 结果（Langfuse 仍显示原始 content blocks，符合预期）
- 105 单元测试覆盖 blacklist 行为、filesystem mode、非阻止模块
