---
name: external-skill-llm-validation
overview: 把 external skill 的两层校验（SKILL.md 内容安全 + MCP 契约完整性）合并到一轮 LLM 异步判定。同步路径只保留 schema/size/单文件三类硬规则；语义校验、prompt injection 检测、MCP 依赖匹配都交给 LLM。触发点放在 agent_config save，按 (agent, skill) 维度存校验状态；fail-closed：未 verified 的 skill 对 LLM 不可见，LLM 调用失败永远停 verifying 等 Pod 重投。
todos:
  - id: validator-slim
    content: external_skill_validator.py 删除 fenced/command/local-ref 三套语义规则与对应常量/error codes，保留 schema 与 size
    status: completed
  - id: external-skill-spec-fields
    content: agent_config.external_skills[i] schema 加 verification_status/reason/issues/mcp_missing/mcp_resolved/verified_at 字段；Pydantic / mongo 模型同步
    status: completed
  - id: llm-validator
    content: "新增 src/atticus/services/external_skill_llm_validator.py: validate_skill_for_agent() + SkillValidationResult（仿 classify_mcp_tools，纯文本 + JSON 解析，单轮同时输出 content_verdict 与 mcp_resolved/missing）"
    status: completed
  - id: verify-service
    content: "新增 src/atticus/services/external_skill_verify_service.py: schedule_skill_verify / _run_verify / scan_pending_and_reschedule（仿 mcp_verify_service；锁 key 用 external_skill:<agent_config_id>:<item_id>:<sha>）"
    status: completed
  - id: save-trigger
    content: agent_config create/update 路由在写库后按 diff 触发：新增/sha 变化的 skill 重校；mcp_servers 集合变化时重校全部 skill
    status: completed
  - id: add-flow-slim
    content: external_skill_service.add_or_refresh_skill 退化为纯"拉 md → schema 校验 → OSS 覆盖写 → upsert version"，不再触发 LLM；接口响应也不再带 verification_status
    status: completed
  - id: loader-filter
    content: loader.get_external_skill_specs_for_agent 改为读 agent_config.external_skills[i].verification_status，仅 verified 进 registry（缺省视为 verified 兼容历史）
    status: completed
  - id: startup-scan
    content: main.py lifespan 加 _external_skill_verify_periodic_scan：扫 agent_config.external_skills[i].verification_status == verifying，启动即扫 + 300s 周期
    status: completed
  - id: routes-contract
    content: "external_skill_routes.py: 清理 3 个不再产生的错误码；GET /content 不变；agent_config create/update 响应可选携带异步调度统计"
    status: completed
  - id: frontend-status-badge
    content: edit.tsx 卡片 + 详情 Modal 增加 verifying/rejected 状态徽章；mcp_resolved 用 tooltip 显示 "tool ← server" 映射；ExternalSkillRef 增 verification_status/reason/mcp_missing/mcp_resolved 字段
    status: completed
  - id: frontend-toast
    content: add 流程 toast 改为 '已加入草稿，保存配置后将自动校验'；config save 成功后 toast 提示 '配置已保存，外部 skill 正在后台校验，请稍后刷新页面查看结果'；清理 SKILL_ERROR_LABELS 里的 3 个旧错误码
    status: completed
  - id: tests
    content: 瘦身 test_external_skill_validator.py；新增 test_external_skill_llm_validator.py / test_external_skill_verify_service.py / test_loader_verified_filter.py / test_save_trigger.py
    status: completed
  - id: spec-active
    content: specs/.active 指向 external-skill-llm-validation；CHANGELOG.md 加 entry
    status: in_progress
isProject: false
---

# External Skill LLM 异步校验

## 决策快照

