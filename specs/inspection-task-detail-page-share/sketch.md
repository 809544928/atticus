**Workspace**: `inspection-task-detail-page-share`
**Created**: 2026-07-09
**Input**: 用户描述："巡检详情页支改成单独的页面，不再使用抽屉；页面支持分享按钮" + 后续追加"点击编辑按钮直接就地编辑（不再弹窗），并按双列布局铺满页面"

---

## 目标

- 把 `/inspection` 列表页的"任务配置详情"从右侧 Drawer 改为独立路由页 `/inspection/tasks/:id`。
- 详情页顶部提供**分享**按钮（复制深链到剪贴板）。
- 详情页支持**就地编辑**：点击"编辑"直接切换到编辑态，保存/取消后回到只读态；不再打开弹窗。
- 后端通知/提醒里生成的旧链接切到新路径；列表页对旧短链做 redirect 兜底。

## 实现方案

### 1. 新增独立详情页 `frontend/src/pages/inspection/detail.tsx`

- 路由参数 `useRoute().params.id`；`onMounted` 并行拉取 `InspectionResource.getTask` + `listGroups` / `fetchEmployeesCached` / `listModelOptions` / `fetchCurrentUser` / `systemEditors` / `AgentConfigResource.list`。
- 页面骨架：`--color-sidebar` 灰底 + 白色卡片 + `--shadow-soft` + `--radius-lg`，最大宽度 1440px。
- Hero（顶部）：任务名 + Agent Tag + 元数据行 + 按钮组（编辑 / 历史 / 分享）。
- **只读态**：双列 grid（`minmax(0, 1fr) 460px`）——
  - 左列（`subCol`）：基本信息、调度策略
  - 右列（`subCol`）：通知与输出、可操作成员
  - 下方全宽：巡检指令 → 系统信息
- **就地编辑态**：同一套 `mainGrid + subCol` 骨架，把只读字段替换为 `Form` 表单控件；集成 cron 校验、整点建议 Jitter Modal、SOP 指令优化跳转、burst 配置、autoAdoption 开关等原编辑 Modal 全部逻辑。
- 兜底：`Spin` loading、`Result 404` 任务不存在、`Result error` + 重试按钮。

### 2. 抽离编辑弹窗 `frontend/src/pages/inspection/EditTaskModal.tsx`

- 从 `index.tsx` 抽出的编辑 Modal（cron 校验 / 整点建议 / SOP 跳转 / burst / autoAdoption 等）。
- Props：`open` `mode` `task` + 四类 options；Emits：`update:open` `success`。
- 只供**列表页新建/编辑**使用（详情页已就地编辑，不再调用此组件）。

### 3. 抽离共享 helper `frontend/src/pages/inspection/shared.ts`

- 迁移：`InspectionTask` 类型、`CRON_PRESETS`、`cronToHuman`、`getNextCronTime`、`isOnTheHourCron`、`AGENT_COLORS`、`agentColor`、`fmtTime`。
- 三个原闭包函数 `groupName` / `personName` / `modelDisplayLabel` 改造为接收 options 数组入参的纯函数。

### 4. 列表页 `frontend/src/pages/inspection/index.tsx` 瘦身

- 从 `shared.ts` 复用 helpers；渲染 `<EditTaskModal>` 供新建/编辑。
- 任务名列 `<a>` 与无权限"查看"按钮改为 `router.push('/inspection/tasks/{id}')`。
- 删除 `detailVisible` / `detailTask` / `openDetail` / `<Drawer>` 全部 JSX；删除内联编辑 Modal 与 cron helpers。
- `onMounted` 最前面兜底 `?taskId=` 或 `?editTaskId=` → `router.replace('/inspection/tasks/{id}')` 并 return。
- 文件从 1395 行 → 726 行（-669）。

### 5. 路由注册 `frontend/.maxrc.ts`

新增 `/inspection/tasks/:id` → `@/pages/inspection/detail`，`hidden: true`。

### 6. 后端通知链接切换（3 处 helper）

- `src/atticus/services/inspection_notify.py::_inspection_task_config_url`
- `src/atticus/services/inspection_adoption_reminder.py::_task_detail_url`
- `src/atticus/services/inspection_auto_adoption.py::_task_detail_url`

统一改为 `f"{base}/inspection/tasks/{task_id}"`；`_history_url` 保持不变。

## 关键探索发现

