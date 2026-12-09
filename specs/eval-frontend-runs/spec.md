# 设计文档：atticus 评测中心前端 — Runs / Results / Reports

**Workspace**: `eval-frontend-runs`
**Created**: 2026-05-28
**作者**: liyanjiao
**Input**: 配合 atticus-lifesaver 的 `analyze-phase` / `result-phase` / `human-review` 三个 sketch，补齐 atticus 前端的 Runs / Result / Report / Samples 页面，并接入实验编辑能力。

---

## 1. 目标与范围

### 1.1 目标

让评测中心前端覆盖 lifesaver 后端已实现的能力：

- 实验主页：spec 摘要 + 最近 5 次 runs 摘要
- 实验全部 Runs 列表
- Run 详情：状态横条 / Result / Report / Samples / Spec snapshot
- 实验编辑（PUT /experiments/:id）
- 权限分层：viewer 看运维状态，admin 看评测结论

为后续的 **AI 助填实验配置** 铺路：抽出 ExperimentForm 受控组件作为前置条件。

### 1.2 不在本批

- 跨 run 趋势分析、实验对比
- 散点图 / 直方图 / 多 run trend 图（lifesaver `analyze-phase` sketch 也明确不在本批）
- 导出 CSV
- AI 助填本身（仅做受控组件铺路，下一批做）
- 报告版本历史（regenerate 是 UPSERT 覆盖）

### 1.3 前置依赖

- atticus-lifesaver `analyze-phase` / `result-phase` / `human-review` 已实现（含 `eval_reports`、`spec_snapshot`、`phase_timeline`、`PUT /experiments/:id`、`POST /runs/:id:cancel`、`POST /runs/:id/report:regenerate`）
- 后端补齐本设计 §6 列出的新增 endpoint 和鉴权改造

---

## 2. 站点结构

### 2.1 路由（Plan C 三层折叠）

```
/experiment                              实验列表（已有，需改造）
/experiment/create                       创建实验（已有）
/experiment/:id                          实验主页（新增 — 取代当前的 spec readonly）
/experiment/:id/edit                     编辑实验（新增）
/experiment/:id/runs                     全部 Runs 列表（新增）
/experiment/:id/runs/:runId              Run 详情（新增）
/experiment/reviews                      我的人审任务（已有）
```

### 2.2 mental model

类比 GitLab Pipelines / GitHub Actions：

- 实验主页 = 仓库 dashboard（spec 摘要 + 最近 pipeline）
- Runs 列表 = 全量 pipelines
- Run 详情 = 单个 pipeline 的执行视图

---

## 3. 权限分层

### 3.1 三类身份

- **未登录 / 不在 `eval_center_viewers`**：根本进不来评测中心（现状）
- **Viewer**：在 `eval_center_viewers` 但不是某实验的 admin
- **Admin**：`experiment_admin` (含 `created_by`) 或 `system_admin`（per-experiment 维度）

### 3.2 字段分层（决策口径）

> Viewer 看 **运维状态**（实验现在怎么样了），Admin 看 **评测结论**（评得怎么样）。

| 数据维度 | Viewer | Admin |
|---|---|---|
| Spec 全部字段 | ✓ | ✓ |
| 编辑 / 复制 / 启动 / 取消 / regenerate | ✗ | ✓ |
| 实验列表行内最近 1 次 run 的 status / phase / 时间 / 用时 | ✓ | ✓ |
| 实验主页最近 5 次 runs 摘要（运维字段） | ✓ | ✓ |
| 实验列表 / 主页 / 详情中的 agreement 数值（κ=0.71 ✓） | ✗ | ✓ |
| 全部 Runs 列表（`/runs`） | redirect 主页 | ✓ |
| Run 详情（所有 Tab） | redirect 主页 | ✓ |
| 我的人审任务页 | ✓（reviewer 即可） | ✓ |

### 3.3 实现要点

- 同一 URL 不做角色 redirect；二级路径（`/edit`、`/runs`、`/runs/:runId`）才 redirect 主页
- `GET /experiments/:id` response 加 `is_admin: bool`，前端凭此分支渲染（不让前端拼系统管理员名单）
- `POST /runs/last-runs` 和实验主页的"最近 5 次"endpoint 按字段分层返回：所有用户拿到运维字段，admin 多拿到 agreement 字段
- 4 个已有 read endpoint（`/runs/:id`、`/runs/:id/result`、`/runs/:id/report`、`/runs/experiments/:id/runs`）补 admin 鉴权（viewer → 403）

---

## 4. 页面设计

