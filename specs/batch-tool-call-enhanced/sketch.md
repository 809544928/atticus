**Workspace**: `batch-tool-call-enhanced`
**Created**: 2026-05-20
**Input**: Langfuse trace `69e646fae6ea4465b41e514049d1e19d` — VS 一致性巡检 16min / $4.11 / 26 LLM rounds，已用 `batch_tool_call`，但仍有两大效率瓶颈：
  1. **结果解包**: 拉到分页结果后要花 4 轮 `read_file`+`code_exec` 把 `{result:{body:{list:[...]}}}` 拆成扁平 NDJSON。
  2. **参数枚举**: 一次 batch 拉 100 个 yaml，agent 输出 ~9k tokens 把 100 个 `{tool,args}` 字典写到对话里；278 行就要 25k+ 输出 tokens，而且容易因输出过长截断（trace 实际只跑了 200/278）。

---

## 目标

把 `batch_tool_call` 从"批量执行 + 落盘"升级到"批量执行 + 自动结构化解包 + 模板化参数生成"，让 agent 在分页/全量拉取场景下：
- 不再需要 `code_exec` 拆 result 嵌套结构
- 不再需要在对话里逐条写出每个 call 的 args

预期：把 trace 中那 16 分钟 / 26 轮压缩到 3 分钟 / <6 轮。

## 推荐方案

### 改动 1：`result_path` — 自动按嵌套路径解包，并把列表炸开成多行

新增参数：

```python
batch_tool_call(
    calls=[{"tool": "vsVerifyListPage", "args": {"pageToken": "0", "pageSize": 500}}],
    output_file="/large_tool_results/eu-test.all_rows.ndjson",
    result_path="result.body.list",   # ← NEW
)
```

行为：
- 对每个 call 的返回结果按 `result_path` 做点号路径访问（如 `"a.b.c"`）。
- 路径上的值：
  - **list** → 列表中**每个 item 单独写一行 NDJSON**，行格式见下
  - **dict / scalar** → 写一行，整体作为 `item`
  - **缺失** → 写一行 `status="error"`, `error="result_path '...' not found"`
- 当 `result_path` 未提供时，保持现有行为不变（每 call 一行，整 result 作为 `result` 字段）。

**新行格式**（`result_path` 模式）：

```json
{"batch_idx": 0, "item_idx": 0, "tool": "vsVerifyListPage", "args": {...}, "status": "ok", "item": {...}, "latency_ms": 12}
```

- `batch_idx`：原 call 在 batch 中的序号
- `item_idx`：从该 call 的列表中取出的 item 序号（标量/dict 时为 0）
- `item`：解包后的业务数据

### 改动 2：`tool` + `from_file` + `args_template` — 模板化批量

新增模板模式，与显式 `calls` 二选一：

```python
batch_tool_call(
    tool="vsVerifyYaml",
    from_file="/large_tool_results/eu-test.all_rows.ndjson",
    args_template={
        "kube-entry-env": "test",                            # 字面量
        "kube-entry-region": "eu",
        "originalVsName":      "${original_vs|split:/:1}",   # filter args use `:`, filter chain uses `|`
        "originalVsNamespace": "${original_vs|split:/:0}",
        "higressVsName":       "${higress_vs|split:/:1}",
        "higressVsNamespace":  "${higress_vs|split:/:0}",
    },
    output_file="/large_tool_results/eu-test.yamls.ndjson",
)
```

行为：
- 读取 `from_file`（NDJSON），每行作为 row dict
- 对每行用 `args_template` 渲染出 `args`，组装成 `ToolCallSpec(tool=tool, args=...)`
- 后续执行流程与显式 `calls` 完全相同（支持 `mode`、`append`、`result_path`、retry、…）

**模板表达式语法**（最小化、可静态展开、无 `eval`）：

```
${expr}                 # 替换为 row[field] 的值
${field|filter[:arg]…}  # 在 row[field] 上按顺序应用 filter chain
```

支持的 filter：

| filter | 作用 | 示例 |
|---|---|---|
| `split:DELIM:IDX` | 按分隔符切并取索引 | `${original_vs\|split:/:1}` → "ns/name" → "name" |
| `before:DELIM` | 取第一个 DELIM 之前的部分 | `${original_vs\|before:/}` → "ns" |
| `after:DELIM` | 取第一个 DELIM 之后的部分 | `${original_vs\|after:/}` → "name" |
| `default:VALUE` | 如果值是 None / 空串，用 VALUE 兜底 | `${region\|default:eu}` |

