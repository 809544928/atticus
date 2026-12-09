---
type: tech-doc
summary: code_exec 的两层防护：validator.py 用 AST 黑名单（模块/builtin/危险 dunder 属性）拦沙箱逃逸，server.py 在带超时的子进程执行；allow_filesystem 模式只放宽文件项不放网络/shell
sources:
- src/atticus/tools/code_exec/validator.py
- src/atticus/tools/code_exec/validator.py#validate_python()
- src/atticus/tools/code_exec/validator.py#SecurityVisitor
- src/atticus/tools/code_exec/server.py
- src/atticus/tools/code_exec/server.py#run_code()
- src/atticus/tools/code_exec/__init__.py#get_code_exec_tools()
links:
- tools/execution-pipeline.md
hash: 356c5a3c6836608d67decdd56d948c31c3b96880d8dadfac4cf7c6351352bbbf
---

# code_exec 沙箱与 AST 校验约束

`code_exec` 工具让 Agent 执行一段 Python 做数据处理/计算/转换（解析告警数据、统计聚合、格式化）。它不是通用执行环境：执行前会用 AST 静态校验拦截可能逃逸沙箱的代码，执行时在独立子进程里跑并带超时。修改 `validator.py` 的黑名单或放宽校验前，必须理解下面的边界，否则会引入沙箱逃逸或破坏现有 Agent 行为。

## Scope

覆盖 `src/atticus/tools/code_exec/` 的两层防护：`validator.py` 的 AST 静态校验、`server.py` 的子进程执行。校验是**黑名单**模型，不是白名单——目标是挡住已知逃逸面，不保证绝对隔离。真正的强隔离应靠部署层（容器/seccomp），本层是纵深防御的第一道。

## 两层防护链

校验与执行串联在 `run_code()` 中：先 `validate_python()`，不通过直接返回 `[rejected] Not valid Python: ...`，**不进入子进程**；通过后才 `subprocess.run([sys.executable, "-c", code])`。

```mermaid
flowchart LR
    A[run_code code] --> B{validate_python}
    B -- invalid --> R["返回 [rejected] ..."]
    B -- valid --> C["subprocess.run<br/>sys.executable -c code"]
    C --> D{returncode / timeout}
    D -- ok --> S[返回 stdout]
    D -- 非零 --> E["stdout + [stderr] + [exit code]"]
    D -- 超时 --> T["[error] timed out"]
```

## AST 校验拦截什么

`SecurityVisitor` 遍历 AST，按四类黑名单收集违规（`validator.py`）：

- **BLOCKED_MODULES**：`import`/`from import` 的顶层模块名落在黑名单即拒。覆盖系统访问（`os`/`sys`/`subprocess`/`shutil`/`ctypes`/`builtins`）、网络（`socket`/`http`/`urllib`/`requests`/`httpx`/`aiohttp`...）、代码加载与自省（`importlib`/`inspect`/`dis`/`code`）、进程线程逃逸（`multiprocessing`/`threading`/`concurrent`）、危险 I/O（`tempfile`/`pty`/`fcntl`/`mmap`）、序列化执行（`pickle`/`shelve`/`marshal`）。
- **DANGEROUS_BUILTINS**：`exec`/`eval`/`compile`/`__import__`/`open`/`input`/`globals`/`locals`/`vars`/`getattr`/`setattr`/`delattr`/`hasattr`/`breakpoint`。既拦直接调用（`open(...)`），也拦裸引用（把 `open` 当参数传）。
- **DANGEROUS_NAMES**：`__builtins__`/`__builtin__`/`__loader__`/`__spec__`，无论作为名字、属性还是下标 key 出现都拦。
- **DANGEROUS_ATTRS**：属性访问黑名单，挡经典逃逸链 `().__class__.__bases__[0].__subclasses__()`——`__class__`/`__bases__`/`__mro__`/`__subclasses__`/`__globals__`/`__code__`/`__dict__` 等。

`visit_Subscript` 额外拦下标访问这些名字（`obj["__builtins__"]`），堵住"用字符串绕过属性检查"的路子。

## allow_filesystem：会话工作目录模式

校验有两套配置，由 `run_code(workdir=...)` 决定（`allow_filesystem = workdir is not None`）：

- **默认（无 workdir）**：全量黑名单，禁文件、禁网络、禁 shell。工具描述明确告诉 LLM"只有标准库、stateless、只接受合法 Python"。
- **filesystem 模式（传 session_dir）**：从 BLOCKED_MODULES 移除 `{os, pathlib, tempfile, shutil}`、从 DANGEROUS_BUILTINS 移除 `open`，从而允许读写。子进程的 `cwd` 设为 workdir 并注入 `CODE_EXEC_WORKDIR` 环境变量；约定 Agent 用 `os.environ['CODE_EXEC_WORKDIR']` 拼路径访问会话目录下的大结果文件。该 session_dir 与 [[tools/execution-pipeline.md]] 里 `batch_tool`/CompositeBackend 用的是同一会话目录，因此 `code_exec` 可直接处理 `batch_tool` 落盘的 NDJSON。

注意：filesystem 模式只放宽文件相关项，**网络（socket/http/requests）、shell（subprocess）、代码执行（exec/eval）、pickle 仍被拦**。

## Do-not-break

- 校验是黑名单模型，**移除任一黑名单项即扩大逃逸面**。尤其 DANGEROUS_ATTRS 里的 `__class__`/`__subclasses__`/`__globals__` 是阻断"从无害对象走自省链拿到 `os`"的关键，不要因为某段业务代码报错就删它们。
- filesystem 模式只应在显式传入受控 `session_dir` 时启用；不要为了方便给默认模式开 `open`。
- 子进程超时由 `min(timeout, MAX_TIMEOUT=600)` 封顶，默认 `DEFAULT_TIMEOUT=10`s。超时返回 `[error] ... timed out` 而非挂起。改超时上限要顾及它跑在 Agent 请求链路里，过长会拖住整个 turn。
- 执行用当前解释器子进程（`sys.executable -c`），**没有内存/CPU/网络的硬隔离**。本层只防代码层面的逃逸，资源与系统级隔离依赖部署环境。
