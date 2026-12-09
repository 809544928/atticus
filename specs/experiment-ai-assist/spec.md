# 设计文档：评测中心 AI 助填实验配置

**Workspace**: `experiment-ai-assist`
**Created**: 2026-06-10
**作者**: liyanjiao
**前置依赖**: `eval-frontend-runs` 完成（`/experiment/:id/edit` 已通；`edit.tsx` 含 `submitMode` prop 但**尚未真正抽出 ExperimentForm 受控组件**——本批补完）

---

## 1. 目标与范围

### 1.1 目标

在评测中心**实验创建页**和**实验编辑页**接入 AI 对话助填，复用 Agent Harness 范式：

- 后端 source 路由 → 专属 graph + skill + 工具集
- 前端侧面板对话，AI 通过 `EXPERIMENT_PATCH` 协议把增量字段实时回填到表单
- 用户左侧能边看 AI 写表单边对话

### 1.2 不在本批

- 跨 run / 跨 experiment 的智能分析建议（"看你 run 失败率高，建议把阈值降到 0.6"）
- AI 自动启动 run（patch 完只动表单，不调 createRun）
- 实验诊断 / 调参助手（已有 run 之后的优化）

---

## 2. 工作模式

| mode | 触发场景 | AI 行为 |
|------|----------|---------|
| `generate` | 创建页 `/experiment/create`，面板默认展开 | 走 §6 的 5 phase 流程，从零引导出完整 ExperimentSpec |
| `edit` | 编辑页 `/experiment/:id/edit`，面板默认收起，按钮触发 | 基于当前 `experiment_snapshot` 自由对话；**默认只动用户明确提及的字段**（skill prompt 强制约束），AI 自行判断 patch 粒度 |

不设 `field_refine`：评测 spec 的子路径（`evaluators[i].prompt` / `result_spec.agreements[k]`）层级深，"字段锁"难以无歧义表达；用 prompt 约束代替结构约束更可控。

---

## 3. 架构总览

```
前端                                          后端
┌──────────────────────────────┐
│ ExperimentForm (受控)        │              ┌─────────────────────────┐
│  ↑ value, onChange           │              │ chat.py /chat/send       │
│                              │              │  source=experiment_      │
│ ExperimentHarnessPanel       │ ───POST───→ │  harness                 │
│  EXPERIMENT_PATCH 解析       │              │  → ctx[upstream_cookie]  │
│  onPatchApply(patch)         │              │  → ctx[experiment_       │
│   ↓ 合并到 form value        │              │    harness_mode]         │
└──────────────────────────────┘              │  → ctx[experiment_       │
                                              │    snapshot]             │
                                              └────────────┬─────────────┘
                                                           │
                                              ┌────────────▼─────────────┐
                                              │ coordinator_base         │
                                              │  if source == experiment │
                                              │  _harness:               │
                                              │   build_experiment_      │
                                              │   harness_graph()        │
                                              └────────────┬─────────────┘
                                                           │
                                              ┌────────────▼─────────────┐
                                              │ Skill: experiment_       │
                                              │ harness.md (Phase 1-5)   │
                                              │ Tools: 5 个 lifesaver    │
                                              │  代理工具                │
                                              └────────────┬─────────────┘
                                                           │
                                              ┌────────────▼─────────────┐
                                              │ LifesaverClient (httpx)  │
                                              │  Cookie: upstream_cookie │
                                              └────────────┬─────────────┘
                                                           │
                                                           ▼
                                              ┌──────────────────────────┐
                                              │ atticus-lifesaver        │
                                              │  /options/all            │
                                              │  /options/try-sample     │
                                              │  /evaluator/dry-run      │
                                              │  /experiments            │
                                              │  /experiments/validate   │
                                              │   ← 本批新增              │
                                              └──────────────────────────┘
```

---

## 4. PATCH 协议

### 4.1 标记

```
<!-- EXPERIMENT_PATCH -->
{ "name": "...", "spec": { "sampler": { ... } } }
<!-- EXPERIMENT_PATCH_END -->
```

### 4.2 字段表

patch 的字段对应 `CreateExperimentRequest` / `UpdateExperimentRequest` 的顶层结构：

| key | 类型 | 说明 |
|-----|------|------|
| `name` | string | 实验名 |
| `description` | string | 一句话描述 |
| `spec.datasource` | string | 必须由 `get_experiment_options` 返回 |
| `spec.sampler` | object | SamplerSpec 完整对象 |
| `spec.evaluators` | array | EvaluatorSpec 完整数组（覆盖式） |
| `spec.calibrators` | array | EvaluatorSpec 完整数组（覆盖式） |
| `spec.result_spec` | object | { agreements: [...] }（agreements 数组覆盖式） |
| `spec.analyzer_spec` | object \| null | 由 Phase 5 主动询问决定 |
| `spec.phase_timeouts` | object | 一般不动，让 lifesaver 默认值生效 |

