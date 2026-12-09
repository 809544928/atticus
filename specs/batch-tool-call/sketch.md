**Workspace**: `batch-tool-call`
**Created**: 2026-05-19
**Input**: Langfuse trace `f3c43f31` 显示 VS 全量审计因逐条调用 vsVerifyYaml（18次 LLM 循环）导致上下文膨胀至 45k tokens 后溢出，仅完成 20/277 条，耗费 $1.82。需要一种 "批量工具调用 + 结果写入文件" 的机制，让 agent 在一次 tool call 中执行 N 个同质 MCP 调用并将结果追加到指定文件，避免 N 次 LLM 往返。

---

## 目标

新增 `batch_tool_call` 工具，允许 agent 在单次调用中批量执行多个 MCP 工具请求，结果直接写入 session 磁盘文件（NDJSON），LLM 只收到简短摘要 + 文件路径。核心收益：

1. 消除逐条调用带来的上下文累积（N 次 tool result → 1 行摘要）
2. 翻页场景下多次 batch 可 append 到同一文件
3. 三阶段容错保证高成功率（并发 → 重试 → 逐个兜底）

## 推荐方案

### 工具签名

```python
batch_tool_call(
    calls: list[dict],        # [{tool: str, args: dict}, ...]
    output_file: str,         # 虚拟路径，如 "/large_tool_results/eu-test.results.ndjson"
    append: bool = False,     # True: 追加到已有文件（翻页场景）；False: 覆盖
)
```

### 执行流程

```
┌─────────────────────────────────────────────────────────────────┐
│ Phase 1: Concurrent Batch                                       │
│   asyncio.gather, semaphore=5, per-call timeout=30s             │
│   → 成功的立即 append 到 output_file                              │
├─────────────────────────────────────────────────────────────────┤
│ Phase 2: Retry (仅失败项)                                        │
│   最多 2 次重试, exponential backoff (1s, 3s), 仍并发             │
│   → 成功的继续 append                                            │
├─────────────────────────────────────────────────────────────────┤
│ Phase 3: Sequential Fallback (仍失败项)                          │
│   逐个执行, 无并发, longer timeout=60s                            │
│   → 解决并发本身触发限流的场景                                     │
└─────────────────────────────────────────────────────────────────┘
          │
          ▼
返回给 LLM:
{
  "total": 20,
  "succeeded": 19,
  "failed": 1,
  "output_file": "/large_tool_results/eu-test.results.ndjson",
  "total_rows_in_file": 40,   // 含 append 前已有行数
  "failed_calls": [{"tool": "vsVerifyYaml", "args": {...}, "error": "timeout"}]
}
```

### 文件写入策略

**直接写磁盘**，不依赖 deepagents FilesystemMiddleware 的 eviction（eviction 仅在 tool result >20k tokens 时触发）。`batch_tool_call` 工具通过 `session_dir` 参数拿到磁盘路径，直接 `open()` 写入：

```
batch_tool_call 直接写 → {artifacts_dir}/{session_id}/large_tool_results/eu-test.results.ndjson
                                            ↕ 同一磁盘路径
read_file("/large_tool_results/eu-test.results.ndjson") → FilesystemBackend 解析到此
code_exec 中 open(os.path.join(os.environ['CODE_EXEC_WORKDIR'], 'large_tool_results/...'))
```

路径映射复用 `create_agent_backend` 的 `CompositeBackend` 路由：虚拟路径 `/large_tool_results/` → `{session_dir}/large_tool_results/`。

### NDJSON 行格式

每行一个 JSON 对象：

```json
{"idx": 0, "tool": "vsVerifyYaml", "args": {"host": "x.com", "env": "test"}, "status": "ok", "result": {...}, "latency_ms": 1234}
{"idx": 1, "tool": "vsVerifyYaml", "args": {"host": "y.com", "env": "test"}, "status": "error", "error": "timeout", "latency_ms": 30000}
```

字段说明：
- `idx`: 在当前 batch 内的序号（便于关联输入顺序）
- `tool` / `args`: 原始调用参数（便于追溯）
- `status`: `"ok"` | `"error"`
- `result`: MCP 工具原始返回（仅 status=ok 时存在）
- `error`: 错误信息（仅 status=error 时存在）
- `latency_ms`: 单次调用耗时

## 改动点

### 1. 新建工具模块 `src/atticus/tools/batch_tool/`

**`__init__.py`** — 导出工厂函数：

```python
from atticus.tools.batch_tool.executor import BatchToolExecutor

def get_batch_tools(
    session_dir: str,
    mcp_client,            # MultiServerMCPClient 实例
    allowed_tools: list[str],  # 当前 agent 可用的 MCP 工具名列表（安全校验）
) -> list:
    """返回 batch_tool_call LangChain StructuredTool。"""
    ...
```

**`executor.py`** — 核心执行引擎：

```python
class BatchToolExecutor:
    def __init__(self, session_dir: str, mcp_client, allowed_tools: list[str]):
        self.session_dir = session_dir
        self.mcp_client = mcp_client
        self.allowed_tools = set(allowed_tools)
        self.semaphore = asyncio.Semaphore(5)

    async def execute_batch(
        self,
        calls: list[dict],
        output_file: str,
        append: bool = False,
    ) -> dict:
        """三阶段执行 + 写盘 + 返回摘要。"""
        # 1. 校验 tool names 均在 allowed_tools 内
        # 2. 解析 output_file 虚拟路径 → 磁盘路径
        # 3. Phase 1: concurrent
        # 4. Phase 2: retry failures (max 2, backoff)
        # 5. Phase 3: sequential fallback for remaining
        # 6. 返回摘要 dict
        ...

    async def _execute_one(self, tool: str, args: dict, timeout: float) -> dict:
        """执行单个 MCP 调用，返回 NDJSON 行 dict。"""
        ...

    def _resolve_disk_path(self, virtual_path: str) -> str:
        """'/large_tool_results/x.ndjson' → '{session_dir}/large_tool_results/x.ndjson'"""
        ...

    def _append_result(self, disk_path: str, row: dict) -> None:
        """线程安全地 append 一行 NDJSON。"""
        ...
```

