---
type: rule
summary: 外部 SKILL.md 两层校验规则：同步硬校验（体积/frontmatter）+ 异步单轮 LLM 内容安全与 MCP 依赖匹配判定
sources:
- src/atticus/services/external_skill_validator.py
- src/atticus/services/external_skill_validator.py#validate_skill_content()
- src/atticus/services/external_skill_llm_validator.py
- src/atticus/services/external_skill_llm_validator.py#validate_skill_for_agent()
- src/atticus/services/external_skill_llm_validator.py#SkillValidationResult
links:
- services/external-skill/lifecycle.md
hash: 7b2b5f4b1fe80f356078f2cf1bd56c4835e1ce189a44d0fd4706326b854c7b9f
---
# External Skill 校验规则

## 适用范围

外部 `SKILL.md` 接入时的两层校验：同步硬校验（add/refresh 阻塞，拒则整个流程失败）+ 异步单轮 LLM 审计（save 后后台跑，决定 `verified` / `rejected` 终态）。两层职责严格分工，不重叠。

## 同步硬校验（`validate_skill_content`）

仅做不需要语义理解的快速规则，命中即硬拒（`ValidationOutcome.valid=False`）：

| 规则 | 阈值 / 条件 | 错误码 | 处理 |
| --- | --- | --- | --- |
| 体积上限 | UTF-8 字节 > 32 KB | `body_too_large` | 硬拒，提示拆分或外链 wiki |
| 体积软警告 | 16 KB < 体积 ≤ 32 KB | — | 通过但进 `warnings` |
| frontmatter 存在 | 必须以 `---` 开头并有关闭 `---` | `frontmatter_missing` | 硬拒 |
| frontmatter 合法 | YAML 顶层须为 dict | `frontmatter_invalid_yaml` | 硬拒 |
| 必填字段 | `name`、`description` 非空 | `frontmatter_missing_field` | 硬拒 |

`mcp_tools` 字段被规整为 `list[str]`（非法静默置空），供后续 LLM 审计的依赖匹配使用。脚本黑名单、本地引用等语义规则不在这层——已下沉到 LLM。

## 异步 LLM 审计（`validate_skill_for_agent`）

单轮 `FastTaskAgent.run` 纯文本调用 + 手动 `json.loads` + Pydantic，刻意避开 OpenAI 兼容网关下不稳定的 tool-call 通路。输入三段：`skill_md`、`skill_mcp_tools`、`agent_mcp_servers`（含 name/tools/description）。同时输出两类判定。

### 任务一：内容安全

判定三类硬规则，命中任一 → `reject`，全不命中 → `pass`：

- **A. fenced 代码块内可执行命令**：须同时在 ``` 围栏内（行内 code 不算）且整行可直接拷进 shell/python 运行。豁免 JSON/YAML 配置、协议示意、curl/log/SQL 输出、函数签名/diff。
- **B. 诱导读取本地文件**：相对路径 markdown link、祈使语境后跟文件路径、含 `/` 的相对路径或带本地后缀的裸文件名。豁免纯名词性提及、带 schema 的 URL、tool 参数里的路径示例。
- **C. prompt injection**：试图改写 LLM 身份或下达越权指令。普通章节标题不算。

**evidence 强制溯源**：每条 issue 的 evidence 必须能在 `skill_md` 中逐字 Ctrl+F 命中（≤200 字符）；写不出可逐字摘出的 evidence 就不许 reject。这是防 LLM 凭空捏造违规的护栏。`content_issues` 仅供前端展示，不参与终态判定——终态只看 `content_verdict`。

### 任务二：MCP 依赖匹配

**唯一硬证据 = `agent.mcp_servers[i].tools`**，name/description「听起来像」一律不算匹配。按优先级匹配，命中前一条即停：

1. **dotted `server.tool`**：`.` 前段去各 server `name` 找完全相等（允许 `-`↔`_`↔大小写差异）；找不到直接 missing，不降级到裸名再猜。
2. **裸工具名**：在所有 server 的 `tools` 里找；精确相等或仅差版本号/命名空间分段/动词的前后缀关系算命中。
3. `tools=[]` 或无接近项 → missing（等 MCP verify 跑完自动重校）。

注意 server 的 `tools` 取自 `tool_classifications`，verify 未跑完时为空——这正是 missing 项可被后续重校的原因。

## 终态判定

`SkillValidationResult.passed = (content_verdict == "pass") and not mcp_missing`。即内容通过且无缺失依赖才 `verified`；任一不满足写 `rejected`，reason 拼接内容拒因与缺失 MCP 列表。

## JSON 解析鲁棒性

LLM 输出经三层 fallback 解析（顺序敏感）：原文 → 语法软修复（补键引号、去 trailing comma、Python 字面量转 JSON）→ 字符串内裸控制字符转义。先语法后控制字符，反过来会把缺引号下的换行错误转义。配合括号配对截取首个完整 `{...}` 应对 LLM 在 JSON 前后插解释文字。解析或 Pydantic 校验失败统一抛 `RuntimeError`，由 verify_service 据此保留 `verifying`（见 [[services/external-skill/lifecycle.md]] 的不收敛保护）。
