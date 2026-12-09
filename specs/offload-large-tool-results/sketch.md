**Workspace**: `offload-large-tool-results`
**Created**: 2026-05-14
**Input**: 用户描述: "large_tool_results 存在 StateBackend 导致 checkpoint 膨胀超 16MB，read_file limit 对超长行 JSON 形同虚设，且无法 grep 搜索大结果。希望 offload 到本地文件系统，需考虑多线程隔离和 K8s 可写目录。"

---

## 目标

将 `/large_tool_results/` 的存储从 StateBackend（随 checkpoint 序列化进 MongoDB）切换到本地磁盘，解决三个问题：
1. Checkpoint 膨胀超 MongoDB 16MB 限制
2. Agent 无法对大结果做 grep 搜索
3. 单行超长 JSON 导致 `read_file` 的行级 limit 无效（附带改善，非本次重点）

## 推荐方案

使用 `CompositeBackend` 路由：`/large_tool_results/` → `FilesystemBackend`（本地磁盘），其余路径保持 `StateBackend`。每个 session 使用独立子目录，避免多线程文件冲突。

`create_deep_agent` 已支持 `backend=` 参数（接受 factory callable），Atticus 当前未传，默认走 `StateBackend`。只需传入一个 `CompositeBackend` factory 即可，无需修改 deepagents 库。

路由原理：`CompositeBackend._route_for_path` 按最长前缀匹配，命中 `/large_tool_results/` 时剥掉前缀交给 `FilesystemBackend`；未命中则走 `default`（`StateBackend`）。

关键行为差异：`FilesystemBackend.write()` 返回 `files_update=None`，不会更新 `state["files"]`，因此大结果不进 checkpoint。

## 改动点

### 1. 新增配置项 `artifacts_dir`

`src/atticus/infra/config_definitions.py` — 在 `LANGGRAPH_CONFIGS` 或新增 `AGENT_CONFIGS` 块中添加：

```python
"artifacts_dir": ConfigDefinition(
    key="artifacts_dir",
    description=(
        "Local directory for agent file artifacts (large tool results, etc.). "
        "Each session creates a subdirectory for isolation. "
        "Must be writable; in K8s use an emptyDir mount. "
        "Default: /tmp/atticus_artifacts"
    ),
    config_type=str,
    default_value="/tmp/atticus_artifacts",
    required=False,
),
```

### 2. 新建 backend factory

`src/atticus/agents/core/backend.py` — 新文件

```python
import os
from deepagents.backends import StateBackend
from deepagents.backends.composite import CompositeBackend
from deepagents.backends.filesystem import FilesystemBackend
from atticus.infra.config import dynamic_settings

def create_agent_backend(runtime):
    """CompositeBackend factory: large_tool_results → disk (per-session), rest → state."""
    base_dir = getattr(dynamic_settings, "artifacts_dir", None) or "/tmp/atticus_artifacts"

    # Per-session subdirectory: isolate concurrent threads and simplify cleanup
    session_id = "default"
    config = runtime.config if hasattr(runtime, "config") else {}
    configurable = config.get("configurable", {})
    session_id = configurable.get("thread_id", session_id)

    session_dir = os.path.join(base_dir, session_id)
    os.makedirs(session_dir, exist_ok=True)

    return CompositeBackend(
        default=StateBackend(runtime),
        routes={
            "/large_tool_results/": FilesystemBackend(
                root_dir=session_dir, virtual_mode=True,
            ),
        },
    )
```

**设计要点**：
- `session_id` 从 `runtime.config.configurable.thread_id` 获取（与 checkpoint 使用同一 key）
- 磁盘路径：`{artifacts_dir}/{session_id}/large_tool_results/{sanitized_tool_call_id}`
- 每个 session 天然隔离，不会跨线程冲突
- 清理时按 session 目录整体删除即可

### 3. 传入 backend 参数

涉及所有 `create_deep_agent` 调用处：

- `src/atticus/agents/core/coordinator_base.py::_get_graph` — 约 3 处
- `src/atticus/agents/adapters/deepagents.py` — 约 2 处

每处改动形如：

```python
from atticus.agents.core.backend import create_agent_backend

graph = create_deep_agent(
    ...,
    backend=create_agent_backend,  # 新增
)
```

### 4. Session 完成后清理 artifacts

利用现有的 session 完成信号，在 `finally` 块中 fire-and-forget 删除 session 子目录。

**清理工具函数** — 加入 `src/atticus/agents/core/backend.py`：

