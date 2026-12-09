# Eval Frontend Runs — 手动验证清单

本批改动横跨 atticus 前端 + atticus-lifesaver 后端，建议按以下顺序手动跑过。

## 启动

```bash
# Terminal 1 — lifesaver
cd /Users/yqg/code/atticus-lifesaver
make server-local

# Terminal 2 — atticus 后端
cd /Users/yqg/code/atticus
make server-local

# Terminal 3 — atticus 前端
cd /Users/yqg/code/atticus/frontend
pnpm dev
```

## Round-trip：lifesaver 后端 API

跑通后端的 pytest，确认 admin 鉴权 / batch endpoints 正常：

```bash
cd /Users/yqg/code/atticus-lifesaver
uv run pytest tests/api/ -v
# 预期：82/82 通过
```

## 1. 实验列表页 `/experiment`

- [ ] 表格显示"最近 Run"列；新增 `viewer/admin` 列差异
- [ ] admin 行可见状态 chip + agreement κ 值 chip；viewer 行不见 κ
- [ ] 操作列：admin 看到 执行 / 管理员 / 详情；viewer 只看到 详情
- [ ] 排序切换：默认创建时间 → 切到"最近 Run 时间"后按 last_run.started_at desc
- [ ] admin 专属 filter chips「全部 / 有 active run / 最近 failed / 从未运行」
- [ ] 启动 run 后：表格立即出现 pending 行，~5s 后转为 running
- [ ] 5s 轮询：active run 行的 status 自动更新；切到后台 tab 暂停

## 2. 实验主页 `/experiment/:id`

- [ ] 顶部：实验名 / meta / 操作按钮（admin 看到编辑/复制/启动新 Run；viewer 看到禁用提示）
- [ ] Spec 摘要：折叠卡片，每行 chip 显示 evaluator kind + score type + calibrator + agreement method
- [ ] 点击展开看 prompt / score schema / 阈值
- [ ] "复制为 JSON" 按钮：复制 spec 完整 JSON 到剪贴板
- [ ] 最近 Runs 表格：5 条，admin only；viewer 看到锁占位 + 管理员名单
- [ ] 表格 5s 轮询；点 Run 行进入 detail
- [ ] "查看全部 Runs →" 链接进入 `/experiment/:id/runs`

## 3. 实验编辑页 `/experiment/:id/edit`（admin only）

- [ ] 进入时检查 active run：命中显示阻断卡片 + 三个出口（看 Run / 重新检查 / 返回主页）
- [ ] 无 active run：表单预填当前 spec，所有字段可编辑
- [ ] 顶部 Alert："变更仅对新启动的 Run 生效..."
- [ ] 顶部标题："编辑实验"
- [ ] 底部按钮："保存"（不是"创建实验"）
- [ ] 取消按钮跳回主页（不是 list）
- [ ] 保存成功 → 跳回主页 + message
- [ ] viewer 直接拼 URL `/experiment/:id/edit`：后端 PUT 拒绝（413/CONFLICT/PERMISSION_DENIED）

## 4. 全部 Runs 页 `/experiment/:id/runs`（admin only）

- [ ] viewer 访问立即 redirect 主页 + warning
- [ ] 状态 chips（5 个）+ 每个有计数；点击切换过滤
- [ ] run_id 搜索 / 启动人 / 时间范围 三个高级过滤
- [ ] 每行操作：「查看」+ active 状态多个「取消」
- [ ] 取消 modal：含软取消语义说明（保留数据 / 不可恢复）
- [ ] 5s 轮询；分页 20/页

## 5. Run 详情页 `/experiment/:id/runs/:runId`（admin only）

### 5.1 状态横条
- [ ] 顶部 sticky，run_id / 状态 chip / 启动时间 / 用时 / 样本数
- [ ] 操作按钮：复制 ID / Spec snapshot / 取消（active 时）/ 前往报告（terminal 时）
- [ ] PhaseTimeline：4 phase chip 串
  - [ ] sample/result/analyze 单 job phase: spinner
  - [ ] evaluate phase: 76/200 子标 + 进度条
  - [ ] 已完成 phase: 绿色 ✓ + 用时
  - [ ] skipped: 灰色斜体
- [ ] error_message 红色 banner（failed run）

### 5.2 Spec snapshot Drawer
- [ ] 点击"Spec snapshot"按钮 → 760px Drawer 打开
- [ ] 内容用 SpecCardList 渲染（与主页一致）

