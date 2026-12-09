---
name: change-correlation
description: >
  分析时间窗口内的所有变更事件，与性能异常做时间关联，
  判断哪些变更可能是问题的触发因素。
---

# 变更关联分析

查询并分析时间窗口内的所有变更事件，判断变更与服务异常之间的因果关系。

## 何时使用

- APM 指标出现异常，怀疑与**近期变更**有关；
- 需要回答"最近有谁动过什么"这类问题；
- `apm_overview` 返回了变更相关的 anomaly，需要深入分析；
- 需要排查任何类型的变更（代码部署、配置变更、手动操作等）是否导致了问题。

> 如果已经确认问题与变更无关（如流量突增、外部依赖故障），可跳过本 skill。

---

## 核心规则（必须遵守）

1. **时间窗口要覆盖异常前的合理范围**
   变更事件的查询起始时间应早于异常起始时间至少 30 分钟，因为变更可能是逐步生效的。

2. **关注所有变更类型，不要预设过滤**
   变更事件的类型由返回数据中的 `type` 字段决定，不要预设只有某几种类型。任何类型的变更都可能导致问题——代码部署、配置变更、手动操作、扩缩容等都要纳入分析范围。先从 `summary.triggers_by_type` 看实际存在哪些类型，再逐一分析。

3. **关联需要证据，不能仅靠时间巧合**
   "变更后 10 分钟出现异常"是线索而非结论。需要交叉验证：受影响的 Pod 是否与变更范围一致？变更内容是否与异常类型相关？

---

## 步骤 1：查询变更事件

```text
apm_query_change_events(
    start_time_ms=异常起始时间 - 30min,
    end_time_ms=异常结束时间或当前时间,
    app_name=...,
    page_size=50
)
```

如果关注的不止一个服务（如上下游），可通过 `app_list` 参数同时查询多个服务：
```text
apm_query_change_events(
    app_name="主服务",
    app_list=["依赖服务A", "依赖服务B"],
    ...
)
```

如果已经明确只关心某类平台的变更，可通过 `trigger_platforms` 缩小范围：
```text
apm_query_change_events(
    app_name=...,
    trigger_platforms=["CICD"],          # 只看代码发布
    ...
)
```

> **注意**：排查阶段建议不传 `trigger_platforms`，保持最大可见范围。仅在需要聚焦时使用。

---

## 步骤 2：分类与排序

对返回的变更事件按以下维度整理：

1. **先看全貌**：从 `summary.triggers_by_type` 获取所有实际出现的变更类型及其分布，不要遗漏任何类型。

2. **按时间排序**：将变更事件按 `begin_time` 倒序排列，优先关注最近的变更。

3. **标记可疑变更**：满足以下任一条件的变更标记为"可疑"（不限变更类型）：
   - 变更时间在异常起始时间之前 0-30 分钟内
   - 变更涉及的 `apps` 与异常服务一致
   - 变更有 `error_messages`（说明变更本身出了问题）
   - 代码发布事件的 `deploy_result` 为 "FAILURE"（发布失败）或 `isRollback` 为 true（触发了回滚）
   - 变更 `status` 为 "doing"（变更进行中就出现异常，关联性更强）

---

## 步骤 3：交叉验证

对标记为可疑的变更做进一步验证：

- **Pod 维度**：变更中的 `affected_pods` 是否与 APM 异常的 Pod 重合？
- **集群维度**：变更中的 `clusters` 是否与异常集群一致？
- **时间维度**：变更完成时间（`end_time`）是否早于异常出现时间？如果变更还在进行中就出现异常，关联性更强。
- **内容维度**：利用 `change_detail` 判断变更内容是否与异常类型相关：
  - **CICD 代码发布**：`change_detail.deployType`（部署策略：rolling_update/blue_green）、`change_detail.isRollback`（是否回滚）、`change_detail.releaseOrders`（上线单详情数组）。事件级的 `deploy_result`（SUCCESS/FAILURE/IN_PROGRESS）和 `failed_stages`（失败的 pipeline 阶段列表）反映整体发布状态
  - **CICD 蓝绿切流**：`change_detail.after` 中的 `blue_version`/`green_version`（新旧版本号）、`blue_value`/`green_value`（切流后的流量比例）。切流前比例在 `desc` 文本中。`change_detail.releaseOrders` 同样包含上线单详情
  - **releaseOrders 字段说明**（代码发布和蓝绿切流事件均有）：每个上线单对象包含以下字段：
    - `id` — 上线单 ID
    - `project` — 项目名
    - `module` — 模块/服务名
    - `env` — 环境（如 prod）
    - `repo` — Git 仓库地址（可能是 SSH 格式如 `git@gitlab.xxx.com:group/repo.git`，需转换为 HTTPS 格式 `https://gitlab.xxx.com/group/repo` 后才能作为 `project_url` 使用）
    - `branch` — 本次发布分支
    - `branch_last` — 上次发布分支（对比这两个分支可确定本次发布的代码范围）
    - `image` — 发布镜像（格式含 commit hash，如 `release-20260320-1-80bfae25-20260320111413` 中 `80bfae25` 为 commit 短 hash）
    - 当 `repo`、`branch`、`branch_last` 同时存在时，可调用 `gitlab_compare(project_url=repo, from_ref=branch_last, to_ref=branch)` 查看本次发布涉及的 commit 列表和变更文件清单
  - **数据库工单**：`change_detail.after.targetDatabase`（受影响数据库）、`change_detail.after.sql`（执行的 SQL，如 DDL 可能锁表）、`change_detail.after.workorderTaskStatus`（执行结果，success/running/failed）。工单类型可从 `change_detail.after.workorderNumber` 前缀判断（DML/DDL）
  - **应用中心**：`change_detail.before/after` 中的 Pod 信息（podName、cluster、deployment）和扩缩容配置变化（如 minReplicas 变更）
  - **其他平台**：`change_detail` 同样包含变更前后的数据对比，按需分析