```python
import shutil
import logging

logger = logging.getLogger(__name__)

def cleanup_session_artifacts(session_id: str) -> None:
    """Delete the artifacts subdirectory for a completed session.

    Safe to call even if the directory doesn't exist or was already cleaned.
    Runs synchronously (fast for small directory trees on local/emptyDir).
    """
    base_dir = getattr(dynamic_settings, "artifacts_dir", None) or "/tmp/atticus_artifacts"
    session_dir = os.path.join(base_dir, session_id)
    try:
        shutil.rmtree(session_dir, ignore_errors=True)
        logger.info("Cleaned up session artifacts: %s", session_dir)
    except Exception:
        logger.debug("Failed to clean session artifacts: %s", session_dir, exc_info=True)
```

**挂载位置** — 在 session 完成的 `finally` 块中调用，涉及两处：

1. `src/atticus/executor/handlers/inspection_handler.py::_run_inspection` (line ~342):

```python
    finally:
        if completed:
            await unregister_trace(trace_id)
            # Clean up large tool result artifacts for this session
            from atticus.agents.core.backend import cleanup_session_artifacts
            cleanup_session_artifacts(session_id)
```

2. `src/atticus/api/chat/chat.py::_process_in_background` (line ~152):

```python
    finally:
        logger.info("chat background finally block (trace_id=%s, completed=%s)", trace_id, completed)
        if completed:
            await unregister_trace(trace_id)
            # Clean up large tool result artifacts for this session
            from atticus.agents.core.backend import cleanup_session_artifacts
            cleanup_session_artifacts(session_id)
        if send_lock_key_arg:
            await release_send_lock(send_lock_key_arg)
```

**设计决策**：
- **同步 `shutil.rmtree`**，不用 `asyncio.create_task`：session artifacts 目录小（通常 <100 文件），`rmtree` 在 local/emptyDir 上耗时 <10ms，不值得引入异步复杂度
- **`ignore_errors=True`**：目录不存在或已被清理不报错
- **在 `finally` 中而非单独的后台 job**：直接复用已有的 session 完成信号，无需新增调度基础设施
- 不在 `unregister_trace` 内部耦合，保持 trace 管理和 artifact 管理的关注点分离

**Chat session 特殊考虑**：
- Chat 是多轮对话，每条消息共享同一 `session_id`
- `_process_in_background` 的 `completed` 在每次消息处理完成后为 `True`
- 因此每条消息处理完后就会清理 artifacts
- 这是正确的行为：大结果在当轮处理完后不再需要（eviction 已将 ToolMessage 替换为 preview），下一轮对话若需要会重新获取
- 如果要保留 artifacts 到整个 chat session 结束，需要另加 session 级别的"最终关闭"信号，但目前 Atticus 没有这样的概念（chat session 没有明确的"结束"），所以 per-message 清理是合理的折中

### 5. 外部命令依赖 Checklist

DeepAgents `FilesystemMiddleware` 注册 7 个工具，以下是各工具的外部命令依赖和当前 Atticus 环境可用性：

| 工具 | 外部命令依赖 | 当前是否可用 | 备注 |
|------|-------------|------------|------|
| `ls` | 无（Python `Path.iterdir()`） | ✅ 可用 | |
| `read_file` | 无（Python 文件读取） | ✅ 可用 | |
| `write_file` | 无（Python 文件写入） | ✅ 可用 | |
| `edit_file` | 无（Python 字符串替换） | ✅ 可用 | |
| `glob` | 无（Python `Path.rglob()`） | ✅ 可用 | |
| `grep` | **`rg`（ripgrep）** | ⚠️ 需安装 | 优先 `rg --json -F`，无则 fallback Python 逐文件搜索（慢） |
| `execute` | 任意 shell 命令 | ❌ 未暴露 | Backend 未实现 `SandboxBackendProtocol`，工具被 middleware 过滤 |

**需要安装的命令**：

- [x] `rg`（ripgrep）— **必装**，`grep` 工具的主要实现

**不需要安装的命令**：

- `jq` — `read_file` 的 truncation 提示中建议 agent 用 `execute(command='jq ...')` 格式化 JSON，但因 `execute` 工具未暴露，agent 实际无法调用。**暂不需要安装**；若未来启用 `execute` 则需要加上
- 其他 shell 工具 — 同理，因 `execute` 未暴露，agent 无法执行任何 shell 命令

**安装方式**：

**devcontainer（本仓库）**：`.devcontainer/Dockerfile` 的 apt 安装列表加 `ripgrep`：

```dockerfile
RUN apt-get update && export DEBIAN_FRONTEND=noninteractive \
    && apt-get -y install --no-install-recommends \
        build-essential \
        curl \
        git \
        vim \
        ripgrep \
    && apt-get clean -y && rm -rf /var/lib/apt/lists/*
```