### 5.3 Result Tab
- [ ] per-evaluator 卡片：
  - [ ] categorical/boolean → 条形图
  - [ ] numeric → 4 数字卡片（mean/p50/p95/error）
  - [ ] text → 2 数字卡片
- [ ] AgreementCard：value / threshold pass-fail / 配对样本数
- [ ] 不一致卡片黄色边框
- [ ] 混淆矩阵：单元格点击 → 跳 Samples Tab + URL params 过滤
- [ ] 10s 轮询（active 状态时）

### 5.4 Report Tab
- [ ] 双栏：左 markdown，右 proposals/examples
- [ ] markdown 用 GFM 渲染（含表格 / 代码块 / 列表）
- [ ] proposals 卡片的 sample_id chip 点击 → 跳 Samples Tab + 自动开 Drawer
- [ ] examples 行点击 → 同上
- [ ] 工具条：状态 chip（已生成 / 生成中 / 失败）+ 重新生成按钮
- [ ] 重新生成 4 阶段：触发 → toast → 轮询 5s → updated_at 推进 → 完成 toast
- [ ] status='error' Alert + 再次重试按钮
- [ ] 空状态：active 显示"将自动刷新"，terminal 显示"生成报告"按钮

### 5.5 Samples Tab
- [ ] Quick-filter chips:
  - [ ] 「全部 N」「出错 N」恒显
  - [ ] 「不一致 N」仅当 spec.result_spec.agreements 非空
  - [ ] categorical/boolean evaluator 自动展开 label chips（≤3 evaluator 平铺，>3 收下拉）
  - [ ] numeric/text 不展开 label
- [ ] 表格 4 列：sample / scores chip / disagree / input / created
- [ ] 行点击 → 打开 SampleDrawer
- [ ] URL 同步：刷新保留过滤；从 Result Tab 混淆矩阵点击 / Report Tab 跳转 → 过滤项保留

### 5.6 SampleDrawer
- [ ] 1100px 宽，左 60% RecordViewer（input/output/metadata）
- [ ] 右 40% per-evaluator 卡片
- [ ] 配对的 primary/calibrator 并排显示
- [ ] 不一致卡片黄色边框 + "不一致" tag
- [ ] LLM Judge 卡片：model / prompt / tokens / latency
- [ ] Human Calibrator 卡片：assignee / 分配人 / 提交时间 / 重分配次数 / blind_to
- [ ] Rule 卡片：rule 表达式 / 评估时间
- [ ] ← → 翻页按钮跟随 Samples Tab 当前过滤后的列表顺序

## 6. 跨 Tab 跳转

- [ ] Result Tab 混淆矩阵单元格 click → URL `?tab=samples&evaluator=X&label=Y&calibrator_label=Z` → 进入 Samples Tab + 过滤生效
- [ ] Result Tab "查看不一致案例" → 同上 + has_disagreement=true
- [ ] Report Tab proposal 的 sample_id chip → Samples Tab + 自动开对应 Drawer
- [ ] Report Tab example → 同上

## 7. 轮询行为

- [ ] 切到后台 tab：所有页面停止轮询
- [ ] 切回前台：立即 pull 一次再恢复 cadence
- [ ] 终态（completed / failed / cancelled）：轮询自动停止
- [ ] cancel 后：detail 页 polling 立即 pull 一次

## 8. 权限边界

- [ ] viewer 拼 URL `/experiment/:id/runs` → redirect 主页
- [ ] viewer 拼 URL `/experiment/:id/runs/:runId` → redirect 主页
- [ ] viewer 拼 URL `/experiment/:id/edit` → 后端 PUT 拒绝（前端不阻断）
- [ ] viewer 直接 GET `/lifesaver/runs/:id` → 403
- [ ] viewer 直接 GET `/lifesaver/runs/:id/result` → 403
- [ ] viewer 直接 GET `/lifesaver/runs/:id/report` → 403
- [ ] 列表页 `POST /runs/last-runs` 对所有 viewer 返回 200，但 metrics.agreements 仅 admin 行有

## 9. 已知不在本批

- AI 助填实验配置（ChatPanel 双栏布局）
- 跨 run 趋势分析 / 实验对比 / κ 演变图
- 导出 CSV
- 报告版本历史
- 实时 SSE 推送替代轮询