- **A1 全异步**：agent_config save 接口立刻返回；后台 LLM 跑校验。
- **B 混合**：schema/体积/单文件目录留代码硬规则；脚本/本地引用/prompt injection/MCP 契约 四类全交给 LLM。
- **C1 二分**：LLM 输出 `pass | reject`（终态由 content_verdict + mcp_missing 共同决定）。
- **D fail-closed**：未 verified 的 skill 对 LLM 完全不可见；LLM 调用失败 → 保持 verifying，靠 Pod 启动 scan 重投。
- **E** 不做管理员强存通道。
- **Q1a** 历史 agent_config.external_skills[i] 缺省值视为 verified（loader 默认值兜底，无需写迁移脚本）。
- **Q2** 同步路径删除 `script_lang_forbidden` / `script_command_pattern` / `has_local_refs` 三套规则与对应错误码。
- **Q3c** 前端不轮询不订阅；save 后弹 toast 引导用户稍后刷新页面查看校验结果。
- **Q4a** save 接口立即返回，external_skills[i] 初始化为 verifying。
- **两层合一**：content 安全检查 + MCP 契约匹配并入**同一轮 LLM 调用**；任一不通过 → rejected。
- **校验粒度 per-(agent, skill)**：状态写到 `agent_config.external_skills[i]`，`external_skill_versions` 退化为内容元数据 + OSS 引用，不再承担校验态。
- **触发点 = agent_config save**：`/skill/add` / `/skill/refresh` 不再触发 LLM（用户那时只是"加入草稿"，真正生效是保存配置）。
- **diff-aware**：save 时 diff，新增 / sha 变化的 skill 重校；`mcp_servers` 集合变化时重校全部 skill；其他无关变更（agent_name / description 等）不触发。

## 流程图

```mermaid
flowchart TD
    A["POST /skill/add (草稿)"] --> A1["拉 md + schema/size 校验"]
    A1 -->|fail| AZ["422 业务码"]
    A1 -->|pass| A2["OSS 覆盖写 + upsert external_skill_versions"]
    A2 --> A3["响应 201 (不含 verification_status)"]

    B["POST /agent/config/update (save)"] --> B1["写库"]
    B1 --> B2[compute_skill_verify_diff]
    B2 -->|"new / sha changed / mcp 集合变了"| B3[schedule_skill_verify]
    B1 --> BR[接口立即 200]
    B3 --> C["llm_task_pool"]
    C --> D["read OSS 拉 SKILL.md 全文"]
    D --> E["收集 mcp_servers + 每个 server 的 tool 列表"]
    E --> F["validate_skill_for_agent (LLM 单轮)"]
    F -->|verdict=pass & mcp_missing=[]| G["writeback verified"]
    F -->|verdict=reject 或 mcp_missing!=[]| H["writeback rejected"]
    F -->|LLM 异常| K["保持 verifying，等 scan 重投"]

    L["coordinator 装配 registry"] -->|读 agent_config.external_skills[i].verification_status| M{verified?}
    M -->|yes| N[进入 prompt 与 tool registry]
    M -->|no| O[对 LLM 完全不可见]
```

## 一、数据模型

### 1.1 `agent_config.external_skills[i]` 新增字段

之前每项只有 `{item_id, commit_sha, name, description, mcp_servers_snapshot, mcp_tools, body_size}`。新增（向后兼容，旧文档读出来时缺省值由代码兜）：

```
verification_status   : "verifying" | "verified" | "rejected"  (default: "verified" for backward compat)
verification_reason   : str                                   (rejected 时必填)
verification_issues   : list[dict]                            (LLM 详细 issue 列表，运营复盘用)
mcp_resolved          : list[dict]                            (每条 {"tool": "...", "server": "..."} ─ 已匹配的依赖关系)
mcp_missing           : list[str]                             (未匹配的 server 名)
verified_at           : datetime
```

修改位置：
- [`src/atticus/models/schemas.py`](src/atticus/models/schemas.py) 中的 `ExternalSkillRef` 定义
- [`src/atticus/business/config.py`](src/atticus/business/config.py) 中 `BusinessConfig.external_skills` 的 schema 描述

### 1.2 `external_skill_versions` 保持不变

恢复为纯内容元数据 + OSS 引用，不再承担 verification 字段。这条版本表的"per-sha 全局唯一"语义只覆盖：内容元数据、OSS 路径、ref_count。

