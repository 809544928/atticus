**Workspace**: `alert-multi-vendor-routing`
**Created**: 2026-06-25
**参考**: Phabricator `D612937`（一份早期多厂商路由实现，其 Redis 结构 / 指标 / fallback 包装可借鉴）

---

## 1. 目标

为「告警分析」「巡检」引入**按场景分池的多厂商模型选择**：

- 池内模型**有序**（位置即优先级，无权重）。
- **首个「未冻结 且 健康」的模型立即选中**；不满足就顺序下移。
- 命中 429 → 按 **capacity_group** 冻结一小段时间（带 jitter）；真失败 → 拉低该模型**健康度**。
  二者都让下一次 `pick` **直接跳过**该模型（不会「先试已冻结的、撞了再换」）。
- 选择与 fallback 是**同一套有序扫描**。
- 顺带把每次主模型调用的 success/failure/429 落成**指标**，供看板观测各模型/组的成功率、429 率、
  QPS，以及**派生**出「上限估计」。

本质：把现有 `llm_fallback_chain` 的「有序 + 调用前剔除 cooldown」（见 `_ordered_active_labels()`）
泛化为：per-scenario 池、per-group 冻结、跨 pod 健康度、可观测。

---

## 2. 范围

**做（本轮）**：
- 场景无关核心 `pick` + per-group 冻结 + 健康度 + 指标 emit；接入**告警**与**巡检**。
- **健康度/指标对 coordinator 主模型全覆盖**：pool 路由的调用 **和** 非 pool（走静态
  `llm_fallback_chain`）的主模型调用都记账 + emit（点 4）。
- **ops 调试接口**（读 Redis 实时态）。

**不做（本轮，后置）**：
- 前端看板 + `read service` 聚合 + **上限估计**的可视化（指标本轮已 emit，数据先攒着，下轮出图）。
- 内容错误（截断/解析失败）计入 health / 触发 fallback（见 §5.4）。
- subagent / fast 模型路由；Chat / agent 默认路由。

**场景无关核心**：`pick(ordered_candidates, tried)` 只吃一个**有序模型 key 列表**，不懂场景语义。
每个场景各写一个「解析候选列表」的小函数，共用同一套选择/冻结/健康度/指标（见 §9）：
- 告警：`alertType → pool.models`（或单模型 → 老链路）。
- 巡检：`[用户选的模型] + defaultPool.models`（或未配 pool → 老链路）。

---

## 3. 术语速查

| 概念 | 维度 | 一句话 | 参与选择? |
|---|---|---|---|
| **pool** | 配置 | 有序模型 key 列表，靠前优先 | 是（提供候选与顺序） |
| **capacity_group** | 账号/配额 | 共享同一限流配额的一组模型（429 联防单元） | 是（冻结按组） |
| **冻结 freeze** | group | 命中 429 后短期不可选，TTL 到期自动解冻 | 是（硬过滤） |
| **健康度 health** | model | 滚动「真失败」成功率，低于阈值则不可选 | 是（硬过滤） |
| **指标 metric** | 每次调用 | 落到 InfluxDB 的 per-call 点，唯一持续落地的历史数据 | 否（只观测） |
| **上限 limit** | model & group | **不是存储量**：看板/ops 读时从指标**现算**的 QPS 上限估计 | 否（只观测） |

> 关键澄清：**没有任何变量/字段/key 叫 limit**。它不被持续计算、不落地、不进选择——
> 只是「指标时序」在看板上的一种**读时解读**（详见 §8）。

---

## 4. 配置（4 项，均为动态配置、可热更）

### 4.1 `alert_analysis_model_routing`（结构不变）

扁平 `{alertType: value}`；`value` = 池名 _或_ 模型名。写模型名 = 维持现状（单模型 +
`llm_fallback_chain`，零回归）；写池名 = 进新路由。

```jsonc
{ "CUSTOMIZE": "pool-non-auto", "APM_SLA": "pool-auto", "default": "gpt-5.5" }
```

### 4.2 `llm_model_pools`（新）

池 = **有序字符串数组**，靠前优先（末位天然是冷备）：

```jsonc
{
  "pool-auto":     { "models": ["gpt-5.5", "gpt-5.4", "opus-4.6"] },
  "pool-non-auto": { "models": ["gpt-5.4", "deepseek"] }
}
```