### 4.1 实验列表页 `/experiment`（改造）

**新增"最近 run"列**，运维字段对所有 viewer 可见，agreement 数值仅 admin 可见。

**新增"按最近 run 时间排序"切换**（admin 高频）。

**新增 admin 专属筛选 chips**：「有 active run」「最近 failed」「从未运行」。

**操作列**：viewer 只剩"详情"；admin 保留"执行 / 管理员 / 详情菜单"。

**数据**：listExperiments 不动，新增 `POST /runs/last-runs` batch endpoint 按可见行批量拉取，主表格首屏不被阻塞，最近 run 列单独 spinner。

### 4.2 实验主页 `/experiment/:id`（新增，取代当前 spec readonly detail）

**布局**：

```
┌─ 顶 ──────────────────────────────────────────────────┐
│ ← 实验列表 / Risk-Inspection-Eval-2026Q2              │
│                              [编辑] [启动新 run] [复制] │  ← admin only
├─ Spec 摘要（折叠卡片，方案 B） ───────────────────────┤
│ 数据源 / 采样 / phase 超时（顶部条）                   │
│ ▾ helpfulness_judge [llm_judge] [human cal] [κ≥0.6]   │
│ ▸ faithfulness_judge ...                              │
│ ▸ latency_p95 ...                                     │
├─ 最近 Runs（5 条）─────────  [查看全部 →] ──────────┤
│ run_id / 状态 / 用时 / 样本数 / 启动时间 / 操作        │
│  ↑ Viewer 只看运维字段；Admin 多看 "主一致性" 列       │
└──────────────────────────────────────────────────────┘
```

**Spec 摘要（方案 B：配对折叠卡片）**：

- 顶部条：datasource / sampler_strategy / phase_timeouts / analyzer 状态
- 主体：每个 evaluator 一张折叠卡片，卡头一行 chip 显示「kind / 配对的 calibrator / 配对的 agreement method」；展开看 prompt / score schema / 阈值
- 顶部一个"复制为 JSON"按钮（debug 友好）

### 4.3 实验编辑页 `/experiment/:id/edit`（新增）

**实现策略：抽 ExperimentForm 受控组件**（决策见 §5）。

**进入时**：

- 先 GET `/experiments/:id` 拿当前 spec 预填表单
- 同时检查 `has_active_run`（来自实验主页缓存的 last_run 数据）；命中 → 显示阻断卡片，提供「看 run / 取消 run / 返回」三个出口

**保存时**：

- 调 `PUT /lifesaver/experiments/:id`
- 顶部一行温和 info banner："变更仅对新启动的 run 生效，已存在 run 使用历史 spec snapshot"

### 4.4 全部 Runs 列表 `/experiment/:id/runs`（新增 · admin only）

**列**：Run / 状态 / 当前 phase / 样本数 / 主一致性 / 启动时间 / 用时 / 启动人 / 操作

**过滤**：5 个状态 pill（全部 / 运行中 / 已完成 / 失败 / 已取消）+ 3 个高级（run_id 精确匹配 / 启动人 / 时间范围）

**操作列**按状态分支：

- 恒有"查看"
- `running` / `cancelling` 加"取消"
- `waiting_review` 加"催审"（跳 reviews 页 + 自动筛选）
- `completed` 加"重新生成报告"

**数据**：复用现有 `GET /runs/experiments/:id/runs`，加 limit/offset 分页 20/页。

### 4.5 Run 详情 `/experiment/:id/runs/:runId`（新增 · admin only）

#### 4.5.1 整体布局（Plan C：状态横条 + 3 主 Tab）

```
┌─ 状态横条（恒显，独立于 tab；运行中轮询）───────────┐
│ run_a1b2c3d4 [running]    [取消] [重新生成报告]      │
│ 启动 alice@ · 12m30s · 200 样本                      │
│ ✓ sample 42s → ⏳ evaluate 76/200 → result → analyze │  ← chip 串 + 进度条
├─ Tab 栏 ──────────  Spec snapshot ↗ ─────────────┤
│ [📊 Result] [📝 Report] [🔍 Samples 200]           │
└────────────────────────────────────────────────────┘
```

Spec snapshot 折叠到右上链接，点击 → Drawer 用方案 B 卡片渲染（这次 run 用的 spec，与当前 experiment.spec 可能已不同）。

#### 4.5.2 Result Tab

- per-evaluator score_summary：
  - categorical / boolean → 条形图，复用项目已有的 `echarts` + `vue-echarts` 依赖（label + 百分比 bar + 计数）
  - numeric → 4 数字卡片（mean / p50 / p95 / error）
  - text → 1 数字卡片（total / error_count）