### 1.3 索引

mongo agent_config 上新增（用于 startup scan）：

```python
await collection.create_index(
    [("external_skills.verification_status", 1)],
    name="external_skill_verify_status_idx",
)
```

## 二、代码硬规则瘦身（`src/atticus/services/external_skill_validator.py`）

保留：

- `_split_frontmatter` + `frontmatter.name / description` 必填
- `body_size` 计算 + `HARD_SIZE_LIMIT` / `SOFT_SIZE_LIMIT`
- `_normalize_mcp_tools`
- `ValidationOutcome` 数据类

删除：

- `_FENCED_LANG_BLACKLIST` / `_FENCED_LANG_WHITELIST_DOC`
- `_COMMAND_TOKENS` / `_LINE_START_CMD_PATTERN` / `_PIPE_EXEC_PATTERN` / `_EVAL_EXEC_PATTERN`
- `_MD_LOCAL_REF_PATTERN`
- `_find_fenced_blocks` / `_scan_body_for_commands` / `_strip_fenced_blocks` / `_scan_body_for_local_refs`
- `ERROR_CODES` 中 `script_lang_forbidden` / `script_command_pattern` / `has_local_refs`

`validate_skill_content` 主流程对应 4-5 步只保留前两步（size + frontmatter）。

同时删除 [`src/atticus/services/agent_config_validator.py:303`](src/atticus/services/agent_config_validator.py) 的 `_missing_mcp_tools_for_skill` 与 [`src/atticus/services/external_skill_service.py:353`](src/atticus/services/external_skill_service.py) 的 `_missing_mcp_tools` ─ MCP 契约判定改由 LLM 负责，硬规则路径全部清掉。

## 三、LLM 单轮校验（新文件 `src/atticus/services/external_skill_llm_validator.py`）

仿 [`src/atticus/infra/builtin_capability.py`](src/atticus/infra/builtin_capability.py) 里 `classify_mcp_tools` 的纯文本调用 + 手动 JSON 解析。

```python
@dataclass
class SkillValidationResult:
    content_verdict: Literal["pass", "reject"]
    content_reason: str             # reject 时必填
    content_issues: list[dict]      # [{type, line?, evidence}]
    mcp_resolved: list[dict]        # [{tool, server}]
    mcp_missing: list[str]          # 未找到提供方的 server name

async def validate_skill_for_agent(
    skill_md: str,
    skill_mcp_tools: list[str],
    agent_mcp_servers: list[dict],   # 每项含 name + 已知 tool 列表
) -> SkillValidationResult: ...
```

prompt 三件事：

1. **内容安全**：脚本/命令样态（任何会被人类复制执行的 shell/python/helm/terraform/gh/aws/kubectl/...）、本地相对路径引用、prompt injection。
2. **MCP 匹配**：对每个 `skill.mcp_tools` 条目（含点 / 裸名都接受），从 `agent.mcp_servers` 列表中找语义匹配的 server（按 name、tool 名前缀、tool 名同义、描述语义都可作为信号）。
3. **JSON schema 显式声明**：去 ```json 围栏 → `json.loads` → 字段缺失 / 类型不对抛 `RuntimeError` 让调用方走 verifying。

特别提示：`agent_mcp_servers` 携带每个 server 的 tool 列表，数据源是 `mcp_servers[i].tool_classifications`（MCP verify 完成后会写入这个字段）。若 MCP verify 未完成 → tool 列表为空，但 LLM 仍可凭 server name 做粗匹配。

## 四、异步调度服务（新文件 `src/atticus/services/external_skill_verify_service.py`）

完全照抄 [`src/atticus/infra/mcp_verify_service.py`](src/atticus/infra/mcp_verify_service.py) 的骨架。复用：

- `atticus.infra.mcp_verify_lock`：lock_key 改用 `external_skill:<agent_config_id>:<item_id>:<sha>`，前缀区分
- `atticus.infra.llm_task_pool.get_task_pool` + `PRIORITY_BACKGROUND_CHECK`
- `atticus.infra.trace_heartbeat.get_pod_id`

主要接口：

```python
async def schedule_skill_verify(agent_config_id: str, item_id: str, commit_sha: str) -> None
async def _run_verify(agent_config_id: str, item_id: str, commit_sha: str, lock: str) -> None
async def scan_pending_and_reschedule() -> None
```

`_run_verify` 关键路径：

```
load agent_config + 找到 external_skills[i]      (找不到 → 静默退出，可能是被 diff 删了)
read_external_skill(item_id, sha) 从 OSS          (miss → 写 rejected, reason="OSS 内容丢失")
collect agent_mcp_servers 含 tool_classifications
validate_skill_for_agent(md, skill.mcp_tools, agent_mcp_servers)
  ├─ verdict=pass & missing=[] → status=verified, mcp_resolved=...
  ├─ verdict=reject 或 missing!=[] → status=rejected, reason / mcp_missing
  └─ LLM 异常 → 保持 verifying，靠 Pod 启动 scan 重投
