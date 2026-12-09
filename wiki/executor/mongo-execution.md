---
type: tech-doc
summary: Mongo 执行 job：仅允许白名单内写操作(无读)，参数缺失/错误转结构化 error 而非抛异常，best-effort callbackUrl 回调，无内建幂等需调用方自保
sources:
- src/atticus/executor/handlers/mongo_execution_handler.py#register()
- src/atticus/executor/handlers/mongo_execution_handler.py#_execute_mongo()
- src/atticus/executor/handlers/mongo_execution_handler.py#_send_callback()
links:
- executor/dispatch-model.md
hash: 9090e240a2efa686ab9401fed35c3f3c0c9d9b4ac83ff72cdda41830b3e081fd
---

# Mongo 执行 job

把一次 Mongo 写操作（增删改）作为 YJob 异步执行，完成后可选回调外部 URL。用于让外部系统通过 YJob 调度触发 Atticus 库内的数据写入。分发机制见 [[executor/dispatch-model.md]]。

## Scope

覆盖 `mongo_execution_handler` 的操作白名单、参数契约与回调语义。

## Invariants / Do-not-break

- **只允许写操作，且仅白名单内**：`_ALLOWED_OPERATIONS = {insert_one, insert_many, update_one, update_many, delete_one, delete_many}`。`operation` 不在白名单 → 仅告警并返回，不执行。**不提供任何读操作**——这是个执行通道，不是查询通道。
- `collection` 与 `operation` 缺一不可，缺失即拒绝。`database` 可省略，回落 `dynamic_settings.mongodb_database`。
- class name `com.atticus.mongo.MongoExecutionJob` 是与 YJob Admin 的契约。

## 执行与回调

handler 校验 params 后 `run_on_main_loop(_execute_mongo(params))`。`_execute_mongo` 按 operation 分派到对应 motor 调用，每种返回结构化结果（`inserted_id(s)` / `matched+modified+upserted` / `deleted_count`）。

参数缺字段或类型不对时返回 `{"ok": False, "error": ...}` 而非抛错；motor 异常被捕获同样转成 `{"ok": False, "error": str(e)}`。因此"失败"对调用方是数据而非异常。

`callbackUrl` 配置时，**无论成功或失败**都在 `finally` 中 best-effort POST 回调（10s 超时，失败仅告警），payload 含 `operation` / `collection` / `result`。回调不保证送达，调用方不应把它当作强一致的完成信号。

## 幂等说明

此 job 不做幂等保护：YJob 重复触发会重复执行写操作（如 `insert_one` 会插两条）。需要幂等时由调用方在 `filter` / `_id` 层面自行保证（如用 upsert 而非 insert）。