- 每个 AgreementSpec 一张卡片：value / threshold / pass-fail / 配对 evaluator 名 / 混淆矩阵（用 echarts heatmap 或纯 HTML 表格皆可，团队偏好哪种就用哪种）
- **混淆矩阵单元格 click → 跳 Samples Tab + URL params 过滤**（呼应"不加 /disagreements endpoint"决策）

#### 4.5.3 Report Tab（方案 C：双栏）

- 左 60%：完整 markdown 渲染（用 `markedGfm.ts` + DOMPurify）
- 右 40%：proposals 卡片 + examples 卡片
- proposals 卡片里的 `supporting_sample_ids` 渲染成 chip，click → 跳 Samples Tab + sample_id 过滤 + 自动打开 Drawer
- status='error' 时显示错误信息 + 显眼的"再次重试"按钮
- status='running' / 报告未生成时显示"等待 analyze 阶段完成"占位

#### 4.5.4 Samples Tab（方案 B：紧凑列 + Drawer）

**列**：sample / scores 摘要（chip 一行） / disagree（chip） / input 摘要 / created / →

**Quick-filter pills（动态从 spec_snapshot 推导）**：

- 恒显示：「全部 N」「出错 N」「sample_id 搜索框」
- 条件显示（spec.result_spec.agreements 非空）：「不一致 N」
- 动态展开：每个 categorical / boolean evaluator 一组 label chips（label 名直接读 ScoreSchema，颜色按位次分配）；numeric / text 不展开
- 多 evaluator 时（>3）label chips 收进"按维度筛选 ▾"下拉

**点行 → SampleDrawer**（详见 §5.2）

**URL 同步过滤**：tab=samples / evaluator=X / label=Y / has_disagreement=Z / sample_id=N / page=K，刷新 / 分享 URL 保留状态。

---

## 5. 关键组件

### 5.1 ExperimentForm 渐进重构

**为 AI 助填铺路**：当前 `edit.tsx` 1494 行 self-managed 状态，无法被外部驱动。最终目标是抽出受控组件，但本批次为控制风险采取渐进路径：

**本批次（编辑实验）**：
- `edit.tsx` 加 `submitMode: 'create' | 'edit'` prop。`edit` 模式调 `PUT /experiments/:id`、`create` 模式保持调 `POST /experiments`。
- 新增 `edit-page.tsx`（~30 行 wrapper），从 path 拿 `:id` 后 mount `<Edit submitMode='edit' experimentId={id} />`，并在 mount 时拉 spec 预填表单、检查 `has_active_run` 渲染阻断卡片。
- `create-page.tsx` 暂为薄包装（沿用 `<Edit />`），后续 AI 助填那批替换。
- `detail.tsx` 沿用 `<Edit readonly />` 不动。

**下一批（AI 助填）**：
- 真正抽出 `ExperimentForm.tsx` 受控组件（props value + onChange）
- `EditPage` / `CreatePage` 加 ChatPanel 双栏布局
- 现有 `edit.tsx` 在那一批被 ExperimentForm + Page wrappers 取代

理由：本批次的核心目标是"打通 PUT 路径 + active run 拦截"，并不必要在同一批里重写 1500 行表单代码——当前 self-managed 状态已经能正常工作；AI 助填那批本来就要重写状态管理（受控化是 AI 注入字段的前置条件），届时一次性做完更聚焦。

### 5.2 SampleDrawer（新组件）

**与 ReviewDrawer 关系**：抽离不复用。共享 `RecordViewer`，复制 ~20 行翻页骨架。

**布局**：1100px 宽 Drawer，左 60% input/output/metadata，右 40% per-evaluator 卡片。

**右栏每个 evaluator 卡片**：

- 头部：evaluator 名 + criterion + 整体结论 chip（一致/不一致）
- 主体：LLM Judge 区 + Calibrator 区 pair-grid（无 calibrator 的不渲染右半边）
- 不一致的卡片黄色边框高亮

**评估人字段（基于实际可拿到的数据）**：

`eval_judgments` 表的固定字段：`evaluator_id` / `evaluator_kind` / `evaluator_version` / `is_calibrator` / `score_*` / `value_*` / `reasoning` / `metadata` (JSONB) / `error_message` / `created_at`。LLM 元信息（model / prompt / token / latency）若被 evaluator 写入则在 `metadata` JSONB 内，前端按 key 存在性渲染（缺则不显示该行，不假设字段必有）。