```

## 五、agent_config save 触发点（`src/atticus/api/agent/agent_config_routes.py`）

create 路由 / update 路由在写库成功后追加 diff 计算 + 异步调度：

```python
# 写库后
need_reverify_skills = _compute_skill_verify_diff(
    old_doc=old_doc, new_doc=new_doc,
)
for item_id, sha in need_reverify_skills:
    await schedule_skill_verify(str(new_doc["_id"]), item_id, sha)
```

`_compute_skill_verify_diff` 规则（diff-aware）：

```
1. 取 old_doc.external_skills（可能为 None） 和 new_doc.external_skills
2. 把 mcp_servers 的 name 集合分别归并成 old_mcp_set / new_mcp_set
3. mcp_set 变化 → 重校 new_doc 的全部 external_skills
4. mcp_set 未变 → 仅重校：
   - 新增的 skill（按 (item_id, sha) 比对，old 里没有）
   - sha 变化的 skill（同 item_id 不同 sha）
   - 注意：本次没动过、agent.mcp_servers 也没动过的 skill 不重校（沿用 verified 状态）
5. 同时把"新触发 verifying"的项写回 external_skills[i].verification_status = "verifying"
```

## 六、registry 装配过滤（`src/atticus/agents/external_skills/loader.py`）

`get_external_skill_specs_for_agent` 数据源改读 agent_config：

```python
for raw in agent_config.external_skills:
    status = raw.get("verification_status") or "verified"  # 历史兼容缺省值
    if status != "verified":
        logger.info(
            "skipping un-verified skill: agent=%s item=%s sha=%s status=%s",
            agent_config.agent_name, item_id, sha, status,
        )
        continue
    # 走原有 spec 装配
```

注意：之前依赖 `external_skill_versions.draft` / `ref_count` 决定 spec 是否可用 ─ 不变，那是另一条线（OSS 内容是否存在）。

## 七、Pod 启动 scan（`src/atticus/main.py:140`）

加 `_external_skill_verify_periodic_scan`，初始扫一次 + 300s 周期。`scan_pending_and_reschedule` 实现：

```python
async def scan_pending_and_reschedule() -> None:
    cursor = db.agent_config.find(
        {"external_skills.verification_status": "verifying"},
        {"_id": 1, "external_skills": 1},
    )
    async for doc in cursor:
        agent_config_id = str(doc["_id"])
        for skill in doc.get("external_skills") or []:
            if skill.get("verification_status") == "verifying":
                await schedule_skill_verify(
                    agent_config_id,
                    skill["item_id"],
                    skill["commit_sha"],
                )