- 前端基于 `@yqg/max` + Vue 3 + `ant-design-vue@4`，路由集中在 `frontend/.maxrc.ts`；已有 `/experiment/:id` 等 `hidden: true` 的动态详情路由参照。
- `InspectionResource.getTask` 已实现：`GET /atticus/inspection/tasks/{taskId}`（`src/atticus/api/inspection/routes.py:416-431`），返回详情所需全字段，后端无鉴权。
- Drawer 头部里"编辑"按钮走 `canOperate(t)` 权限判断（非 operator 且非 system editor 自动隐藏），详情页复用同一判断。
- 复制链接直接复用 `history.tsx::handleShare` 的 `navigator.clipboard` + `execCommand('copy')` 降级模式，不引入新依赖。
- 前端**无巡检相关自动化测试**，UI/E2E 层以人工验证承载；仅后端 3 个 URL helper 加 UT。

## 测试 TC 表

| TC ID | Given/When/Then | 预期结果 |
|-------|----------------|----------|
| TC-001 | 列表页点击任务名或无权限行"查看"按钮 | 跳转 `/inspection/tasks/{id}`，不再出现 Drawer |
| TC-002 | 进入 `/inspection/tasks/{id}` 且任务存在 | 双列渲染基本信息 / 调度策略 / 通知与输出 / 可操作成员，下方渲染巡检指令 + 系统信息，字段与原 Drawer 一致 |
| TC-003 | 点击"分享" | 剪贴板写入 `${origin}/inspection/tasks/{id}` 并 toast；`navigator.clipboard` 不可用时走 `execCommand('copy')` 降级 |
| TC-004 | operator 或 system editor 点击"编辑" | **就地**切换到编辑态（不弹窗），页面双列铺满；保存/取消回到只读态并刷新 |
| TC-005 | 非 operator 且非 system editor 打开详情 | 顶部不显示"编辑"按钮；"历史""分享"仍可用 |
| TC-006 | 点击"历史" | 跳转 `/inspection/history?taskId={id}` |
| TC-007 | 访问 `/inspection/tasks/{不存在的id}` | 显示 `Result 404` + "返回列表"按钮，无控制台报错 |
| TC-008 | 打开后端旧短链 `/inspection?taskId={id}` 或 `?editTaskId={id}` | 列表页 mount 时 `router.replace('/inspection/tasks/{id}')`，落在新详情页 |
| TC-009 | 调用 3 个 helper (`_inspection_task_config_url` / `_task_detail_url` ×2) | 返回 `{base}/inspection/tasks/{id}` 格式，不再包含 `?taskId=` |
| TC-010 | 详情页 mount 时 `getTask` 失败（500 / 网络错误） | 显示 `Result error` + 重试按钮；重试可再次触发 `getTask` |

**测试层**：TC-001~008、TC-010 走人工 UI/E2E；TC-009 UT（`tests/services/test_inspection_notify.py`）。

## 改动点

前端：
- [x] `frontend/.maxrc.ts` — 新增 `/inspection/tasks/:id` 路由（`inspectionTaskDetail`, hidden）
- [x] `frontend/src/pages/inspection/detail.tsx`（新建，1437 行）— 独立详情页，Hero + 只读/编辑双列 grid + 巡检指令 + 系统信息；就地编辑集成全部编辑逻辑（cron 校验 / Jitter / SOP / burst / autoAdoption / submit）
- [x] `frontend/src/pages/inspection/EditTaskModal.tsx`（新建，785 行）— 抽离的编辑 Modal，供**列表页新建/编辑**复用
- [x] `frontend/src/pages/inspection/shared.ts`（新建，381 行）— 共享类型与 helper（cron / agent / group / person / model）
- [x] `frontend/src/pages/inspection/index.tsx` — 从 shared.ts 复用 helpers；渲染 `<EditTaskModal>`；删除 Drawer + 内联 Modal + cron helpers；跳转改 `router.push`；旧短链 redirect 兜底（1395 → 726 行）

后端：
- [x] `src/atticus/services/inspection_notify.py::_inspection_task_config_url` — 返回 `/inspection/tasks/{id}`
- [x] `src/atticus/services/inspection_adoption_reminder.py::_task_detail_url` — 同上
- [x] `src/atticus/services/inspection_auto_adoption.py::_task_detail_url` — 同上；`_history_url` 保持不变（其余为 formatter 自动缩进调整）
- [x] `tests/services/test_inspection_notify.py`（新建，95 行）— 3 个 helper 各覆盖：新路径正确、URL encode、空 base 返回 None、`_history_url` 回归

## 门禁

- [ ] [Gate] 运行 `tests/services/test_inspection_notify.py` → 验证 TC-009
- [ ] [Gate] 手动执行 UI 场景 TC-001~008、TC-010（含就地编辑、旧链接 redirect、非 operator 隐藏编辑、404、分享按钮复制、`clipboard` 降级）
- [ ] [Gate] `make verify-quick` → 后端整体快速回归通过
- [ ] [Gate] 前端 `npx tsc --noEmit` → 无类型错误