### 4.3 `llm_model_config`（仅加可选 `capacity_group`）

冻结按 group；缺省 `group = model_key`（每模型自成一组）。同账号/共享配额的模型显式标同 group
即「联防冻结」。`capacity_group` 是路由元数据，构造 LLM 前需剥离，避免传给 LangChain。

```jsonc
"gpt-5.5": { "provider":"openai", "apiKey":"KEY_A", "capacity_group":"openai_A" },
"gpt-5.4": { "provider":"openai", "apiKey":"KEY_A", "capacity_group":"openai_A" }
```

### 4.4 `inspection_model_options`（巡检，新增可选 `defaultPool`）

巡检让用户选一个具体模型。新增**默认 pool 名**字段：配了 → 巡检走新路由（用户模型当主、pool 做
fallback，见 §9）；没配 → 走老链路。其余结构不变。

```jsonc
{ "default": ["gpt-5.5", "gpt-5.4"], "defaultPool": "pool-auto" }
```

### 4.5 `model_routing_params`（新，单 JSON，全可选，缺省用代码默认）

```jsonc
{
  "window_s": 600,             // 健康度/QPS 滚动窗口
  "bucket_s": 60,              // 分桶
  "min_samples": 20,           // 健康度最小样本（不足 → 视为健康）
  "unhealthy_threshold": 0.85, // 健康度硬门阈值
  "cooldown_s": 60,            // 429 冻结基准时长
  "cooldown_jitter_s": 30,     // 冻结 jitter 上界（实际 = cooldown_s + rand[0, jitter]）
  "max_fallback_hops": 3       // 单次调用最多尝试几个模型
}
```

---

## 5. 状态与数据（唯一权威定义）

整套机制持续落地的数据只有两处：**Redis 滚动桶**（给路由实时读）+ **InfluxDB 指标**（给历史观测）。
其余量（health / is_frozen / qps / limit）都是**在这两处之上现算**的派生值，不单独存储。

### 5.1 Redis 新增 key（2 类）

| Key | 类型 | 维度 | 存什么 | 写时机 | TTL |
|---|---|---|---|---|---|
| `atticus:mr:stat:{model}:{bucket}` | Hash | model × 时间桶 | 计数 `success` / `failure` / `reject` | 每次调用结束 `HINCRBY` 对应字段 | `window_s + 60` |
| `atticus:mr:freeze:{group}` | String | group | 仅存在性标记（值 `"1"`） | 命中 429 时 `SET ... EX` | `cooldown_s + rand(0, jitter)` |

- `bucket = floor(now_s / bucket_s)`；`stat` 按 (model, bucket) 拆分，避免 Cluster 写热点。
- 冻结**直接用 key TTL** 表达自动解冻：`is_frozen=EXISTS`、`剩余秒=TTL`。TTL 是服务端计时，
  天然跨 pod 免时钟漂移，**不需存到期秒、不需 Lua**。
- **没有 `cap`/`limit` 这类 key**——limit 不落地（见 §8）。

### 5.2 InfluxDB 指标（唯一持续落地的历史数据）

measurement `atticus_model_routing`，每次 **pool 路由**调用 emit 一条（never raise/block，参考 `agent_error.emit`）：

```
tags:   model, capacity_group, env, outcome(success|failure|reject)
fields: count=1, health(调用时该模型健康度), latency_ms
```

> 不再按 `source` 区分场景：health 是模型自身属性、与场景无关；按场景拆分 QPS/429 属于看板需求，本轮后置。非 pool（静态 `llm_fallback_chain`）调用不记账。

### 5.3 派生量（在 5.1/5.2 之上现算，无独立存储）

| 量 | 维度 | 算法 | 数据源 | 用途 |
|---|---|---|---|---|
| `health(model)` | model | `s,f`=窗口内 success/failure 求和（**不含 reject**）；`n=s+f`；`n<min_samples→1.0`；否则 `s/n`，`≥threshold` 即健康 | Redis stat | §6 选择硬门 |
| `is_frozen(group)` | group | `EXISTS freeze:{group}` | Redis freeze | §6 选择硬门 |
| `cooldown_remaining(group)` | group | `TTL freeze:{group}`（无 key→0） | Redis freeze | ops 展示 |
| `qps` 实时 | model & group | 窗口内 `(success+failure+reject)` 求和 / `window_s`（组=成员求和） | Redis stat | ops 快照 |
| `qps` 历史 | model & group | 指标 count 按时间聚合 | InfluxDB | 看板时序 |
| `limit`（上限估计） | model & group | 见 §8：无 429 峰值 QPS（下界）↔ 首个 429 的 QPS（上界） | InfluxDB | 看板/ops 解读 |