### 4.3 协议铁律

1. patch 必须是合法 JSON：无注释、无尾随逗号、无 markdown 围栏
2. patch 是 sparse 的：只放本次确认的字段；不打算改的字段**根本不要写进 patch**
3. **"未指定" ≠ "设为 null"**：null 会清空已有值
4. **数组字段（`evaluators` / `calibrators` / `result_spec.agreements`）必须给完整数组**，覆盖式合并
5. 一条助手消息可以包含多个 patch 块；patch 块外正常对话
6. patch 块本身不写注释、不写解释

### 4.4 覆盖冲突保护（前端实现）

应用 patch 前，前端检查：**对于 patch 涉及的数组字段，自上次 patch / form mount 以来用户是否有未保存的本地修改**？

- 无修改 → 直接应用 + 视觉反馈
- 有修改 → 内联提示「AI 准备覆盖你刚改的 X、Y，是否接受？接受 / 保留我的」（具体形态实现时定）

实现要点：ExperimentForm 维护 `dirtyArrayFields: Set<'evaluators' | 'calibrators' | 'agreements'>`，每次 onChange 命中数组字段时 mark dirty；onPatchApply 命中 dirty 字段时弹确认。

---

## 5. 后端

### 5.1 Source 路由（`coordinator_base.py`）

新增常量与分支：

```python
_EXPERIMENT_HARNESS_SOURCE = "experiment_harness"

# _get_graph 中
if ctx.get("source") == _EXPERIMENT_HARNESS_SOURCE:
    return await self._build_experiment_harness_graph(
        agent_name=agent_name, context=ctx, model_name=model_name,
    )
```

`_build_experiment_harness_graph`：
- LLM 走 `agent_llm_config['experiment_harness']`（与 agent_harness 对称，可独立调优）
- tools = `build_experiment_harness_tools()`（无业务排障工具）
- skill = `EXPERIMENT_HARNESS_SKILL_PATH`（新文件 `skills/experiment_harness.md`）
- system_prompt 拼接：角色 + mode 指令 + 当前 snapshot JSON + 工具列表 + skill 内容 + 通用规则

### 5.2 Chat API 入口（`api/chat/chat.py`）

`SendMessageRequest` 增加字段：

- `experimentHarnessMode: Literal['generate', 'edit'] | None`
- `experimentSnapshot: dict | None`（含当前 form 值 + `experiment_id`（仅 edit）+ `is_admin` 等）

新增 source 分支（与 agent_harness 对称）：

```python
elif raw_source == "experiment_harness":
    log_source = "experiment_harness"
    ticket_id = None
# ...
elif log_source == "experiment_harness":
    eh_ctx: dict[str, Any] = {}
    if req.experimentHarnessMode:
        eh_ctx["experiment_harness_mode"] = req.experimentHarnessMode
    if req.experimentSnapshot is not None:
        eh_ctx["experiment_snapshot"] = req.experimentSnapshot
    upstream_cookie = (
        request.headers.get("X-Prod-Admin-Cookie") or request.headers.get("cookie") or ""
    ).strip()
    if upstream_cookie:
        eh_ctx["upstream_cookie"] = upstream_cookie
    if eh_ctx:
        extra_context = eh_ctx
```

### 5.3 LifesaverClient（新文件 `src/atticus/tools/lifesaver/client.py`）

按 CLAUDE.md 的 HTTP Client 规范实现：

- 共享 `httpx.AsyncClient`（连接池）
- `@with_retry` 指数退避
- 单例工厂 `get_lifesaver_client()`
- 从 `lifesaver_base_url` 配置取（沿用 `lifesaver_record_sync` 的同名配置项）
- 调用时从 `get_request_context().context["upstream_cookie"]` 取 cookie 拼到 `Cookie:` 头

API 方法：
- `get_options() -> dict`
- `try_sample(payload: dict) -> dict`
- `dry_run_evaluator(payload: dict) -> dict`
- `list_experiments(keyword: str | None = None, datasource: str | None = None, page: int = 1, page_size: int = 20) -> dict`
- `validate_spec(payload: dict) -> dict`（调 lifesaver 新增的 /experiments/validate）

### 5.4 Tools（新文件 `src/atticus/tools/lifesaver/tools.py`）

