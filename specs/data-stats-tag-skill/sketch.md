**Workspace**: `data-stats-tag-skill`
**Created**: 2026-06-24
**Updated**: 2026-06-25 — skill 重写 + LLM 花费数据源切换设计补入；勘误一轮
**Input**: 用户描述: "给 Agent 和告警值班组打标签：业务线 + 标签两个维度；业务线单选必填、标签自由多选；卡片/详情/告警分析头部都展示业务线+标签并加权限；业务线枚举用 business-list.md 这 11 条；按业务线聚合统计"

---

## 目标

给 **Agent** 与 **告警值班组**打两类标记，并支持按业务线聚合统计：

- `business_line`：单选、**业务必填**、值域为固定 11 条枚举（中文 cnName）
- `tags`：多选、用户自由输入、仅格式校验

统计聚合主维为 `business_line`，标签作为筛选条件。

**不做**：标签管理 UI/API（标签自由输入，不维护标签池）；业务线管理 UI（变更靠改代码发版）；yqg_alert 上游 groupTag 体系（不复用/不参考/不展示）；region 维度（不引入）。

> **关联设计文档**：skill 重写 + LLM 花费数据源切换的详细方案见 `~/Desktop/atticus-业务线统计skill-v2设计.md`（草稿）。本文件是 git tracked 的整体规划摘要；两份冲突时**以实际代码为准**，本文件优先级高于桌面那份草稿。

---

## 推荐实现方案

### 数据模型

`agent_config` 与 `alert_group_tags` 各加 `business_line`，`tags` 字段名保留但语义变为自由标签：

```python
business_line: Optional[str] = None  # DB 可空；保存接口层校验业务必填
tags: List[str] = []                 # 自由标签，无标签池校验
```

### 业务线枚举（唯一来源：`business-list.md`，共 11 条）

**存储值用中文 cnName（所见即所存）**；`name` 仅备注、不存；`region` 忽略。

| name（备注，不存） | cnName（**存储 & 展示值**） |
|---|---|
| devops | 运维 |
| centaurus | 业务决策中台 |
| ai | ai中台 |
| bigdata | 大数据 |
| internal | 内部服务 |
| web | 前端 |
| risk | 风控 |
| qa | 测试 |
| cashloan | 现金借贷 |
| credit | 征信 |
| infra | 基础架构 |

枚举常量：`运维 | 业务决策中台 | ai中台 | 大数据 | 内部服务 | 前端 | 风控 | 测试 | 现金借贷 | 征信 | 基础架构`

后端常量 + 前端硬编码同一份；不做 `GET /atticus/business-lines` 接口。

### 校验规则

| 字段 | 规则 |
|---|---|
| `business_line` | **业务必填**（DB 可空，保存接口校验非空）；必须 ∈ 11 条枚举；缺失/非法 → 校验错误 |
| `tags` | 每项 1–32 字符、`^[\w\u4e00-\u9fff\-·/]+$`；最多 5 个；允许空数组；不校验是否在池中 |

### 两套编辑权限（相互独立，不可混用）

- **Agent**：复用现有 `canOperate(record)`（system → `canEditSystemAgent`；custom → `operators` 含当前用户）
- **值班组**：当前用户 `mail` ∈ 该组 `userIds ∪ {leaderUserId}`（含当前值班人范围）；前端禁用仅 UX，**后端强校验**，非成员 `PUT` 返 `PERMISSION_DENIED`

身份比对已确认：上游 `userIds`/`leaderUserId` 即公司邮箱，直接与 `current_user.mail` 比对，无需工号/映射（依据：`EmployeeInfoService.getEmployeeInfoFromOa` 走 `fetchInfoByCompanyEmail`；`auth.py::CurrentUser.mail` 由后端从认证态解析得到）。

### 统计聚合

聚合主维为 `business_line`；统计路由用 `/dashboard/tag-stats`。

---

## 相关改动 & 步骤

### 步骤 1：业务线常量 + 模型字段 + 校验

- `src/atticus/infra/business_lines.py`（**新建**）— 11 条 cnName 常量 + `validate_business_line()` + `validate_tags()` + `BusinessLineValidationError` / `TagValidationError`
- `src/atticus/models/schemas.py` 的 `AgentConfigCreate` / `AgentConfigUpdate` / `AgentConfigResponse` — `business_line: Optional[str] = None` + `tags: List[str] = []`
- `src/atticus/infra/alert_group_tag_store.py` — `alert_group_tags` 文档含 `business_line` + `tags`；upsert 写入两者

### 步骤 2：写入接口（业务线必填 + 标签格式校验）