**三本账各司其职**：`success/failure`→健康度（质量）；`reject(429)`→冻结(§7)+QPS+上限估计；
三者都进指标。**reject 不拉低健康度**（429 是容量信号，不是质量信号）。

### 5.4 错误分类（决定记哪本账 + 是否 fallback）

| 错误 | 判定 | 记账 | 行为 |
|---|---|---|---|
| 429 / 限流 / 配额 | `_is_rate_limit_error()` | `reject` | 组冻结(§7) + fallback；**不进 health** |
| 5xx / 超时 / 连接 | 可重试（SDK 自身 `max_retries=3` 后仍失败） | `failure` | 拉低 health + fallback |
| 内容错误（截断/结构化解析失败） | 业务侧判定 | **本轮不记、不触发新 fallback** | 维持现状（后置接入） |
| 不可重试（鉴权/400/404 等） | 上面都不命中 | — | 直接抛，不记账、不 fallback |
| 成功 | — | `success` | 提升 health |

**fail-open**：Redis 不可用 → `health=1.0`、`is_frozen=False` → `pick` 退化为「纯按顺序选第一个」，
不阻塞主链路。

---

## 6. 选择算法 `pick`（select 与 fallback 合一）

唯一的扫描函数，正常选择和 fallback 都用它，差别只在 `tried` 集合。
关键：**冻结 与 不健康 性质不同，兜底行为也不同**——

```
def pick(ordered_candidates, tried: set) -> str | None:
    # 排除已试过的 + 冻结的（冻结 = 配额耗尽，再调必撞 429，绝不选）
    avail = [m for m in ordered_candidates
             if m not in tried and not is_frozen(group_of(m))]
    if not avail:
        return None                              # 全部已试/冻结 → 快速失败

    healthy = [m for m in avail if health(m) >= threshold]
    if healthy:
        return healthy[0]                        # 正常：按顺序取首个「健康」的

    # 都不健康但都没冻结：当前并未被限流，调用仍可能成功 → 不放弃，
    # best-effort 选健康度最高的试一发（同健康度按顺序靠前）
    return max(avail, key=health)
```

- **正常选择** = `pick(candidates, {})`；**fallback** = `pick(candidates, {已试过的})`。
  冻结者永不返回，所以不存在「先试已冻结主模型、撞了再换」的浪费。
- **冻结 vs 不健康（核心区别）**：
  - 全部**冻结/已试** → 再调必撞 429 = 纯浪费 → **快速失败**（`None`，写 `Error:`）。
  - 仅**健康度都不达标**（但没冻结）→ 模型当前没被限流、调用仍可能成功 →
    **不失败**，退而求其次选**健康度最高**的试，避免白白丢掉告警/巡检。
- 选择主键仍是**顺序**（健康者按位置序）；健康度只在「全不健康」的兜底里当排序键，不参与正常打分。

---

## 7. 冻结（429 → per-group + jitter）

- 触发：单次调用命中 429（复用 `_is_rate_limit_error()`）→ 冻结**整个 capacity_group**
  （含同组兄弟，因配额账号级共享）。
- 时长：`cooldown_s + rand(0, cooldown_jitter_s)`。**jitter 目的**：避免同时被限的多组/多 pod
  在同一秒整点恢复 → 一起重试 → 集体再撞 429（thundering herd）。
- 实现：`SET freeze:{group} 1 EX=cooldown_s+jitter`（见 §5.1）。冻结中再来 429 会重置 TTL（仍被限就该续冻）；
  因 `pick` 实时读冻结、不会主动选冻结组，正常不会无限续冻。
- fail-open：Redis 不可用 → 回退进程内 `_model_cooldown`（仅本 pod）。

---

## 8. 可观测：指标落地 vs `limit` 上限探测

把两件事分清楚，避免再含糊：