注意：`|` 串接 filter chain；`:` 作为 filter 参数分隔符。filter 参数（如 `split` 的 DELIM）不可包含 `:`（够用即可）。

规则：
- 整个值为单一 `${expr}` 且未应用 filter → 保留原始类型（dict/list/int/str）
- 任意混入文本 → 强制转 str 拼接
- 未找到字段 → 抛出明确错误（在 batch 启动前一次性校验）

### 改动 3：参数互斥校验

| 模式 | 必填 | 不允许 |
|---|---|---|
| 显式 | `calls` | `tool` / `from_file` / `args_template` |
| 模板 | `tool` + `from_file` + `args_template` | `calls` |

校验失败时返回 `{error: "..."}`，不抛异常。

## 改动点

- `src/atticus/tools/batch_tool/schema.py`
  - `BatchMcpCallInput.calls` 改为可选
  - 新增 `tool`、`from_file`、`args_template`、`result_path`
  - 新增 model-level validator 做模式互斥校验
- `src/atticus/tools/batch_tool/template.py` *(新)*
  - `expand_template(template: dict, row: dict) -> dict` — 渲染单行
  - `expand_from_file(template: dict, file_path: str) -> list[dict]` — 批量
  - `parse_expression(s: str)` — 把 `field|filter:arg|...` 拆成 (field, [(filter, args)])
  - 显式抛出 `TemplateError` 子类
- `src/atticus/tools/batch_tool/executor.py`
  - `execute_batch(...)` 新增 `result_path: str | None = None`
  - `_append_row()` 拆成 `_write_call_rows()`：根据 `result_path` 决定 1 行 vs N 行
  - 新增 `execute_templated()`：读 file → 展开 → 复用 `execute_batch`
- `src/atticus/tools/batch_tool/__init__.py`
  - handler 根据是显式还是模板模式分派
  - 更新 `_DESCRIPTION` 增加两个新示例
- `src/atticus/agents/prompt_template/templates/patrol_template.jinja2`
  - "Batch Tool Calls" 节加入：
    - "use `result_path` to auto-flatten nested wrappers"
    - "use templated mode (`tool`+`from_file`+`args_template`) when iterating over a prior NDJSON file"
- `tests/tools/test_batch_mcp.py` 扩展
  - 模板表达式 unit tests（split / before / after / default / 类型保持 / 缺字段报错）
  - `result_path` list → N 行、dict → 1 行、缺失 → error 行
  - 模板模式端到端：用 fake from_file + mock tool + 校验输出行数 = file 行数
  - 互斥校验：calls 与 tool 同时给 / 都不给 → error

## 安全约束

- 模板字段访问只读 row dict 的顶层 key（不支持嵌套字段访问，避免变成 mini 表达式引擎）
- `from_file` 必须以 `/large_tool_results/` 开头（同 output_file 约束）
- 模板展开后调用数仍受 `_MAX_BATCH_SIZE=500` 限制；超限直接 error（不静默截断）
- `result_path` 解析使用点号字符串 + 简单字典遍历，不引入 jq / jsonpath 依赖

## 不做

- 不支持嵌套字段访问（`${row.nested.field}`）— 先看是否够用，不够再加
- 不引入完整 JSONPath（`$.foo[*].bar`）— 等出现真实需求再说
- 不做 stream/zip 多个 from_file
- 不动 `mode` / `append` / retry / sequential fallback 这些已稳定的逻辑

## VS 审计场景预期效果

| 阶段 | 旧（trace 69e6...） | 新 |
|---|---|---|
| 拉首页 + 解包 278 行 | 6 轮（list + 2 read + 2 code_exec + 校验） | 1 轮（list + `result_path="result.body.list"`） |
| 拉 278 个 yaml | 2 轮 batch（每轮输出 9k tokens 枚举 args） | 1 轮（模板化，输出 ~50 tokens） |
| 子代理 + 文件发现 thrash | 13 轮 | 0 轮（主代理直接调） |
| **合计** | 26 轮 / 16 min / $4.11 | ~6 轮 / ~3 min / <$1 |

## 验证方式

- 单元测试：见 `tests/tools/test_batch_mcp.py` 扩展
- 集成验证：手动用 inspection task 跑一次 VS 全量审计，对比 Langfuse trace 的轮次/时长/成本