- `PUT /atticus/agent/config/update/{id}`（`agent_config_routes.py::update_agent_config`）— body 含 `business_line`（业务必填 + 枚举校验）+ `tags`（仅格式校验）
- `alert-analysis/group-tags`（`src/atticus/api/alert_analysis/routes.py`）：
  - `GroupTagsBody` 含 `business_line` + `tags`；PUT 校验业务线 + 成员权限；GET 响应带 `business_line`
  - 成员权限依赖见步骤 2b

### 步骤 2b：值班组成员获取（权限依赖）

- `src/atticus/tools/alert_api/client.py` — `get_group_members(group_id, cookie)` 调 `GET /alert-admin/alertGroup/{id}`，解析 `userIds + leaderUserId`，目标 TTL 缓存 5min
  - 该接口需 cookie（用户态）；只取成员，**不读上游 groupTag 字段**

### 步骤 3：统计聚合

- `src/atticus/infra/stats_store.py::aggregate_by_business_line`
  - 入参 `agent_line_map` / `group_line_map`（`dict[id, business_line]`）
  - 业务线单选，一条记录只归属一个业务线，无复制计数
  - `tags` 作筛选：展开前过滤（agent/group 的 `tags` 含任一筛选值才计入）
  - `total_cost` 按 agent 去重汇总；兜底行 `(未填业务线)` 钉表尾、不参与排序
- `src/atticus/api/dashboard/routes.py::dashboard_tag_stats` — 参数 `business_lines`（多选筛选）+ `tags`（标签筛选）；响应 `rows[]` 含 `business_line` 主键 + 各活动指标列（agent_count / 告警 / 巡检 / 对话 / 反馈率 / llm_cost）

### 步骤 4：前端 UI

Agent 配置页（`config/index.tsx` + `config/edit.tsx`）：
- 编辑表单：`business_line` 单选 `Select`（枚举 options，必填）+ `tags` 多选 `Select mode="tags"`
- 列表卡片：**一行展示**；第一位固定业务线（醒目色 Tag），其后自由标签（中性色 Tag）；超长 `+N`（业务线不被截断，沿用 `TAG_DISPLAY_LIMIT`）
- 卡片标签编辑按钮：受 `canOperate(record)` 控制（无权限隐藏/置灰）
- 右侧详情 Drawer「基本信息」section 含两行：业务线（醒目色）、标签（中性色，无则 `—`），仅展示

告警分析（`alert-analysis/index.tsx` + `components/GroupTagsDrawer.tsx`）：
- 头部 `renderGroupTagsInfo` 整块 chips 区域可点击触发 Drawer（hover/手型；业务线/标签都空时整块也可点）
- 头部同时展示业务线（醒目色，单个）+ 标签（中性色，多个）
- `GroupTagsDrawer`：列 `组名 | 业务线 | 标签 | 更新人 | 时间`；业务线单选下拉（必填）+ 标签 `mode="tags"` 自由输入；按成员权限禁用非成员行；筛选「仅看未填业务线」

### 步骤 5：Skill / CLI（重写新版）

旧 skill 已删除（曾经的 `atticus-stats/` 仅 `stats.py` + `render_report.py` 单表报告），**从空目录起步重写新版**。

新版目录：

```
.cursor/skills/atticus-stats/
├── SKILL.md                # 强引导 4 问 + 工作流
├── scripts/
│   ├── fetch_data.py       # 多接口聚合，输出统一 JSON
│   └── render_report.py    # JSON → 自包含 HTML（inline CSS + JS）
└── assets/
    └── report.css          # 拆出来便于改样式，render 时 inline 进 HTML
```

新版能力（详见桌面设计文档 `~/Desktop/atticus-业务线统计skill-v2设计.md`）：

- **主动引导**：SKILL.md 写死 4 问模板（环境/时间/业务线/标签），`fetch_data.py` 的 `--env` / `--range` 必填，缺即 argparse error
- **多接口聚合**：调 `tag-stats` + `agent-stats` + `alert-stats` + `inspection-stats` + `agent/config/list`（按 limit=500 + skip 翻到 total）+ `alert-analysis/group-tags`，本地 join 出每业务线的下钻数据
- **三段式 HTML 报告**：
  - Tab 1 总览：6 列 hero KPI + 业务线花费 donut（CSS conic-gradient）+ 业务线请求量横向条形 Top 10
  - Tab 2 业务线下钻：每条业务线一张 `<details>` 折叠卡，内含 Top agent / Top 值班组 / 反馈漏斗 / 趋势图（粒度随 range 自适应）
  - Tab 3 异常洞察：反馈率 < 20% 且分母 ≥ 10、未填业务线点名（具体 agent / 值班组）、零活动"幽灵"业务线、业务线-标签交叉分布