- **LLM Judge**：evaluator_id / kind / score_data_type / `metadata.*`（按 key 存在性显示：model / temperature / prompt_name / latency_ms / tokens_in / tokens_out / 其它字段透传）/ 评估时间 (created_at)
- **Human Calibrator**：reviewer mail（来自该 sample-evaluator 对应的 review_task.assignee）/ 分配人 (assigned_by) + 时间 (review_task.created_at) / 提交时间 (judgment.created_at) / 重分配次数和前任 reviewer（来自 review_events 中 type='reassign'）/ 是否盲审 (review_task.blind_to 非空 → 显示该 list)
- **Rule**：evaluator_id / kind / `metadata.*`（透传，规则 evaluator 自己写什么就显示什么）/ 评估时间
- **expired / skipped 的 review_task**：右侧不显示 LLM/Calibrator 卡片，直接显示状态 chip + 时间

API 由 `GET /runs/:id/samples/:sample_id` 一次性返回上述聚合数据；review_task 与 review_events 的 join 在 lifesaver 后端完成。

**键盘**：← / → 翻页，遵循当前 Samples Tab 过滤后的列表顺序。

### 5.3 usePolling hook（新基础设施）

```typescript
usePolling({
  fetcher: () => Promise<T>,
  shouldPoll: () => boolean,        // 终态返回 false 自动停
  interval: number,                 // 默认 5000ms
  pauseWhenHidden: true,            // document.visibilitychange 自动暂停
  onData: (T) => void,
})
```

各页面按 §6.1 表格配置。所有写操作（cancel / regenerate / 启动 run）成功后立即 `pull()` 一次再恢复轮询。

---

## 6. 接口契约

### 6.1 轮询配置

| 页面 | endpoint | 开启条件 | 间隔 | 关闭条件 |
|---|---|---|---|---|
| 实验列表 + 实验主页 | `/runs/last-runs` 或 `/recent` | 有 active run 行 | 5s | 全部进入终态 |
| Run 详情状态条 | `/runs/:id` | active 中 | 3s | 终态 |
| Run 详情 Result Tab | `/runs/:id/result` | active + phase ∈ {result,analyze} | 10s | response 非空 |
| Run 详情 Report Tab | `/runs/:id/report` | regenerate 中 / phase=analyze / running | 5s | updated_at 推进 |
| Run 详情 Samples Tab | — | — | 不轮询 | 用户翻页 / 手刷 |

### 6.2 新增 endpoint（lifesaver 侧）

| Method | Path | 鉴权 | 返回 |
|---|---|---|---|
| `POST` | `/lifesaver/runs/last-runs` | viewer | `{ exp_id: { last_run, is_admin, [agreement?] } }`，agreement 字段仅 is_admin=true 时返回 |
| `GET` | `/lifesaver/runs/:run_id/samples` | admin | 分页样本列表 + 顶部 counts（total / error / disagreement） |
| `GET` | `/lifesaver/runs/:run_id/samples/:sample_id` | admin | record + per-evaluator judgment + calibrator pair + 评估人元信息 |

> `/runs/:run_id/samples/:sample_id` 与 toolkit 的 `get_record_detail` 数据结构相似但**独立实现**，鉴权路径不同。toolkit 保留给 eval-runtime。

### 6.3 已有 endpoint 鉴权改造

四个 GET endpoint 补 `CurrentUserDep` + `experiment_admin or system_admin` 校验：

- `GET /lifesaver/runs/:id`
- `GET /lifesaver/runs/:id/result`
- `GET /lifesaver/runs/:id/report`
- `GET /lifesaver/runs/experiments/:id/runs`

`GET /lifesaver/experiments/:id` response 加 `is_admin: bool`。

### 6.4 不动

- `/lifesaver/toolkit/*` 4 个 endpoint：保留为 eval-runtime 内部数据通道，前端不消费

---

## 7. 关键 UX 决策汇总