| 工具 | 调用 | 用途 |
|------|------|------|
| `get_experiment_options` | `client.get_options()` | 列出所有可选 datasource、target 字段、model、kind、agreement_method、score_data_type |
| `try_sample_preview` | `client.try_sample()` | 给 datasource + filter，返回一条样本预览（让 AI 拿真实数据校验筛选条件） |
| `dry_run_evaluator` | `client.dry_run_evaluator()` | 三步预览 evaluator：load → select → execute；用于在加 evaluator 前验证 prompt + score schema 实际跑得通 |
| `list_existing_experiments` | `client.list_experiments(keyword=...)` | **仅当用户明示"参考 xxx 实验"时才调**；返回前必须传 keyword（skill 里写死） |
| `validate_experiment_spec` | `client.validate_spec()` | patch 出完后做 round-trip 校验，提前发现 schema / consistency 错误 |

工具签名按 `harness_tools.py` 同模式：pydantic Input model + async handler + ToolDef，统一返回 `_ok({...})` / `_err(...)`。

### 5.5 Skill 文件（新文件 `src/atticus/agents/prompt_template/skills/experiment_harness.md`）

5 phase：

| Phase | 收集字段 | 关键工具 |
|-------|----------|----------|
| 1 评测意图 | `name` / `description` / `spec.datasource` | `get_experiment_options` |
| 2 采样 | `spec.sampler` | `try_sample_preview` |
| 3 评估器 | `spec.evaluators[]`（逐个加） | `dry_run_evaluator`（每加一个就 dry-run 一次） |
| 4 校准 / 一致性（可选） | `spec.calibrators[]` + `spec.result_spec.agreements[]` | （沿用 phase 3 的 dry_run） |
| 5 高级配置（可选） | `spec.analyzer_spec`（主动询问"要不要生成评测报告"，开则取默认 model；不开 → 不出 patch） | `get_experiment_options`（取默认 model） |

`mode == 'edit'` 时跳过 phase 顺序，根据用户当前诉求自由对话；prompt 写死："不要主动改用户没提及的字段；如果觉得某字段值得改进，先用一句话提议征得同意再 patch"。

收尾后调一次 `validate_experiment_spec`：通过 → 提示用户检查左侧无误后保存；失败 → 输出错误信息并继续修。

### 5.6 lifesaver 端新增 endpoint

**新增** `POST /lifesaver/experiments/validate`：

```python
@router.post("/validate", response_model=ApiResponse[ValidateExperimentResponse])
async def validate_experiment_spec(body: ValidateExperimentRequest):
    """Run ExperimentSpec.model_validate against the given payload, no DB write."""
    try:
        ExperimentSpec.model_validate(body.spec)
    except ValidationError as e:
        return ApiResponse(body=ValidateExperimentResponse(
            valid=False, errors=[<格式化的错误列表>],
        ))
    return ApiResponse(body=ValidateExperimentResponse(valid=True, errors=[]))
```

鉴权：`CurrentUserDep` + `eval_center_viewers` 准入（与 GET /experiments 同级）。

---

## 6. 前端

### 6.1 ExperimentForm 受控化（本批真抽）

当前 `edit.tsx`（1621 行）以 `reactive()` 自管状态。本批拆分：

```
frontend/src/pages/eval/
  components/
    ExperimentForm.tsx          ← 新增：受控组件，props { value, onChange, readonly, submitMode }
    EvaluatorForm.tsx           ← 已有，不动
  edit.tsx                       ← 删除（功能拆到 ExperimentForm + create-page + edit-page）
  create-page.tsx                ← 重写：mount <ExperimentForm v-model> + submit POST
  edit-page.tsx                  ← 重写：active-run guard + mount <ExperimentForm v-model> + submit PUT
  detail.tsx                     ← 改：用 <ExperimentForm readonly value={...}> 渲染只读视图
```

**ExperimentForm props**：

```typescript
interface ExperimentFormProps {
  value: ExperimentFormValue;      // { name, description, datasource, sampler, evaluators, calibrators, result_spec, analyzer_spec, phase_timeouts }
  onChange: (next: ExperimentFormValue) => void;
  readonly?: boolean;
  submitMode?: 'create' | 'edit';
  // 数组字段 dirty 状态 — 由父组件读取，决定 patch 应用时是否提示
  dirtyArrayFields?: Set<'evaluators' | 'calibrators' | 'agreements'>;
  onDirtyArrayFieldsChange?: (next: Set<...>) => void;
}
```

子组件（采样配置、evaluator 列表、result_spec 区域）也跟着受控化。

`hydrateExperimentForm` / `hydrateExperimentFormForCopy` 保留——拿来做"页面装载时把后端 ExperimentResponse 转成 ExperimentFormValue"，create-page / edit-page 各自调一次。

### 6.2 ExperimentHarnessPanel.tsx（新增）