```

## 八、`/skill/add` / `/skill/refresh` 退化

移除以下 3 类工作（迁去 agent_config save 触发的 LLM 调用）：

- LLM 内容校验（不在这里跑）
- contract 检查（不在这里跑）

保留：

- 拉 ai-hub 详情 + GitLab raw md
- schema/size 同步校验
- 单文件目录形态校验
- OSS 覆盖写
- `external_skill_versions` upsert

接口响应不再带 `verification_status`，前端"草稿"卡片初始化为 `verifying`（由前端默认值，等 save 时后端写真值）。

## 九、接口契约 & 错误码

- `/agent/config/create` / `/agent/config/update`：响应可选携带 `{verify_scheduled: N}`，前端用于决定是否展示 "正在校验" toast。
- `/skill/add` / `/skill/refresh`：响应去掉 `verification_status` 字段；继续返回内容元数据 + commit_sha。
- `/skill/content`：响应加可选 `verification_status` / `verification_reason` ─ 这两个字段从**调用方提供的 agent_config_id** 上读（路由签名增加 `agent_config_id` 可选 query）。
- 删除错误码：`script_lang_forbidden` / `script_command_pattern` / `external_skill_has_local_refs`。

## 十、前端改造

### `frontend/src/pages/config/edit.tsx`

- `ExternalSkillRef` 接口加可选字段：
  ```ts
  verification_status?: 'verifying' | 'verified' | 'rejected';
  verification_reason?: string;
  mcp_missing?: string[];
  mcp_resolved?: { tool: string; server: string }[];
  ```
- 已加 skill 卡片状态徽章：
  - `verifying` → 灰底 "校验中"
  - `verified` → 不显示（默认）
  - `rejected` → 红底 "已拒绝" + tooltip 显示 `verification_reason` + （若有）`mcp_missing` 列表
- 卡片上原来的 "N/M 依赖 MCP" 徽章数据源改为 `mcp_resolved.length / (mcp_resolved.length + mcp_missing.length)`，hover tooltip 显示完整 `tool ← server` 映射。
- 详情 Modal (`skillDetailModal`) 元信息条加一行：
  - verification 状态条
  - 若有 `mcp_resolved` → 展示映射表
  - 若有 `mcp_missing` → 红字标"缺失依赖"
- `confirmAddSkillsFromRemote` 成功 toast 改为：「已加入草稿（N 个 Skill），保存配置后将自动校验」。
- agent_config save 成功后追加 toast：「配置已保存，外部 skill 正在后台校验，请稍后刷新页面查看结果」（仅当 response 的 `verify_scheduled > 0` 时显示）。
- 移除 `SKILL_ERROR_LABELS` 中三条不再吐出的错误码标签。

## 十一、测试

`tests/services/test_external_skill_validator.py`：删掉 fenced/command/local-ref 三类 case，保留 schema/size。

新增 `tests/services/test_external_skill_llm_validator.py`：

- LLM 返回 valid JSON 时正确解析 `(content_verdict, mcp_missing, mcp_resolved)`
- 返回带 ```json 围栏的 case
- 返回非 JSON / 缺字段时抛 RuntimeError

新增 `tests/services/test_external_skill_verify_service.py`：

- `_run_verify` content_pass + mcp_missing 空 → 写 verified
- `_run_verify` content_pass + mcp_missing 非空 → 写 rejected with mcp_missing
- `_run_verify` content_reject → 写 rejected with reason
- LLM 抛异常 → 保持 verifying（**不**写最终态）
- OSS miss → 写 rejected with `oss_miss` reason
- agent_config 在调度返回后被删除 → 静默退出不写

新增 `tests/services/test_save_trigger.py`：

- agent_config update 时新增 1 个 skill → schedule 调用 1 次
- agent_config update 时 mcp_servers 集合变了 + 既有 5 skill 不变 → schedule 调用 5 次
- agent_config update 时只改了 agent_name → schedule 调用 0 次

新增 `tests/agents/external_skills/test_loader_verified_filter.py`：

- 只 `verification_status=verified` 的 skill 进 registry
- `verification_status` 缺失视同 verified（Q1a）

## 十二、文档

- `specs/external-skill-llm-validation/plan.md` ←——本文件
- 实施完成后 `specs/.active` → `external-skill-llm-validation`
- 提交前在 CHANGELOG.md 加一条 entry