**生产镜像（外部仓库）**：需在生产 Dockerfile 中同样加 `ripgrep`。Debian bullseye/bookworm 官方仓库已包含此包，Alpine 用 `apk add ripgrep`。

## 不做什么

- 不改 deepagents 库代码
- 不改 `read_file` 的 offset/limit 行为（它本身逻辑正确，问题在于单行超长 JSON 不适合行级分页，属于数据特征问题）
- 不改 checkpoint 或 MongoDB 配置
- 不额外引入 CronJob / sidecar 清理方案（进程自身有权限删文件，且复杂度更低）

## 多线程隔离

| 场景 | 行为 |
|------|------|
| 同 Pod 并发多个 session | 每个 session 独立子目录 `{artifacts_dir}/{session_id}/`，互不干扰 |
| 同 session 并发多个 tool call | `tool_call_id` 由 LLM 生成，在 session 内唯一，无冲突 |
| 多 Pod（K8s replicas） | 各 Pod 有独立的 `emptyDir`，天然隔离 |

`sanitize_tool_call_id` 存在理论碰撞风险（`a.b` 和 `a_b` 映射到同一文件名），但 LLM 生成的 tool_call_id 格式为 `call_` + 随机字符串，实际不会出现此类碰撞。

## K8s 部署注意事项

**仓库内无 K8s manifest**（生产部署配置在其他仓库），需在部署侧配置：

```yaml
# Deployment spec (示意)
containers:
  - name: atticus
    volumeMounts:
      - name: agent-artifacts
        mountPath: /data/atticus_artifacts  # 与 artifacts_dir 配置一致
volumes:
  - name: agent-artifacts
    emptyDir:
      sizeLimit: 2Gi  # 按预估大结果总量设置
```

配置中心设置：`artifacts_dir = /data/atticus_artifacts`

**为什么用 `emptyDir`**：
- Pod 级生命周期，Pod 重建自动清空（与大结果的临时性一致）
- 不依赖 PVC 或 hostPath
- 生产默认值建议改为 `/data/atticus_artifacts`（`/tmp` 可能受 ephemeral storage 限额影响）

## 重启韧性 & 清理保障

| 场景 | 影响 | 处理 |
|------|------|------|
| Session 正常完成 | `finally` 块触发 `cleanup_session_artifacts` | 立即删除 session 子目录，无残留 |
| Session 异常中断（进程未 crash） | `finally` 块仍会执行（Python 保证） | 同上，正常清理 |
| Pod crash / OOM kill | `finally` 未执行，artifacts 残留在 emptyDir | Pod 重建时 emptyDir 整体清空 |
| Pod 正常重启（graceful shutdown） | `finally` 已清理当前 session | emptyDir 清空兜底残余 |
| Inspection recovery 重跑 | `TraceRecoveryJob` 用同一 `session_id` 重新 `agent.run` | 旧 artifacts 已被清理或 Pod 重建已清空；agent 重新调用工具获取数据 |
| Checkpoint degraded（当前现状） | Checkpoint 因 `DocumentTooLarge` 写入失败 | offload 后大结果不进 state，checkpoint 体积大幅缩小，此问题大概率消失 |
| Chat 消息处理完成 | 每轮消息的 `finally` 块清理当前轮的 artifacts | 下一轮若需要会重新获取；eviction 已将 ToolMessage 替换为 preview |

**三层清理保障**：
1. **主动清理**（首选）：session `finally` 块中同步 `shutil.rmtree`
2. **被动清理**（Pod 级兜底）：K8s `emptyDir` 随 Pod 生命周期自动清除
3. **OS 级兜底**（本地开发）：`/tmp` 由系统 tmpwatch/systemd-tmpfiles 定期清理

## 验证方式

- 启动 `make dev-local`，运行一次巡检任务（inspection）
- 检查 `{artifacts_dir}/{session_id}/large_tool_results/` 下运行期间有文件生成
- 检查巡检完成后 `{artifacts_dir}/{session_id}/` 目录已被删除（`cleanup_session_artifacts` 生效）
- 检查 `/tmp/atticus.log` 不再出现 `Checkpoint put failed (degraded): 'update' command document too large`
- 检查日志中出现 `Cleaned up session artifacts: {path}` 确认清理执行
- 运行第二个并发巡检，确认文件写入不同 session 子目录
- 在 Langfuse trace 中确认 agent 调用 `read_file("/large_tool_results/...", offset=X, limit=Y)` 正常返回