如果需要 APM 指标辅助验证，可调用：
```text
apm_query_golden_metrics(
    series=["latency_p99_ms", "upstream_error_qps"],
    start_time_ms=变更开始前10分钟,
    end_time_ms=变更结束后30分钟,
    ...
)
```
在时序图中观察指标是否在变更时间点出现拐点。

---

## 步骤 4：输出结论

对每个可疑变更，输出：
- 变更类型、时间、操作人、平台、描述
- 变更内容摘要（来自 `change_detail`，如部署策略、发布分支、镜像、数据库名、SQL 摘要、Pod 变化等）
- 如果是代码发布：`deploy_result`（发布结果）、`deployType`（部署策略）、`isRollback`（是否回滚）、上线单中的 branch 和 image
- 与异常的时间差（变更发生在异常前 X 分钟）
- 关联证据（Pod 重合、指标拐点、变更内容与异常类型的关联等）
- 关联置信度：高（强时间+维度关联）/ 中（仅时间关联）/ 低（时间窗口内但无直接证据）
- `link`（平台链接，供用户跳转查看详情）

如果没有找到可疑变更，明确说明：
- 查询了哪个时间范围和服务范围
- 共发现 N 个变更事件，但均与异常无明显关联
- 建议排查其他方向（流量突增、依赖故障等）

---

## 变更平台参考

变更事件的 `platform` 字段标识了事件来源。以下是按功能分类的平台列表，也是 `trigger_platforms` 参数可用的值：

**代码发布**
- `CICD` — CI/CD 流水线触发的代码部署、发版上线

**配置管理**
- `配置中心` — 配置中心的配置项修改
- `应用中心` — 应用中心的配置/重启操作
- `Rhino-动态组件` — Rhino 动态组件配置
- `Guard Mayuri配置` — Guard Mayuri 配置变更
- `easycash-admin` / `esp-admin` / `eu-admin` / `loan-admin` / `mex-admin` / `phi-admin` / `sea-admin` / `洋钱罐借款admin` — 各业务管理后台的配置或数据修改
- `资金管理系统` — 资金系统配置变更

**流控/熔断**
- `Rhino/Kiana` — Rhino 或 Kiana 的流控、熔断规则调整及诊断剖析

**任务调度**
- `Job中心` — 定时任务/Job 的配置和调度变更

**策略/风控**
- `风控决策引擎` / `风控管理平台` — 风控规则和策略变更
- `业务决策中台` — 业务决策规则变更
- `ocs` — OCS 策略变更
- `三方数据平台` — 三方数据源策略变更

**业务系统**
- `SmartAP` — SmartAP 业务变更
- `呼叫中心` / `在线客服` — 客服系统业务或策略变更
- `天网系统` — 天网系统业务变更

**数据变更**
- `数据库工单` — 通过工单系统执行的 SQL（DDL/DML）

**通用**
- `手动变更` — 人工登记的变更事件，覆盖所有变更类型（代码发布、配置、数据、策略、网络、集群等）

> `kubernetes` 平台的事件（Pod Unhealthy 等状态事件）已被工具自动过滤，不会出现在返回结果中。

---

## 注意事项

- `apm_query_change_events` 的 region 是自动解析的，无需手动指定。
- 噪音平台（如 kubernetes）的事件已被工具自动过滤，无需手动排除。
- 返回结果中的 `summary` 字段提供了按类型和平台的统计信息，先看 summary 再看详情。
- 每次请求最多返回 50 个事件组。如果变更很频繁，缩小时间窗口或分页查询。
- 变更事件中的 `trigger_count` 表示该事件组内的子触发次数，次数多说明是批量操作（如滚动部署）。
- `change_detail` 提供变更前后的数据对比（`before`/`after`），内容因平台而异。长字段（如 SQL）会被自动截断。CICD 代码发布事件的 `change_detail` 还包含 `deployType`（部署策略）、`isRollback`（是否回滚）和 `releaseOrders`（上线单详情，含 branch、image、repo 等关键信息）。
- `link` 提供事件来源平台的链接（如 iris 工单页、应用中心页），可在结论中附上供用户直接跳转。
- `status` 标识变更的执行状态（"doing"=进行中、"done"/"已结束"=已完成）。对于代码发布事件，还有 `deploy_result`（SUCCESS/FAILURE/IN_PROGRESS）反映整体发布结果，以及 `failed_stages`（失败的 pipeline 阶段列表，仅发布失败时存在）。
