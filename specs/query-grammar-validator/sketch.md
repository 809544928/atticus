**Workspace**: `query-grammar-validator`
**Created**: 2026-04-30
**Input**: 用户描述: "前置增加 validator，在模型输入之后触发静态校验。用于解决 Data query 幻觉，模型的语法有时候会存在问题，还有一些查询表和所在库不匹配问题，安全问题（没有limit）等"

---

## 目标

在 `execute_datasource_query` 执行前插入纯代码的 Grammar Validator，拦截语法错误/安全风险/元数据不匹配的查询，返回结构化错误信息 + 修正建议给 Agent 重试。覆盖全部 6 种引擎：ClickHouse、MySQL、Prometheus、InfluxDB、Hive、Lindorm。

## 推荐方案

将 `execute_datasource_query` 改造为闭包模式（捕获 `data_sources` 上下文），在 HTTP POST 之前调用独立的 `query_validator` 模块进行多层校验。

验证器分 4 层，从最便宜的开始，失败即返回：

```
Layer 0: 安全拦截 — DDL/DML 写操作硬拒绝
Layer 1: 启发式规则 — 跨方言混淆检测 + LIMIT 强制（ClickHouse/Hive/Lindorm）
Layer 2: 结构校验 — 括号匹配、基本 SQL/PromQL/InfluxQL 结构
Layer 3: 语义/存在性校验 — 下游 EXPLAIN（仅 SQL 系）
  - MySQL / ClickHouse / Hive / Lindorm：下游 EXPLAIN
  - InfluxDB：跳过（EXPLAIN 对不存在 measurement 不报错，且本地 measurement 列表校验容易误判，例如配置未穷举 tables 的情况）
  - Prometheus / MongoDB：跳过
```

> 演进说明：早期设计曾有独立的 Layer 2.5（元数据校验）和 InfluxDB 本地 measurement/RP 存在性检查。实际评估后发现这些检查对 SQL 系容易误判（FROM 解析覆盖子查询/CTE 不全），而对 InfluxDB 则容易把"配置里没列 tables 但 prompt 里指定了合法 measurement"的合法场景错判。因此**完全移除**这两类本地元数据校验，Layer 3 统一只做"远程 EXPLAIN"，`tables_metadata` 参数也随之移除。

Layer 3 策略（已验证下游 alert-api 全部支持 EXPLAIN）：
- MySQL / ClickHouse：配置 `enable_layer3_dryrun=true` 后启用（快速，3~200ms，首发默认关闭）
- Hive / Lindorm：需要同时 `enable_layer3_dryrun=true` 和 `enable_dryrun_slow_engines=true`（较慢，500~800ms）
- InfluxDB / Prometheus / MongoDB：始终跳过

返回策略：不静默修正，返回 `{status: "rejected", errors, hints, corrected_query}` 给 Agent，由 Agent 用修正后查询重试。

## 改动点

### 新建文件

1. **`src/atticus/tools/custom_metrics/query_validator.py`** — 验证器核心入口
   - `ValidationResult` dataclass（valid, errors, hints, corrected_query, layer）
   - `validate_query(db_type, query, *, datasource_name=None)` 单一公开入口 — **所有功能开关由内部读 `query_validator_config` 决定，调用方不传特性 flag**
   - 按顺序调用 Layer 0 → 1 → 2 → 3（每层是否执行由内部决定）

2. **`src/atticus/tools/custom_metrics/validator_rules.py`** — Layer 0 + Layer 1 规则
   - `DANGEROUS_PATTERNS`：DDL/DML 写操作拦截规则
   - `GRAMMAR_RULES`：6 种引擎的 reject/require/require_if_aggregate 规则
   - `validate_safety(query)` → ValidationResult
   - `validate_heuristics(db_type, query)` → ValidationResult

3. **`src/atticus/tools/custom_metrics/validator_structure.py`** — Layer 2 结构校验
   - `validate_structure(db_type, query)` → ValidationResult
   - 括号匹配、SQL 结构完整性、PromQL range vector 检查、InfluxQL GROUP BY time() 检查

4. **`src/atticus/tools/custom_metrics/validator_dryrun.py`** — Layer 3 远程 EXPLAIN
   - `dry_run_query(db_type, query, *, datasource_name, timeout_seconds)` → ValidationResult
   - 模块内部读 `dynamic_settings.query_validator_config`，自动决定是否启用 + 是否放行 Hive/Lindorm
   - MySQL/ClickHouse/Hive/Lindorm：模块内部用默认 httpx executor POST `custom_metrics_query_url`，发送 `EXPLAIN {query}`，`status.code != 0 && detail 非空` 判定失败
   - InfluxDB / Prometheus / MongoDB：直接跳过（`DRYRUN_UNSUPPORTED`）
   - `datasource_name` 为 `None` 时跳过（测试/异常场景）
   - 所有异常/超时/格式错误 fail-open（不阻断查询）