**`schema.py`** — Pydantic models for tool input validation：

```python
from pydantic import BaseModel, Field

class ToolCallSpec(BaseModel):
    tool: str = Field(description="tool name to invoke")
    args: dict = Field(default_factory=dict, description="Arguments for the tool")

class BatchMcpCallInput(BaseModel):
    calls: list[ToolCallSpec] = Field(description="List of tool calls to execute")
    output_file: str = Field(
        description="Virtual path for results file, e.g. '/large_tool_results/my-results.ndjson'"
    )
    append: bool = Field(
        default=False,
        description="If True, append to existing file (for pagination). If False, overwrite."
    )
```

### 2. 注册到 tool_assembly

`src/atticus/agents/prompt_template/tool_assembly.py`：

- 新增 `ToolSourceMeta` 常量 `BATCH_TOOL = "batch_tool"`
- 在 `assemble_tools` 中：当 MCP 工具已加载时，从 MCP 工具名列表构造 `get_batch_tools(session_dir, mcp_client, allowed_tools)`
- 加入 `BIZ_BASED_TOOL_SOURCES`（使得所有走 coordinator 的 agent 都能用）

### 3. 确保 `_session_artifacts_dir` 在更多入口生效

当前仅 `inspection_handler.py` 设置。需在以下入口补充：

- `src/atticus/api/chat/chat.py` — chat 消息处理时设置
- `src/atticus/api/agent/run_routes.py` — agent run 时设置
- 或更好的方式：在 `CoordinatorBaseAgent._assemble_biz_tools` 中，如果 context 中没有 `_session_artifacts_dir`，用 `session_id` 自动生成一个

这样所有入口的 agent 都能使用 batch_tool_call 和 code_exec 的文件 I/O。

### 4. Prompt 模板更新

`src/atticus/agents/prompt_template/templates/patrol_template.jinja2`（以及 `template.jinja2`）新增：

```jinja2
{% if has_batch_tool %}
## Batch Tool Calls

When you need to call the same tool many times (e.g. verifying 100+ items), use `batch_tool_call` instead of calling them one by one:

1. Prepare the call list (via code_exec if complex)
2. Call batch_tool_call with output_file and optionally append=True for pagination
3. Use code_exec or read_file to analyze the NDJSON results file

This avoids context overflow from accumulating tool results.
{% endif %}
```

### 5. Observability

每个 batch 调用在 Langfuse 中创建一个 parent span `batch_tool_call`，内含 N 个 child spans（每个 MCP 调用一个）。复用 `mcp_client` 已有的 tracing 包装。

## 安全约束

- **工具名校验**：`batch_tool_call` 只允许执行当前 agent 已加载的 MCP 工具（`allowed_tools` 白名单）。拒绝未授权工具名时返回 error 而非抛异常。
- **路径校验**：`output_file` 必须以 `/large_tool_results/` 开头，防止任意路径写入。
- **大小限制**：单次 batch 最多 500 个 calls（防止 agent 构造超大请求占用资源过久）。
- **总超时**：整个 batch 执行设上限 600s（10 分钟），超时后已完成的结果保留在文件中，未完成的报 error。

## 不做

- 不修改 deepagents 库代码
- 不修改 `vsVerifyYaml` / `vsVerifyListPage`（外部 MCP 工具，不可变）
- 不实现通用的 "batch any tool" — 仅限 MCP 工具（Atticus 原生 ToolDef 不适合批量化，它们语义各异）
- 不做 "智能分批" — agent 自己决定每批多少条，工具只负责执行
- 不引入额外的消息队列 / worker 架构 — 在 agent 进程内 asyncio 执行足矣

## VS 审计场景预期效果

| 指标 | 之前（逐条） | 之后（batch） |
|------|------------|-------------|
| LLM 调用次数 | 26+ (每条 verify 一轮) | ~30 (14 pages × list+batch + 分析) |
| 上下文峰值 | 45k tokens (不断累积) | ~15k tokens (保持平稳) |
| 总延迟 | 407s (超时未完成) | ~180s (14×batch 30s并发 + 分析) |
| 成本 | $1.82 (仅完成 20/277) | ~$0.30 (全部完成) |
| 完成度 | 20/277 (7%) | 277/277 (100%) |

## 验证方式

- 单元测试：mock MCP client，验证三阶段执行逻辑、retry、sequential fallback、NDJSON 格式
- 集成测试：用真实 component-service MCP 的测试环境，批量调用 vsVerifyYaml 5 条
- 上下文验证：batch 调用后检查 LangGraph state 中 ToolMessage 只含摘要文本（<200 chars）
- 文件验证：`read_file(output_file)` 能读取 NDJSON 内容；`code_exec` 中 `open()` 能访问同一文件
- Append 验证：两次 batch 调用 append=True 后，文件行数 = 两批之和
- 安全验证：传入未授权 tool name 返回 error；output_file 不以 `/large_tool_results/` 开头时拒绝
- Langfuse 验证：trace 中 batch 为 parent span，子调用各有独立 child span