骨架复用 AgentHarnessPanel 的对话流（ChatResource send + pollPending、消息列表渲染、按 traceId 反查 dialog 的 polling 模型），**视觉风格不复刻**——实现时另设计；本 spec 不约束样式细节。

### 6.3 patch 解析与应用

`parseAndStripExperimentPatches(content) → { patches, display }`：完全照搬 AgentHarnessPanel 的 `parseAndStripAgentPatches` 思路，标记换成 `EXPERIMENT_PATCH` / `EXPERIMENT_PATCH_END`。

`onPatchApply(patch)` 在父组件（create-page / edit-page）中合并：

```typescript
const applyExperimentPatch = (patch: ExperimentPatch) => {
  const next = deepMerge(formValue.value, patch); // 仅顶层 + spec 顶层字段
  // 数组字段：直接覆盖
  if (patch.spec?.evaluators) {
    if (dirtyArrayFields.value.has('evaluators')) {
      // 弹确认；接受才覆盖
    } else {
      next.spec.evaluators = patch.spec.evaluators;
    }
  }
  // calibrators / agreements 同理
  formValue.value = next;
};
```

### 6.4 布局

**创建页 `/experiment/create`**：

- 左 60%：ExperimentForm
- 右 40%：ExperimentHarnessPanel（mode='generate'，默认展开）
- 用户可手动收起对话面板（点击右上角折叠按钮）；收起后表单全宽
- 收起 / 展开状态持久化到 sessionStorage（同一会话内保持）

**编辑页 `/experiment/:id/edit`**：

- 默认：ExperimentForm 全宽 + 顶部 toolbar 一个「AI 助填」按钮
- 点击「AI 助填」→ 右侧滑出 ExperimentHarnessPanel（mode='edit'）
- active-run 阻断时按钮 disabled + tooltip 说明
- 关闭面板恢复全宽

**详情页 `/experiment/:id` / readonly view**：不接入 AI 助填。

### 6.5 Resource

`frontend/src/resources/lifesaver.ts` 不动（前端不直连 lifesaver 跑 validate；走 chat.send 让后端 tool 调）。

`frontend/src/resources/chat.ts` 的 `sendMessage` 已支持 free-form payload，新增字段 `experimentHarnessMode` / `experimentSnapshot` 直接传即可。

---

## 7. 实现阶段

| 阶段 | 内容 | 可独立交付 |
|------|------|-----------|
| **A** | lifesaver 新增 POST /experiments/validate | 是（独立 PR） |
| **B** | 后端：LifesaverClient + 5 tools + experiment_harness skill + graph 路由 + chat.py source 分支 | 是（可用 curl 测试 chat.send） |
| **C** | 前端：ExperimentForm 受控化（拆 edit.tsx） | 是（不引入 AI；create / edit / detail 仍可用） |
| **D** | 前端：ExperimentHarnessPanel + 双栏集成 + patch 解析 | 依赖 B + C |

---

## 8. 关键决策汇总

| # | 决策 | 选择 | 理由 |
|---|------|------|------|
| 1 | spec 校验 schema 来源 | lifesaver 新增 /validate 端点 | 单一来源；避免 atticus 跟着复制 pydantic schema |
| 2 | edit 模式范围控制 | prompt 约束（"默认只动用户提及字段"） | spec 子路径深，结构化 field_refine 难表达 |
| 3 | source 命名 | `experiment_harness` + `experimentHarnessMode` / `experimentSnapshot` | 与 agent_harness 严格对称 |
| 4 | LifesaverClient 鉴权 | upstream_cookie 透传 | 与 list_authorized_remote_mcps 同模式，无需新增 token 体系 |
| 5 | 数组字段 patch 粒度 | 覆盖式 + dirty 检测确认 | 协议简单；不静默吞用户改动 |
| 6 | analyzer_spec 默认值 | Phase 5 主动询问 | 触发 LLM 调用有成本，不静默开 / 关 |
| 7 | list_existing_experiments 触发 | 仅用户明示"参考 xxx" | 避免每次会话都拉全量浪费 token |
| 8 | ExperimentForm 受控化时机 | 本批一次抽完 | eval-frontend-runs 已规划但未做；本批前置必做 |
| 9 | 编辑页 AI 入口 | 单个「AI 助填」按钮 | mode 由 AI 自判，不暴露多入口 |
| 10 | 视觉风格 | 不复刻 AgentHarnessPanel，实现时定 | 用户对现有面板视觉不满意；只复用交互骨架 |

---

## 9. 不在本批

- AI 触发 createRun / cancelRun / regenerateReport
- 跨实验智能建议、调参助手
- patch 的 undo / redo
- 多人协同时的 OT-style patch 合并
- 视觉风格的最终决议（实现时另起讨论）