**(a) 持续落地的 = 指标（§5.2）**。每次调用一条点，是唯一进 InfluxDB 的历史数据。Redis 桶则是给
路由实时读的（health/freeze），两者用途不同。

**(b) `limit`（上限探测）= 读时派生的解读，不落地、不持续算、不进选择**：
- 没有任何代码持续维护一个 limit 值；它只在**看板查询**或 **ops 接口**被调用时，由 read service
  对指标时序**现算一次**：
  - 对某 model/group，取一段时间的 QPS 时序与 429 率时序；
  - **下界** = 期间「429 率≈0」时观测到的**峰值 QPS**（证明能稳定吃到的量）；
  - **上界** = 期间「首次出现 429」对应的 QPS（开始撞天花板的量）；
  - 这个 `[下界, 上界]` 区间 = 对该模型/组真实上限的估计。
- 它就是一张图 / 一次聚合查询的结果，刷新页面才重算。所以「上限」**不是数据，是观测口径**。

**看板（本轮后置）**（`model_routing_read_service.py`，复用 InfluxDB datasource，fail-safe 返回空）：
per-model & per-group 的 QPS 时序、429 率时序、health 时序，以及上述上限估计区间。
本轮**只 emit 指标、不出图**——数据先攒着，下轮做 read service + 前端。

**ops 调试接口（本轮做）** `GET /atticus/ops/model-routing`（`CurrentUser` 鉴权）：读 **Redis** 返回实时态——
各 model 的 health + 实时 QPS、各 group 的冻结剩余秒 + 实时 QPS。（上限估计依赖 InfluxDB read service，随看板一起后置。）

---

## 9. 执行层与场景接入

### 9.1 执行层 fallback（改 `infra/llm.py`，泛化现有）

**核心理念：主模型在最上层就定好（= `model_name`），pool 只是「主模型失败后的备选来源」。**
所以一路只透传 **pool 名字（字符串）**，到失败那一刻才解析、`pick` 一个重试——无需关心
`model_name` 在不在 pool 里。

- 现有 `_LazyFallbackChatModel`（sync/async × 三包装类）扩展为：
  - **primary 恒为 `model_name`**（已定）；async 调用先打 primary，失败(429/5xx/timeout)再找备选。
  - **起点跳过已限流的 primary**：若 primary 此刻已被冻结（pool 场景，`is_frozen(group_of(primary))`）/
    已 cooldown（静态场景），则**不白撞这一次 429**，直接进 fallback；冻结/cooldown 到期后**自动回归** primary。
    （呼应「主模型被冻结还总要先试一下」的痛点：解冻前不试，解冻即恢复优先。）
  - 备选来源：配了 `pool_name` → §6 `pick`（懒解析池名、跳过冻结/不健康、排除已试）；
    否则走静态 `llm_fallback_chain`。`fatal` 错误直接 raise。
- **全量记账**：凡是走到 `_LazyFallbackChatModel` 的 **async 调用都记账**（不再区分是否 pool）——
  `success`/`failure`→ health 计数；`429`→ reject 计数 + §7 组冻结（**不进 health**）；三者都 emit。
  理由：冻结是 **group 维度**的容量信号，同组一荣俱荣一损俱损，与「是不是路由场景、谁触发」无关。
- **sync 路径不记账**（record 是 async，`invoke` await 不了）：只走静态链、不解析 pool。影响很小（主路径都是 async）。
- 六处（sync/async × 三类）共用 helper：sync→`_run_fallback_sync`；async→`_arun_fallback`
  （下一候选由 `_next_fallback_label` 决定：pool→`pick`，否则静态序）。

### 9.2 告警接入（两个入口共用一个解析器）

判断「单模型 vs 池」的逻辑收敛到 service 层 `resolve_alert_model_and_pool(alert_type) → (model_name, pool_name)`：
- value=池名 → **入口处 `pick` 一次**选主 → 返回 `(picked, 池名)`；正常即一次 pick，主模型失败才再 `pick` 备选。
- value=模型名 → `(model, None)`（单模型 + `llm_fallback_chain`）。
- 未命中 → `(None, None)`（agent 默认）。
- 显式 `req.model` → 视为单模型，`pool_name=None`，不进解析器。

