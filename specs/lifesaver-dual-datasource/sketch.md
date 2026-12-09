**Workspace**: `lifesaver-dual-datasource`
**Created**: 2026-07-02
**Input**: 对齐 atticus-lifesaver 后端改造：1) record sync 推送增加 input/output content；2) 前端实验配置支持双 datasource

---

## 背景

atticus-lifesaver 后端已完成：
- 双 Datasource 拆分（`sample_datasource` + `eval_datasource`）
- `datasource_records` 表加 `input`/`output` content 列
- `EmbeddedDatasource`（从本地 PG 读 content）
- Tagger protocol

本次在 atticus 主仓库做两件事：
1. **后端**：`lifesaver_record_sync.py` 推送时把 `request_logs.query` → `input`、`request_logs.answer` → `output` 带上
2. **前端**：实验配置页面支持 `sample_datasource` + `eval_datasource` 双选择器

---

## 第一部分：record sync 推送 input/output

### 当前状态

`_assemble_record()` 返回：
```python
{
    "record_id": trace_id,
    "tags": tags,
    "metadata": metadata,
    "record_start": ts_shanghai,
}
```

推送到 lifesaver 后，`datasource_records` 中 `input`/`output` 为 NULL。评估时必须通过 `atticus_langfuse_trace` datasource 的 resolver 去 MongoDB 取 content。

### 目标

推送时把 content 一并带上：
```python
{
    "record_id": trace_id,
    "tags": tags,
    "metadata": metadata,
    "record_start": ts_shanghai,
    "input": doc.get("query"),      # request_logs.query → input
    "output": doc.get("answer"),    # request_logs.answer → output
}
```

这样 `eval_datasource: "embedded"` 就能直接从 PG 读 content，不再依赖 MongoDB。

### 改动点

| 文件 | 改动 |
|------|------|
| `src/atticus/services/lifesaver_record_sync.py` — `_assemble_record()` | 返回 dict 增加 `input` 和 `output` 字段 |
| `src/atticus/services/lifesaver_record_sync.py` — `SyncParams` | 新增 `embed_content: bool = True` 开关（可选，方便回退） |

### 注意事项

- `request_logs.query` 和 `request_logs.answer` 可能是大 JSONB（几十 KB），批量推送时注意 payload 大小
- 可考虑降低 `_BATCH_POST_SIZE`（当前 200）来控制单次请求体大小，或按需保持不变（sync API 本身已有 batch 处理）
- `COALESCE` 语义保证：如果旧记录已经有 content（比如之前手动推入），传 `None`（query/answer 为空）不会擦除
- MongoDB 中 `query` 字段可能是 string 或 dict，`answer` 同理；直接透传即可，lifesaver 存为 JSONB

---

## 第二部分：前端支持双 Datasource

### 当前状态

- `ExperimentBasicFormValue.datasource: string | undefined` — 单个数据源选择
- `fromExperimentFormValue()` 把 `basic.datasource` 写入 `spec.datasource` 和顶层 `datasource`
- `hydrateExperimentForm()` 从 `exp.datasource` 读取填充表单
- 后端 API 已兼容：接受旧 `datasource` 字段，也接受新 `sample_datasource` + `eval_datasource`

### 目标

表单「基本信息」区从单个数据源选择改为：
- **采样数据源**（`sample_datasource`）：必填，决定从哪里采样
- **评估数据源**（`eval_datasource`）：可选，默认等于采样数据源，决定评估时从哪里取 content

### 改动点

| 文件 | 改动 |
|------|------|
| `components/ExperimentForm.tsx` | `ExperimentBasicFormValue` 增加 `eval_datasource: string \| undefined`；表单渲染增加第二个数据源选择器（折叠在「高级」或直接显示） |
| `experimentFormHydrate.ts` — `HydrateTargets.basicForm` | 增加 `eval_datasource` 字段 |
| `experimentFormHydrate.ts` — `hydrateExperimentForm()` | 从 `exp.sample_datasource` / `exp.eval_datasource` 读取（兼容旧 `exp.datasource` 回退） |
| `experimentFormHydrate.ts` — `fromExperimentFormValue()` | spec 中写 `sample_datasource` + `eval_datasource`（不再写 `spec.datasource`）；顶层保留 `datasource`=`sample_datasource` 兼容旧后端 |
| `create-page.tsx` | payload 增加 `sample_datasource` + `eval_datasource`（或直接靠 spec 传递） |
| `edit-page.tsx` | 同上 |
| `index.tsx` | 列表页展示列适配（可选：显示 eval_datasource 标签） |
| `components/SpecCardList.tsx` | spec 预览中展示双 datasource |
| `components/applyExperimentPatch.ts` | AI patch 字段适配 |
| `components/parseExperimentPatch.ts` | AI patch 标签适配 |

### UI 设计

```
┌─ 基本信息 ─────────────────────────────┐
│  名称: [________________]               │
│  描述: [________________]               │
│                                         │
│  采样数据源: [▼ atticus_langfuse_trace] │
│  评估数据源: [▼ embedded (同采样源) ]   │
│      └─ 默认显示「同采样源」占位        │
│         用户可切换为其他数据源           │
└─────────────────────────────────────────┘
```

- `eval_datasource` 为 `undefined` 或空时，含义是"同 sample_datasource"
- 下拉选项第一个为"同采样源（默认）"，value = undefined/null
- 选项列表与 sample_datasource 相同（来自 `/options/all` 的 datasources）

### 兼容策略

| 场景 | 处理 |
|------|------|
| 旧后端（只认 `datasource`） | `fromExperimentFormValue` 仍输出顶层 `datasource` = `sample_datasource` |
| 新后端 + 旧前端 | 后端 `model_validator` 把旧 `datasource` 映射为 `sample_datasource` |
| 新后端 + 新前端 | spec 中 `sample_datasource` + `eval_datasource`，顶层 `datasource` 作为冗余保留 |
| 回显旧实验 | `hydrateExperimentForm` 优先读 `sample_datasource`，fallback 到 `datasource` |

---

## 实施顺序

1. **先做后端 sync 推送 content**（改 `_assemble_record`，一行代码，无破坏性）
2. **再做前端双 datasource**（UI 改动较多，需联调）

---

## 验证方式

- 后端：运行 sync job 后检查 `datasource_records` 中新记录的 `input`/`output` 不再为 NULL
- 前端：创建实验时选择 `sample_datasource="embedded"` + `eval_datasource="embedded"`，spec 正确序列化
- 端到端：用 embedded datasource 创建实验 → 跑 pipeline → evaluator 从 PG 读到 content，不再依赖 MongoDB
