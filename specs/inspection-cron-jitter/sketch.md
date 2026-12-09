**Workspace**: `inspection-cron-jitter`
**Created**: 2026-06-22
**Input**: 用户描述: "创建巡检任务时自动对其整点cron进行jitter，前后10分钟打散"

---

## 目标

对巡检任务的整点 cron 表达式做随机 jitter，避免大量任务同时在整点触发造成系统尖峰。

核心规则：
- 仅对"整点 cron"（分钟位=0）生效，非整点 cron 不干预
- jitter 范围 ±10 分钟，每个任务随机取 1~10 中的一个值
- 用户在前端创建/编辑时可选 jitter 方向（提前 or 延后）
- 已有历史数据需要通过 API 批量迁移

## 推荐方案

### 1. 后端 — cron jitter 工具函数

新增 `src/atticus/infra/cron_jitter.py`，提供两个核心函数：

```python
def is_on_the_hour_cron(cron: str) -> bool
def apply_cron_jitter(cron: str, direction: str = "after") -> str
```

**`is_on_the_hour_cron`** — 判断是否为"整点 cron"：解析 Quartz 6/7 字段格式，当秒位=`0` 且分钟位=`0` 时返回 True。如 `0 0 * * * ?`（每小时整点）、`0 0 9 * * ?`（每天 09:00）、`0 0 0/2 * * ?`（每 2 小时整点）都属于整点。而 `0 15 * * * ?`、`0 0/5 * * * ?` 不属于。

**`apply_cron_jitter`** — 对整点 cron 施加随机 jitter：
- `direction="after"`：分钟位随机改为 1~10（如 `0 0 9 * * ?` → `0 7 9 * * ?`）
- `direction="before"`：分钟位随机改为 50~59（如 `0 0 9 * * ?` → `0 53 8 * * ?`），同时小时位 -1（需处理跨日 0→23 等边界）
- 非整点 cron 原样返回
- 特殊处理：`0/N` 步进格式的小时位（如 `0 0 0/2 * * ?`）在 before 方向时，只改分钟位为 50~59 不动小时位（因为步进小时不适合做 -1 偏移）

### 2. 后端 — inspection_service 集成

在 `src/atticus/services/inspection_service.py` 的 `create_inspection_task` 和 `update_inspection_task` 中：
- 创建时：从请求体读取 `cronJitterDirection`（可选），如果 cron 是整点且用户指定了方向，调用 `apply_cron_jitter` 后再落库和同步 yjob
- 更新时：如果用户修改了 cron 且新 cron 是整点，同样处理

需在 `CreateTaskBody` / `UpdateTaskBody` 中新增可选字段 `cronJitterDirection: Optional[str]`（值为 `"before"` / `"after"` / `None`）。

### 3. 后端 — 历史数据迁移 API

在 `src/atticus/api/inspection/routes.py` 新增管理接口：

```
POST /atticus/inspection/tasks/migrate-cron-jitter
```

- 请求体：`{ "direction": "auto", "taskIds": [...], "dryRun": true }`
- `direction` 取值：
  - `"before"` / `"after"` — 指定方向全部偏移
  - `"auto"`（默认）— 自动交替分配，奇数序号 before、偶数序号 after，实现真正的双向打散
- `taskIds`（可选）— 指定要迁移的任务 ID 列表；不传则扫描全量整点任务
- 逻辑：扫描目标任务（全量或指定 ID），找出 cron 为整点的，按 direction 策略调用 `apply_cron_jitter` 生成新 cron，更新 MongoDB + 同步 yjob
- `dryRun=true` 时只返回会被修改的任务列表和预览新 cron，不实际写入
- 响应：`{ affected: [{ taskId, taskName, oldCron, newCron, direction }], total: N, dryRun: bool }`

推荐用法：先 `dryRun=true` 预览全量效果，确认后 `dryRun=false` 执行；也可以分批指定 `taskIds` + 不同 `direction` 精细控制

### 4. 前端 — 创建/编辑表单交互

在 `frontend/src/pages/inspection/index.tsx` 的表单提交流程中：

**交互方案**：在用户选完 cron 后、点击「创建/保存」时做检测：
- 如果当前 cron 是整点，弹出一个轻量确认弹窗（Modal.confirm），告知用户"当前为整点执行，建议打散以避免系统尖峰"
- 弹窗主体提供两个醒目的选项按钮（primary 风格）：「提前 10 分钟内随机」「延后 10 分钟内随机」
- 「保持整点」作为底部文字链接呈现（link 样式 + 浅灰色 + 小字），视觉权重最低，不鼓励点击
- 用户选择后将 `cronJitterDirection` 附加到创建/更新请求体中
- 如果 cron 已经是非整点，不弹窗，正常提交

前端需要一个 `isOnTheHourCron(cron: string): boolean` 工具函数，逻辑与后端一致（判断分钟位=0）。

## 改动点

| # | 文件 | 改动内容 |
|---|------|---------|
| 1 | `src/atticus/infra/cron_jitter.py`（新建） | `is_on_the_hour_cron` + `apply_cron_jitter` 两个函数 |
| 2 | `src/atticus/models/inspection_schemas.py::CreateTaskBody` | 新增 `cronJitterDirection: Optional[str]` 字段 |
| 3 | `src/atticus/models/inspection_schemas.py::UpdateTaskBody` | 新增 `cronJitterDirection: Optional[str]` 字段 |
| 4 | `src/atticus/services/inspection_service.py::create_inspection_task` | 读取 `cronJitterDirection`，对整点 cron 调用 `apply_cron_jitter` |
| 5 | `src/atticus/services/inspection_service.py::update_inspection_task` | 同上，cron 变更时处理 jitter |
| 6 | `src/atticus/api/inspection/routes.py` | 新增 `POST .../migrate-cron-jitter` 迁移接口 |
| 7 | `frontend/src/pages/inspection/index.tsx` — `submitForm` | 提交前检测整点，弹窗选择 jitter 方向，附加到请求体 |
| 8 | `frontend/src/pages/inspection/index.tsx` — 工具函数区 | 新增 `isOnTheHourCron()` 前端判定函数 |
| 9 | `tests/test_cron_jitter.py`（新建） | 覆盖整点判定、jitter 方向、边界情况的单元测试 |

## 验证方式

- **单元测试**：运行 `pytest tests/test_cron_jitter.py`，覆盖：
  - 各类整点 cron 正确识别（`0 0 * * * ?`、`0 0 9 * * ?`、`0 0 0/4 * * ?`）
  - 非整点 cron 不被误判（`0 15 * * * ?`、`0 0/5 * * * ?`）
  - `apply_cron_jitter(direction="after")` 分钟位在 1~10
  - `apply_cron_jitter(direction="before")` 分钟位在 50~59、小时位正确 -1
  - before 方向跨日边界（`0 0 0 * * ?` → 小时变 23，分钟 50~59）
  - 步进小时位 before 方向只改分钟不动小时
  - 非整点 cron 原样返回
- **迁移 API**：先 `curl -X POST .../migrate-cron-jitter -d '{"direction":"after","dryRun":true}'` 预览，确认无误后去掉 dryRun 执行
- **前端交互**：创建任务选择"每天 09:00"，提交时应弹出 jitter 弹窗；选择"每 5 分钟"，提交时不弹窗
