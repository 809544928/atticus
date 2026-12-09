**Workspace**: `agent-list-multi-field-search`
**Created**: 2026-07-09
**Input**: 用户描述: "Agent列表支持综合搜索，可以按照owner/邮箱搜索/tag搜索/业务线这几个维度去搜索"

---

## 目标

把 Agent 广场（`/config`）现有的搜索框从「只搜 agent_name / description」扩展为**跨字段综合搜索**：
一个搜索框，输入的关键词后端同时匹配 `agent_name`、`description`、`operators`、`created_by`、`updated_by`、`tags`、`business_line` 七个字段，任一命中即返回。

## 已确认的关键决策

- **交互形态**：单搜索框跨字段模糊匹配（`$or`），前端不引入维度切换/多筛选器。
- **owner / 成员邮箱语义**：owner = `operators` + `created_by` + `updated_by`（都是邮箱）。卡片底部展示的是 `updated_by`（最近更新人），也必须能被同一个搜索框命中；"按 owner 搜"和"按邮箱搜"共用同一个入口，不再拆分独立字段。
- **业务线匹配**：`business_line` 是枚举字符串（如「运维」「风控」），子字符串匹配即可，不做「先解析中文→再转枚举」的额外处理。
- **tags 匹配**：`tags` 是字符串数组，MongoDB `$regex` 对数组字段会对每个元素分别匹配，只要有一个 tag 命中就返回，无需 `$elemMatch`。

## 推荐方案

**只改一个函数**：把 [agent_config_store.py::AgentConfigStore._apply_search_filter](src/atticus/infra/agent_config_store.py:29) 的 `$or` 子句从 2 个字段扩展到 7 个字段。其他调用链（`list_configs`、`count_configs`、路由层、前端）**无需改动**，因为它们只透传 `search` 参数。

前端仅调整搜索框 `placeholder` 文案，让用户知道支持哪些维度；查询逻辑和分页逻辑保持不变。

**为什么这样做**：
- 现有 `search` 参数语义就是"综合搜索"，最小改动即可完成。
- 单点扩展 `_apply_search_filter`，风险面小，天然复用 `list_configs` 和 `count_configs` 两个入口。
- 保持"输入即搜索 + 300ms 防抖 + 服务端分页"的现有体验，不需要重构前端状态。

## 改动点

### 后端

- [src/atticus/infra/agent_config_store.py::AgentConfigStore._apply_search_filter](src/atticus/infra/agent_config_store.py:29)
  把当前的 `$or` 从 2 项扩展到 7 项：
  ```python
  search_clause = {
      "$or": [
          {"agent_name":    {"$regex": pattern, "$options": "i"}},
          {"description":   {"$regex": pattern, "$options": "i"}},
          {"operators":     {"$regex": pattern, "$options": "i"}},  # 数组，元素级匹配
          {"created_by":    {"$regex": pattern, "$options": "i"}},
          {"updated_by":    {"$regex": pattern, "$options": "i"}},  # 卡片底部最近更新人
          {"tags":          {"$regex": pattern, "$options": "i"}},  # 数组，元素级匹配
          {"business_line": {"$regex": pattern, "$options": "i"}},
      ],
  }
  ```
  其余逻辑（`re.escape`、`$and` 合并、空串短路）保持不变。

- [src/atticus/api/agent/agent_config_routes.py::list_agent_configs](src/atticus/api/agent/agent_config_routes.py:529)
  更新 `search` 参数的 `description` 文案，让 OpenAPI 文档反映新语义（例：`"Substring match on agent_name / description / operators / created_by / updated_by / tags / business_line"`）。仅文档字符串修改，不改签名。

### 前端

- [frontend/src/pages/config/index.tsx](frontend/src/pages/config/index.tsx:542)
  搜索框 `placeholder` 从 `"搜索 Agent …"` 改为更明确的提示，例如 `"搜索名称 / 描述 / 成员 / 邮箱 / 标签 / 业务线"`。
  `fetchConfigs` 逻辑、防抖、分页、`params.search` 传参一律不动。

- [frontend/src/pages/config/index.tsx:252](frontend/src/pages/config/index.tsx:252)
  顺手把该处注释 `search 走服务端全量匹配 agent_name / description` 改成新语义，避免误导后来的读者。

### 不改的东西

- `AgentConfigStore.list_configs` / `count_configs`：透传 search，不动。
- 数据模型、索引、集合结构：不动，`agent_name` 上已有唯一索引，其他字段搜索走全表扫描；agent_config 集合规模很小（人肉配置），当前不需要为 tags/business_line 建索引。
- system agent 和 custom agent 的前端分组渲染 [config/index.tsx:267](frontend/src/pages/config/index.tsx:267)：搜索命中后仍按 agent_type 分开渲染，不受影响。

## 验证方式

**后端单测**（`tests/` 下参照现有 store 单测风格新增，若无相关文件则新建 `tests/infra/test_agent_config_store_search.py`）：
- 构造 7 个 AgentConfig 分别命中 7 个字段之一（`agent_name` / `description` / `operators` 元素 / `created_by` / `updated_by` / `tags` 元素 / `business_line`），执行 `list_configs(search="...")`，断言：
  - 每个关键词仅命中对应文档
  - 大小写不敏感（例：搜 `RISK` 命中 `business_line="风控"` 之外的 `tags=["risk-eval"]`）
  - 关键词含正则元字符（如 `.` `*`）时不越权匹配（验证 `re.escape` 仍生效）
  - 空 search / 纯空白 search 时返回全部（沿用原短路逻辑）

**接口冒烟**：
- 启动服务，`curl "http://localhost:{port}/atticus/agent/config/list?search=<owner邮箱前缀>"` 期望返回该 owner 相关的 agent；换 tag、业务线名重复验证。

**前端页面验证**：
- 启动前端，进入 `/config` 页面，在搜索框依次输入：agent 名片段、某成员邮箱前缀（如 `zhanghaixin`）、某 tag、某业务线（如 `风控`），期望列表随防抖过滤到对应卡片，system agent 分组和自定义 agent 分组都能命中。
- 输入空串时列表恢复全部；输入 `.*` 等正则字符时不出现异常匹配或报错。