6. **`src/atticus/tools/custom_metrics/validator_autocorrect.py`** — Auto-correction
   - `auto_correct(db_type, query, errors)` → str | None
   - ClickHouse: COUNT(*) → count(), NOW() → now(), 补 LIMIT
   - MySQL: ILIKE → LIKE, count() → COUNT(*), HOURS → HOUR
   - Hive/Lindorm: 补 LIMIT

7. **`src/atticus/tools/custom_metrics/datasource_declarations/`** — 按 db_type 定义的数据源声明（代码常量）
   - `base.py` — `DatasourceDeclaration` dataclass
   - `clickhouse.py` / `mysql.py` / `prometheus.py` / `influxdb.py` / `hive.py` / `lindorm.py` — 每个文件定义一个 `DatasourceDeclaration`
   - `__init__.py` — 汇总为 `DATASOURCE_DECLARATIONS: dict[str, DatasourceDeclaration]`
   - 每个声明包含：`db_type`、`dialect`、`prompt_rules`（注入主 prompt 的短版 critical rules，含至多一个 inline example）
   - 完整语法手册不放在代码里，统一指向飞书 wiki [Grammar Essentials — All DB Types](https://fintopia.feishu.cn/wiki/WC1owKB28ifQCmkbzfUcRGbfnEd)，避免代码与文档双轨维护

8. **`tests/tools/custom_metrics/test_query_validator.py`** — 验证器单元测试
   - 按 db_type 分类，用 `@pytest.mark.parametrize` 组织
   - 覆盖：安全拦截、跨方言检测、LIMIT 强制、结构校验、元数据校验、dry-run、auto-correct

### 修改文件

9. **`src/atticus/tools/custom_metrics/tools.py`**
   - `execute_datasource_query` 改为闭包工厂模式：新增 `_create_execute_query_function(data_sources: list[dict])`
   - 闭包内部：从 `data_sources` 中根据 `datasource_name` 查找 `db_type`
   - **动态生成 `datasource_name` 的 enum**：从 `data_sources` 提取 name 列表，作为 Pydantic args schema 的 `Literal[...]` 约束（对齐文档 1 build-time outputs 设计）
   - 在 HTTP POST 前调用 `validate_query(db_type, statement, datasource_name=datasource_name)`（Layer 3 的下游执行由 validator 内部负责）
   - 校验失败时返回 JSON 格式的 rejection 信息
   - `generate_metrics_tools` 和 `get_tool_defs` 改为使用闭包工厂
   - **更新 `execute_datasource_query` tool description**：告知 Agent 查询会被预校验、rejected 时应用 corrected_query 重试

10. **`src/atticus/tools/custom_metrics/__init__.py`** — 补充导出 `validate_query`、`DATASOURCE_DECLARATIONS`（方便外部测试/复用）

11. **主 Agent 系统提示词按需注入 Datasource Declaration + Query Execution Protocol**
    - 涉及文件：`src/atticus/agents/prompt_template/templates/template.jinja2`、`src/atticus/agents/core/coordinator_base.py`
    - 模板新增两个 section（仅当 `datasource_declarations` 非空时渲染）：
      - `## Available Data Sources`，内部按 db_type 分组后：`#### Schema`（instances + tables）→ `#### Critical Query Rules`
      - `## Query Execution Protocol`：告知 Agent "查询被 validator 预校验；rejected 时使用 corrected_query 重试（最多 3 次）"
    - `coordinator_base.py` 新增 async 静态方法 `_build_datasource_declarations(agent_name)`：按 db_type 分组 `biz_config.metrics_sources`，每组关联 `DATASOURCE_DECLARATIONS[db_type]`，输出 list[dict]。`_get_graph()` 在调用 `_build_prompt_variables()` 之后 `setdefault` 注入 `datasource_declarations` 到 `extra_vars`（不污染子类 override 的 sync 版本）
    - 注入内容使用 `prompt_rules`，只覆盖会导致执行失败、空结果或高成本扫描的规则（时间格式、方言硬差异、LIMIT/分区/rowkey 等）；完整语法手册维护在飞书 wiki，避免代码与文档双轨维护
    - 未配置 metrics_sources / declaration 不支持的 db_type / `enable_prompt_injection=false` 的 Agent：返回空列表，对应 section 不渲染，token 开销 0
    - 已配置的 Agent：主 Agent 必看语法参考，减少 validator rejection
    - **保留** `_build_datasource_summary()` 作为"thin catalog"（对齐文档 1 build-time outputs #1），与新增 Critical Query Rules section 互补：前者给路由决策用（哪个 datasource 查什么），后者给写查询用（如何写）

12. **`src/atticus/infra/metrics/query_validator.py`** — Validator 埋点模块（参考 `agent_error.py` 模式）
    - `emit_passed(db_type, datasource)` — 校验通过事件
    - `emit_rejected(db_type, datasource, layer, errors, has_corrected_query)` — 校验失败事件
    - 使用 `InfluxPoint.now()` + `get_influx_writer().emit()`，fire-and-forget
    - 通过 `get_request_context()` 自动获取 `agent_name` 填入 fields
    - 内部 try/except 包裹，埋点失败时 `logger.debug()` 静默忽略
    - **Schema**（单 measurement + event tag）：
      ```
      measurement: atticus_query_validator
      tags:
        event: "passed" | "rejected"
        db_type: "clickhouse" | "mysql" | "prometheus" | "influxdb" | "hive" | "lindorm"
        layer: "safety" | "heuristic" | "structure" | "metadata" | "dryrun"  # 仅 rejected
      fields:
        count: 1
        datasource: str
        agent_name: str
        error_count: int            # 仅 rejected
        first_error: str            # 仅 rejected，截取前 200 字符
        has_corrected_query: bool   # 仅 rejected
      ```
    - 在 validator 核心入口或 `tools.py` 闭包内调用，对业务代码无侵入

## 关键设计细节

### LIMIT 豁免逻辑

对 ClickHouse/Hive/Lindorm，以下场景豁免 LIMIT 强制：
- 纯聚合查询（有 COUNT/SUM/AVG/MIN/MAX 但无子查询返回明细）
- 已有 LIMIT 子句
- SHOW/DESC/EXPLAIN 等元数据查询

检测方式：正则匹配聚合函数 + 检查是否有 GROUP BY 无嵌套 SELECT。

### 闭包改造示意

```python
# validator 内部封装了所有 Layer 3 开关（读 query_validator_config）。
# 调用方只关心 "给我校验这个 query" 三要素：db_type / query / datasource_name。

def _create_execute_query_function(data_sources: list[dict]) -> callable:
    async def _execute(datasource_name, statement, ...):
        ds_config = next(
            (ds for ds in data_sources if ds.get("name") == datasource_name), None
        )
        db_type = ((ds_config or {}).get("type") or "").strip().lower()

        result = await validate_query(
            db_type,
            statement,
            datasource_name=datasource_name,
        )
        if not result.valid:
            logger.warning("Query rejected [%s/%s]: %s", db_type, datasource_name, result.errors)
            return json.dumps({
                "status": "rejected",
                "datasource": datasource_name,
                "db_type": db_type,
                "original_query": statement,
                "errors": result.errors,
                "hints": result.hints,
                "corrected_query": result.corrected_query,
                "suggestion": "Retry with the corrected query, or rewrite based on the errors."
            })

        # 2. Execute (原有逻辑)
        ...
    return _execute
```

### Tool Description 更新

当前 description：
> "Execute a datasource query. MUST call resolve_time_range first. CRITICAL: match query dialect to engine type..."

更新为：
> "Execute a datasource query. The query will be validated for grammar correctness before execution. If the query has grammar issues, it will be rejected with specific errors and a corrected version — retry with the corrected query (up to 3 times). MUST call resolve_time_range first. CRITICAL: match query dialect to engine type..."

### 主 Agent Prompt 注入模板（按需）

在 `template.jinja2` 中新增（仅当 `datasource_declarations` 非空时渲染）：

```jinja2
{% if datasource_declarations %}
## Available Data Sources

{% for decl in datasource_declarations %}
### {{ decl.db_type | title }} ({{ decl.dialect }})

#### Schema
{% for inst in decl.instances %}
- `{{ inst.name }}`: tables = [{{ inst.tables_summary }}]
{% endfor %}

#### Critical Query Rules
{{ decl.prompt_rules }}

{% endfor %}

## Query Execution Protocol

1. Write queries using the Critical Query Rules above.
2. Execute via `execute_datasource_query`.
3. If rejected (status: "rejected"):
   - Review the errors list and use `corrected_query` if provided.
   - Retry. Maximum 3 attempts total.
4. If all 3 attempts are rejected, report the issue to the user with the last error details.
5. If the query succeeds but returns unexpected/empty results, verify:
   - Correct table/measurement name, time range, and field/column names.
{% endif %}
```

### Coordinator 构建逻辑（`_build_prompt_variables`）

```python
from atticus.tools.custom_metrics.datasource_declarations import DATASOURCE_DECLARATIONS

def build_datasource_declarations(metrics_sources: list[dict]) -> list[dict]:
    """Group user-configured instances by db_type, attach static declarations."""
    grouped: dict[str, list[dict]] = {}
    for ds in metrics_sources or []:
        db_type = ds.get("type")
        if db_type in DATASOURCE_DECLARATIONS:
            grouped.setdefault(db_type, []).append(ds)

    result = []
    for db_type, instances in grouped.items():
        decl = DATASOURCE_DECLARATIONS[db_type]
        result.append({
            "db_type": db_type,
            "dialect": decl.dialect,
            "prompt_rules": decl.prompt_rules,
            "instances": [
                {
                    "name": ds.get("name"),
                    "tables_summary": ", ".join(
                        t.get("name", "") for t in (ds.get("tables") or [])
                    ) or "(no tables configured)",
                }
                for ds in instances
            ],
        })
    return result
```

### 规则添加指南（validator_rules.py 文件头注释）

```python
"""Layer 0 + Layer 1 validation rules.

ADDING NEW RULES:
    When you discover a new cross-grammar confusion pattern, add a single tuple
    to the appropriate db_type section in GRAMMAR_RULES:

        ("clickhouse", "reject"): add (r"pattern", "Human-readable error message")
        ("mysql", "require"):     add (r"pattern", "What's required and why")

    Rules are purely declarative. Adding a rule = adding one tuple.
    No changes needed in validator logic or agent prompts.

    Example — LLM uses PostgreSQL's :: cast syntax in ClickHouse:
        (r"::\w+", "Use toType() functions for casting, not PostgreSQL :: syntax"),
"""
```

### Hive/Lindorm 规则（首期）

- Hive reject: `toStartOf*`(ClickHouse), `formatDateTime`(ClickHouse), `ILIKE`(PG), `quantile()`(ClickHouse), `LIMIT N BY`(ClickHouse)
- Hive require: LIMIT（同 ClickHouse 策略）
- Lindorm reject: `JOIN`(不支持复杂 JOIN), `WITH ... AS`(无 CTE), `OVER(`(无窗口函数), `toStartOf*`, `formatDateTime`
- Lindorm require: LIMIT

### 返回格式

校验失败时 Agent 收到的响应示例：
```json
{
  "status": "rejected",
  "datasource": "ops_clickhouse",
  "db_type": "clickhouse",
  "original_query": "SELECT COUNT(*) FROM error_logs WHERE ts > NOW()",
  "errors": [
    "Use count() not COUNT(*) — ClickHouse idiom",
    "Use now() not NOW() — ClickHouse is case-sensitive for functions",
    "ClickHouse queries MUST have LIMIT"
  ],
  "hints": [],
  "corrected_query": "SELECT count() FROM error_logs WHERE ts > now()\nLIMIT 100",
  "suggestion": "Retry with the corrected query, or rewrite based on the errors."
}
```

## 验证方式

1. **单元测试**：运行 `pytest tests/tools/custom_metrics/test_query_validator.py -v`
   - 每种引擎至少 5 个 reject 用例 + 2 个 require 用例
   - 安全拦截覆盖 DROP/DELETE/INSERT/UPDATE/ALTER/TRUNCATE
   - auto-correct 验证修正准确性
   - 元数据校验验证表名/库名匹配逻辑

2. **集成验证**：运行 `pytest tests/tools/custom_metrics/test_tools.py -v`
   - 验证改造后 `execute_datasource_query` 闭包在校验失败时正确返回 rejection
   - 验证校验通过时正常执行 HTTP POST（mock）

3. **手动验证**：启动 Agent，输入已知会触发跨方言混淆的查询，确认返回 rejection 且 Agent 能自动重试成功

4. **监控验证**：确认 rejection 后 InfluxDB 中出现对应 metrics 数据点（`query_validator_rejection_total`）

## 配置项

**单个 JSON 配置 key：`query_validator_config`**

```json
{
  "enabled": true,
  "enable_layer3_dryrun": false,
  "enable_dryrun_slow_engines": false,
  "enable_prompt_injection": true
}
```

| 字段 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `enabled` | bool | `true` | Validator 总开关，关闭后 Layer 3 短路返回 valid。Layer 0/1/2 是纯内存校验，不受此开关影响 |
| `enable_layer3_dryrun` | bool | `false` | 是否对 MySQL/ClickHouse 开启 Layer 3 远程 EXPLAIN。每次查询会多一次 3~200ms 下游调用 |
| `enable_dryrun_slow_engines` | bool | `false` | 是否对 Hive/Lindorm 开启 Layer 3 Dry-run（较慢，500~800ms）。需要 `enable_layer3_dryrun=true` 才会生效 |
| `enable_prompt_injection` | bool | `true` | 是否将 `Datasource Declaration`（Schema / Critical Query Rules）注入主 Agent 系统提示词。关闭后 `_build_prompt_variables()` 不传 `datasource_declarations`，对应 section 不渲染，token 开销归 0。独立于 `enabled`，便于单独灰度和紧急关闭 |

**实现**：在 `src/atticus/infra/config_definitions.py` 注册 `query_validator_config` 为 JSON 类型 dynamic setting，默认值为上述 JSON；在 `src/atticus/tools/custom_metrics/` 下新建 `config.py`：

```python
from pydantic import BaseModel, Field

class QueryValidatorConfig(BaseModel):
    enabled: bool = True
    enable_layer3_dryrun: bool = False
    enable_dryrun_slow_engines: bool = False
    enable_prompt_injection: bool = True

def get_query_validator_config() -> QueryValidatorConfig:
    raw = getattr(dynamic_settings, "query_validator_config", None) or {}
    try:
        return QueryValidatorConfig.model_validate(raw)
    except Exception:
        logger.warning("Invalid query_validator_config, using defaults: %r", raw)
        return QueryValidatorConfig()
```

调用方统一通过 `get_query_validator_config()` 获取，未来扩展字段（如 `dryrun_timeout_ms`、`rejection_alert_threshold`）不用申请新 key。

## 技术风险与假设

1. **data_sources 中 `type` 字段一定存在且值在支持范围内** — 如果 type 为空或未知，Layer 1/2/3 都跳过（只保留 Layer 0 安全校验）
2. **datasource_name 在 `data_sources` 里找不到时不拦截** — 允许用户 prompt 中显式指定未枚举的数据源；闭包只做 Safety（Layer 0）并原样下发，避免误伤
3. **闭包改造不破坏现有调用链** — `generate_metrics_tools` 的返回类型不变，只是内部 handler 从模块函数变为闭包
4. **Layer 3 Dry-run 的网络开销** — MySQL/ClickHouse 的 EXPLAIN 耗时 3~200ms，首发默认关闭；上线观察 Layer 0/1/2 数据后再评估开启
5. **规则的完备性** — 首期规则基于文档已有 + 常见模式，后续可通过添加 tuple 持续迭代
6. **每次 rejection 打 warning 日志** — 格式 `Query rejected [db_type/datasource] layer=...: errors`，用于后续统计 rejection rate

## 本期明确不做

1. **`request_investigation` / 子代理 fallback**（文档 1 第 4 节）
   - 文档推荐当主 agent"不知道查什么"时降级到专家子代理
   - atticus 现状：主 agent 已通过 `execute_datasource_query` + 验证器 loop 覆盖 95%+ 场景
   - 决策：本期跳过；如果上线后数据显示存在"不是语法错误但主 agent 不知道查什么"的长尾问题，再评估

2. **下线 `_build_datasource_summary()` / thin catalog**
   - 现有函数已充当文档 1 说的 thin catalog 角色（主 agent 路由决策用）
   - 与新增 `## Available Data Sources` 是不同层次的信息（前者路由，后者写查询），并存不冲突

## 后续演进（Phase 2，根据数据决定）

上线后观察 rejection 数据和 prompt token 消耗：
- 如果某引擎 rejection rate 居高不下 → 在对应 `datasource_declarations/{db_type}.py` 中补充 `prompt_rules` 或 validator 规则
- 如果某个具体规则频繁触发 → 在 `validator_rules.py` 补规则 + 提供更详细的 error message
- 如果 Datasource Declaration 膨胀导致 prompt 过长 → 退化为按需工具 `get_grammar_reference(db_type)`，由 Agent 主动拉取
- 如果简单 auto-correct 已能覆盖大部分错误 → 考虑静默修正（retry-before-return）减少 round-trip
- Hive / Lindorm 的 grammar essentials 根据实际使用情况扩充
