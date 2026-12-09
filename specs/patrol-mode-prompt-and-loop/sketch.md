**Workspace**: `patrol-mode-prompt-and-loop`
**Created**: 2026-05-13
**Input**: 用户描述: "Atticus has a template.jinja2 originally built for online debug purpose, but as system evolved, we introduce a second main usage as patrol — executing SOP thoroughly even no issues found. User only gives an instruction(sop) with no extra investigation context. Need: 1) the prompt 2) a mechanism like ralph loop (superpowers spirit) to make sure the agent never escapes when not done."

---

## 目标

为 Atticus 的 inspection（巡检/patrol）场景创建专用 prompt 模板，使 agent 从"诊断调查员"切换为"SOP 巡逻执行者"——彻底执行每个 SOP 步骤，即使未发现异常也不能跳过或提前结束。

## 背景

当前 inspection handler 已经可以独立运行（定时调度 / 手动触发），但复用的是面向告警诊断的 `template.jinja2`。该模板的 Identity 是"incident diagnosis"，Output Format 是根因分析报告，Investigation Context 带告警元数据 —— 这些对于"无告警上下文、纯 SOP 执行"的 patrol 场景全部不适用。agent 在缺少告警上下文时容易偷懒——快速输出"一切正常"然后结束，未真正调用工具逐步验证。

## 推荐方案

### 改动 1：新建 `patrol_template.jinja2`

复用 `template.jinja2` 的工具/环境/数据源/Skills 段落结构，替换以下段落：

| 段落 | debug 模板 | patrol 模板 |
|---|---|---|
| **Identity** | "Atticus online incident diagnosis system" | "Atticus SOP Patrol Executor" |
| **Role** | 调查根因、收集证据 | 逐步执行 SOP 每个步骤，用工具验证每个检查项 |
| **Investigation Context** | 告警元数据（alert_type, sop_link 等） | 移除；SOP 指令即 query，无额外上下文 |
| **Output Format** | 根因分析报告（摘要/根因/影响/建议/时间线） | SOP 执行报告（逐步 checklist + 每步证据 + 整体结论） |
| **Safety Boundaries** | 生产环境只读限制 | 保留只读限制 + 新增"完成门禁"enforcement |

#### 核心 prompt 策略："Never Escape" enforcement

借鉴 superpowers 的 verification-before-completion + persuasion-principles（Authority + Commitment + Social Proof），在 patrol 模板中内嵌以下强制规则：

```
## Patrol Execution Protocol (NON-NEGOTIABLE)

你的唯一使命是**逐步、完整地**执行 SOP 中的每一个步骤。

### Iron Rules

1. **Checklist Tracking**: 开始执行前，先解析 SOP 提取所有步骤，输出编号 checklist。
2. **Step-by-Step Execution**: 逐步执行，每步 MUST 调用相关工具获取实际数据。
3. **Evidence Before Verdict**: 每步的结论必须附带工具返回的具体数据点（指标值、日志片段、状态码）。无证据 = 未执行。
4. **NO PREMATURE EXIT**: 在 checklist 中任何一步标记为未完成时，你 MUST NOT 输出最终结论。跳过步骤 = 任务失败。
5. **No Shortcut on Normal**: 即使前几步一切正常，也 MUST 继续执行后续步骤。"一切正常"不是提前结束的理由。

### Anti-Escape Triggers

如果你发现自己正在：
- 说"基于以上分析，系统整体正常"但还有步骤未执行 → STOP，继续执行
- 说"其余步骤预计也正常" → STOP，这是猜测，不是验证
- 准备输出最终报告但 checklist 不完整 → STOP，补完

### Completion Gate

只有当 checklist 中**每一步**都有对应的工具调用证据时，才可输出最终报告。
最终报告必须包含完整 checklist 及每步结果。
```

#### 输出格式

**SOP 自带报告格式优先**：如果 SOP 指令中定义了报告模板/输出格式/report schema，MUST 严格按照 SOP 规定的格式输出报告。不得用默认格式覆盖 SOP 自定义格式。

**默认格式（仅当 SOP 未指定报告格式时使用）**：

```
## SOP Execution Report

### Checklist

| # | 步骤 | 状态 | 关键发现 |
|---|------|------|---------|
| 1 | xxx  | ✅ 正常 | 指标值 A=xx, B=yy |
| 2 | xxx  | ⚠️ 异常 | 错误率 5.2% > 阈值 1% |
| ...| ... | ... | ... |

### 异常详情（仅异常步骤展开）
...

### 整体结论
...

### 建议（如有异常）
...
```

对应在模板 prompt 中需增加：

```
### Report Format Rule
- 如果 SOP 指令中包含报告模板、输出格式说明或 report schema，你 MUST 严格遵循 SOP 指定的格式输出最终报告。
- 仅当 SOP 未指定任何输出格式时，使用上述默认 Checklist 报告格式。
- 无论使用哪种格式，每个步骤的工具调用证据要求不变。
```

### 改动 2：coordinator 的 `_build_prompt_config()` 中根据 source 设置 `template_name`

当 `context.get("investigation_context", {}).get("source") == "inspection"` 时，设置 `template_name="patrol_template.jinja2"` 并调整 `role_description`。

inspection handler 无需改动——现有 `{"source": "inspection"}` 已足够。未来真有非 patrol 的 inspection 子类型时再加区分。

## 改动点

- `src/atticus/agents/prompt_template/templates/patrol_template.jinja2` — **新建**，基于 `template.jinja2` 结构，替换 Identity / Role / Output Format / Investigation Context 段落，新增 Never-Escape enforcement 段落
- `src/atticus/agents/core/coordinator_base.py` 或具体 coordinator 子类的 `_build_prompt_config()` — 读取 `investigation_context.source == "inspection"` 时设置 `template_name="patrol_template.jinja2"`
- `src/atticus/executor/handlers/inspection_handler.py` — 无需改动
- `src/atticus/agents/prompt_template/config.py` — 无需改动
- `src/atticus/agents/prompt_template/renderer.py` — 无需改动（已支持 `template_name` 动态选模板）

## 验证方式

1. **单元测试**：在 `tests/` 下新建 test_patrol_template.py，测试 `build_system_prompt()` 在 `template_name="patrol_template.jinja2"` 时渲染出 patrol 模板，确认包含 "Patrol Execution Protocol"、checklist 要求等关键段落，不包含 "incident diagnosis"。
2. **集成验证**：手动触发一次 inspection 任务（run_mode=manual），观察 Langfuse trace 中的 system prompt 是否切换为 patrol 模板。
3. **行为验证**：用一个 3-5 步的简单 SOP 指令触发 patrol，确认 agent 在 trace 中逐步调用工具、输出完整 checklist 报告，而不是提前结束。

## 技术风险与假设

- **假设 deepagents 的 ReAct loop 不需要代码级改动**：用户确认 prompt 层 enforcement 足够，不需要程序级 loop。但 LLM 仍可能偶尔"忘记"规则——后续可观察 Langfuse 数据，如果逃逸率高，再考虑在 `_get_graph()` 中包一层 step-level 检查 middleware。
- **模板复制 vs 继承**：Jinja2 支持 template inheritance（`{% extends %}`），但当前 `template.jinja2` 未拆分为 block 结构。首版直接复制 + 修改，后续可重构为 base + 派生结构。
- **patrol 模板与 SOP harness 的关系**：SOP harness（`_build_sop_harness_graph`）是给用户**编写/优化 SOP** 用的会话模式，patrol 是**执行 SOP** 的自动化模式，两者用途不同、prompt 不同、graph 构造方式也不同（patrol 走正常 coordinator graph，只换 prompt）。