两个告警入口都只调这一个解析器,自身不含路由细节:
- `api/agent/run_routes.py::agent_run`（POST `/run`）
- `api/alert_analysis/routes.py::reanalyze`（重分析）
解析出的 `(model_name, pool_name)` 一路透传给 `_run_in_background` → `agent.run`。

### 9.3 巡检接入（`inspection_handler`）

与告警同构，差别是**无需 pick**（主模型就是用户选的）：
- `model_name` = 用户在界面选定的模型（**主模型**，尊重用户选择）。
- `pool_name` = `get_inspection_default_pool()`（配了 `defaultPool` 才有；**仅作失败后的备选来源**，主模型不在池内也无所谓）。
- 未配 `defaultPool` / 未选模型 → `pool_name=None`，老链路（`model_name` + `llm_fallback_chain` 或 agent 默认）。
- 执行/记账/指标与告警共用同一套 primary+pool_name 路由，不构造组合候选列表。

---

## 10. 降级与回滚

- Redis 不可用：health=1、冻结回退进程内 → `pick` 退化为「纯按顺序选第一个」。
- 未命中池 / `value` 非池名 / 巡检未配 pool：维持现状（单模型 + `llm_fallback_chain`）。
- 回滚：告警把 `value` 改回模型名、巡检删掉 `defaultPool`，即恢复旧行为；指标/看板独立，删除不影响主链路。

---

## 11. 文件改动

| 文件 | 改动 |
|---|---|
| `infra/model_router.py`(新) | 场景无关 `pick`、归组、Redis stat/freeze 读写、health/qps 派生、snapshot |
| `infra/llm.py` | primary=`model_name`；备选来源 pool(`pick`)/静态链；冻结升级 per-group；全量记账（async）；`_arun_fallback`/`_next_fallback_label` |
| `infra/metrics/model_routing.py`(新) | `atticus_model_routing` emit（全量调用，无 source tag） |
| `infra/metrics/base.py` | 注册 `MEASUREMENT_MODEL_ROUTING` |
| `api/agent/run_routes.py` | 告警入口：池名→入口 `pick` 选主→`model_name` + 透传 `pool_name` |
| `services/inspection_model_options.py` | `defaultPool` 解析（`get_inspection_default_pool`） |
| `api/ops/model_routing_routes.py`(新) | ops 调试接口（本轮） |
| `config_definitions.py` | `llm_model_pools` / `model_routing_params` schema；`inspection_model_options.defaultPool` |
| `services/model_routing_read_service.py`(新) | 看板聚合 + 上限估计（读时派生）**——本轮后置** |
| `frontend/` | 看板 **——本轮后置** |

---

## 12. 关键决策

| # | 主题 | 决策 |
|---|---|---|
| 1 | 选择 | 有序池，首个「未冻结 且 健康」即选；无打分/无随机 |
| 2 | 冻结存储 | Redis 标记 key + TTL（免时钟漂移、无 Lua），fail-open 回退进程内 |
| 3 | 429 vs 健康度 | 双轴分离：**429 不计入健康度**（429→冻结+上限观测；真失败→健康度） |
| 4 | 全员被过滤 | 区分：全**冻结/已试** → 快速失败（必撞 429）；仅全**不健康**（未冻结）→ 选健康度最高的 best-effort 试一发 |
| 5 | limit | **不落地、不持续计算、不参与选择**；仅看板/ops **读时从指标派生**的上限估计；group + model 双维度 |
| 6 | 健康度范围 | 本轮覆盖 coordinator 主模型 **全量**（pool + 非 pool 都记账/emit）；subagent/fast/chat 后置 |
| 7 | 场景 | 核心 `pick` 场景无关；本轮接告警(pool) + 巡检([用户模型]+defaultPool，用户模型当主) |
| 8 | 失败口径 | 本轮只认传输层失败(5xx/超时/连接)入 health+fallback；**内容错误后置**；不可重试直接抛(§5.4) |
| 9 | 交付范围 | 本轮：核心 + 冻结 + 健康度 + 指标 emit + ops 接口；**看板/上限估计可视化后置** |
| 10 | 选择粒度 | 每次调用重新 `pick`（按序确定性 → 常态稳定，仅首选降级时才换）；参数用 §4.5 默认 |

---

## 13. 待确认

全部已确认，本轮范围已收敛（见 §2 / §12）。下一步：把本 sketch 拆成 tasks 开工。