- **交互**：tab 切换 / Top-N（5/10/20）/ 表头排序，全部纯 inline JS 不引外部库；图表纯 CSS，HTML 自包含可脱机看
- **视觉调性**：抄 dashboard 三 tab 配色（8 色 `COLORS`）+ 6 列 grid + `border-left: 3px solid #8daaf9` section 标题
- **不做**：同环比、自动化测试、PDF 导出（用户用浏览器打印，CSS 加 `@media print` 微调）

### 步骤 6：LLM 花费数据源切换（独立 PR，可并行）

skill 报告查询花费要可靠、不依赖 InfluxDB / Langfuse 在线，把花费聚合从 InfluxDB 一刀切换到 MongoDB `request_logs.llm_cost`：

- **写入侧**：`langfuse_trace_collector` 写 InfluxDB 时同步 bulk_write 到 Mongo（按 `trace_id` upsert=False，自然跳过孤儿 trace）
- **回填脚本**：一次性把 InfluxDB 历史 `cost_usd` 灌进 Mongo（`upsert=False`，不创建空 request_log）
- **读取侧**：`get_cost_by_agent` 改读 Mongo，走 `[timestamp -1, source 1]` 索引前缀，原生支持任意时间范围查询
- **sanity check**：切换前对比 Mongo vs InfluxDB 同窗口总和，diff < 5% 才切；线上观察一周再清理 InfluxDB 读路径残留

### 步骤 7：测试

- `tests/infra/test_stats_store_tag_aggregate.py` — 按 business_line 单维聚合、`tags` 筛选、`(未填业务线)` 兜底、`total_cost` 不重复、特殊行不参与排序
- `tests/cli/test_stats_cli.py` — 旧 skill 残留物，新版 skill 落地时一并删除；新版不写自动化测试，靠人工 `--env prod --range 7d` 冒烟
- agent config / group-tags 集成测 — business_line 必填+枚举校验、`tags` 仅格式校验、值班组成员权限校验
- LLM 花费切换：上线前 sanity check 脚本（不进 CI，一次性手跑）

---

## 验证方式

- **业务线常量 + 校验（UT）**：运行覆盖 `validate_business_line` 的用例（合法 11 条通过、非法/空报错），`@pytest.mark.parametrize` 覆盖。
- **聚合口径（UT，store 层）**：运行 `tests/infra/test_stats_store_tag_aggregate.py`，验证按 business_line 单维聚合、`tags` 筛选生效、`(未填业务线)` 兜底、`total_cost` 不受影响、特殊行不参与排序。
- **写入接口 + 权限（集成）**：运行 agent config / group-tags 集成测：业务线必填 422、非枚举 422、`tags` 仅格式校验；值班组非成员 `PUT` 返 `PERMISSION_DENIED`、成员可写。
- **新版 Skill（人工冒烟）**：实施后用 `fetch_data.py --env prod --range 7d` 跑一遍，确认 4 问引导触发、JSON 字段齐全；`render_report.py` 出 HTML 后浏览器打开走查 tab 切换 / 业务线下钻 / 异常洞察三段、Top-N 切换、表头排序无 JS 报错；脱机打开仍可看（验证自包含）。
- **LLM 花费切换（人工冒烟）**：collector 双写跑一段后，脚本对比 Mongo `aggregate(llm_cost)` 与 InfluxDB `SUM(cost_usd)` 同窗口总和；diff < 5% 才切读；切完 dashboard 数字与切前对照，无大幅漂移。
- **前端（手动 / AI 浏览器）**：`make dev-local` 启动后走查：Agent 编辑业务线必填校验、卡片一行展示业务线+标签且配色区分、无权限隐藏编辑按钮；告警分析点击头部标签区进 Drawer、非成员只读、业务线单选+标签自由输入保存生效。项目暂无前端 E2E 框架，用 AI 浏览器走查关键路径。

---

## External References

| 类型 | 链接/引用 | 说明 |
|------|-----------|------|
| 业务线清单 | `business-list.md`（用户提供） | 11 条业务线唯一来源；存 cnName，忽略 region |
| 上游成员接口 | `GET /alert-admin/alertGroup/{id}`（yqg_alert） | 取 `userIds + leaderUserId` 做值班组编辑权限 |
| 身份口径依据 | `EmployeeInfoService.getEmployeeInfoFromOa` / `auth.py::CurrentUser` | 上游 userId = 公司邮箱，直接与 `current_user.mail` 比对 |