| # | 决策 | 选择 | 理由 |
|---|---|---|---|
| 1 | 站点层级 | 三层折叠（实验主页 / runs 列表 / run 详情） | mental model 与 GitLab Pipelines 一致；信息分层清晰 |
| 2 | 权限分层口径 | 运维字段所有 viewer 可见，评测结论仅 admin | 运维状态属于"实验现在怎么样"，对 viewer 是合理需求 |
| 3 | Spec 摘要展示 | 配对折叠卡片（方案 B） | 凸显"evaluator-calibrator-agreement"配对关系 |
| 4 | Run 详情布局 | 状态横条独立 + 3 Tab + Spec snapshot 链接（方案 C） | 状态条独立轮询不被 tab 切换干扰；Tab 数收敛 |
| 5 | Result Tab 可视化 | 条形图 + 混淆矩阵 + agreement 卡片（方案 B） | 直接用 `/result` 数据；纯 CSS 不引图表库 |
| 6 | Report Tab 布局 | 双栏 markdown + 结构化侧栏（方案 C） | proposals/examples 字段被有效利用，sample_id chip 跳转 |
| 7 | disagreement endpoint | 不新增，复用 `/samples?has_disagreement=evaluator_id` | confusion_matrix 已在 `/result` 内；查具体案例点矩阵单元格跳 Samples |
| 8 | Samples Tab 表格形态 | 紧凑列 + Drawer（方案 B） | 列数与 evaluator 数解耦 |
| 9 | quick-filter pills 来源 | 从 spec_snapshot 动态推导 | 避免硬编码 label，适应任意 ScoreSchema |
| 10 | SampleDrawer 复用方式 | 抽新组件 + 共享 RecordViewer | 数据源不同，单一职责清晰；ReviewDrawer 不被掺杂 |
| 11 | 实验列表最近 run 数据 | 新增 batch endpoint `POST /runs/last-runs` | 主列表 endpoint 不动；run 摘要可独立轮询 |
| 12 | ExperimentForm 复用 | 抽公共受控组件（方案 C） | 为 AI 助填铺路；受控形态本就是必做工作 |
| 13 | active run 时编辑拦截 | 进入页面即检查 + 阻断卡片 | 比让用户填完表单才被 reject 体验好 |
| 14 | 字段破坏性变更确认 | 不需要二次确认对话框 | spec_snapshot 已封存历史 run，新 spec 仅作用于新 run |
| 15 | phase_timeline 可视化 | 步进式 chip + evaluate 阶段进度条（方案 B） | chip 表达阶段感，phase_counts 提供细粒度 |
| 16 | Cancel 确认 | 单次 modal + 软取消语义说明 | 把"已写数据保留 / 不可恢复"明确告知 |
| 17 | Regenerate 反馈 | 4 阶段状态机（空闲 / 触发 / 轮询 / 完成或失败） | updated_at 推进作为完成信号 |
| 18 | Run 列表导出 CSV | 不做（待需求） | 本批次范围已满；YAGNI |

---

## 8. 文件结构（参考）

```
frontend/src/pages/eval/
  routes.ts                              新增几个 path 常量
  index.tsx                              改造：listExperiments + last-runs 列
  layout.tsx                             不变
  edit.tsx                               重命名 → ExperimentForm.tsx，受控化
  detail.tsx                             改成实验主页（spec 摘要 + 最近 5 runs）
  edit-page.tsx                          新增 ExperimentEditPage（PUT）
  create-page.tsx                        新增 ExperimentCreatePage（POST，从 edit.tsx 拆出 submit 逻辑）
  reviews.tsx                            不变
  runs/
    list.tsx                             新增：全部 Runs 列表
    detail.tsx                           新增：Run 详情（状态条 + Tabs）
    result-tab.tsx                       新增
    report-tab.tsx                       新增
    samples-tab.tsx                      新增
    spec-snapshot-drawer.tsx             新增（用 ExperimentForm readonly 渲染）
  components/
    ExperimentForm.tsx                   重构：从 edit.tsx 拆出，受控
    SpecCardList.tsx                     新增：spec 摘要折叠卡片（方案 B）
    SampleDrawer.tsx                     新增（与 ReviewDrawer 并列）
    PhaseTimeline.tsx                    新增：chip 串 + 进度条
    AgreementCard.tsx                    新增：含 confusion_matrix
    ScoreDistributionBar.tsx             新增：CSS 条形图
    ReviewDrawer.tsx                     不变
    RecordViewer.tsx                     不变（被 SampleDrawer 复用）
    ScoreInput.tsx                       不变
  hooks/
    usePolling.ts                        新增
    useExperiment.ts                     新增（封装 GET /experiments/:id + is_admin）
  resources/
    lifesaver.ts                         新增 updateExperiment / batchLastRuns / getRunResult /
                                         getRunReport / cancelRun / regenerateReport /
                                         listRunSamples / getRunSampleDetail
```

---

## 9. 后续工作（不在本批）

- AI 助填实验配置（在 ExperimentEditPage / CreatePage 加 ChatPanel）
- 跨 run 趋势分析 / 实验对比 / κ 演变图
- Samples Tab 导出 CSV / Run 列表导出 CSV
- 报告版本历史（regenerate 保留旧版）
- 实时 SSE 推送替代轮询
