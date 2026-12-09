---
type: tech-doc
summary: 外部 skill 从 ai-hub 添加/刷新、异步 LLM verify 到 ref_count/OSS 回收的跨服务生命周期与幂等约束
sources:
- src/atticus/services/external_skill_service.py
- src/atticus/services/external_skill_service.py#add_or_refresh_skill()
- src/atticus/services/external_skill_service.py#_ensure_single_file_dir()
- src/atticus/services/external_skill_verify_service.py
- src/atticus/services/external_skill_verify_service.py#schedule_skill_verify()
- src/atticus/services/external_skill_diff.py
- src/atticus/services/external_skill_diff.py#sync_external_skills_diff()
links:
- infra/mcp-verification-state.md
- services/external-skill/validation-rules.md
hash: a9fdcd3f63da341f5633ed85f6921f75944e92bc9c25608d8e539351b4c9d8f9
---
# External Skill 生命周期

## Scope

外部 skill（来自 ai-hub plaza、以单文件 `SKILL.md` 形态接入某个 agent_config）从添加、内容审计到引用计数回收的完整跨服务链路。覆盖同步 add/refresh、异步 LLM verify、ref_count 与 OSS 垃圾回收三段。不覆盖运行时把 skill 注入 agent prompt 的部分。

## Invariants / Do-not-break

- **单文件约束**：skill 目录在指定 commit 上只能含 `SKILL.md`。任何 sibling 文件或子目录都会让 add/refresh 硬拒（错误码 `external_skill_has_sibling_files`）。原因是 atticus 不会拉附属文件，运行时 LLM 视野会缺失 references/scripts/templates。作者须把附属内容内联进 `SKILL.md`。
- **commit_sha 是版本主键**：OSS 路径与 `external_skill_versions` 行都按 `(item_id, commit_sha)` 寻址。refresh 命中同 sha 时 OSS 写入与 upsert 均幂等。
- **add 与 verify 的状态边界**：同步 add/refresh 只做硬校验（见 [[services/external-skill/validation-rules.md]]）并落 draft 版本，`verification_status` 留在 `verifying`。内容安全审计与 MCP 依赖匹配下沉到 save 后的异步流程，不阻塞 add 返回。

## Add / Refresh 同步链路

`add_or_refresh_skill` 是统一入口（add 与 refresh 不分叉），顺序固定：

1. `fetch_ai_hub_skill_detail(item_id)` 拉 plaza 详情；`permissionStatus != AVAILABLE` 即拒（作者下架或 token 失效）。
2. `parse_repository_url` 把 `repositoryUrl` 解析成 `(base_url, project_path, branch, skill_dir)`；URL 必须形如 `https://<host>/<group>/<repo>/-/tree/<branch>/<skill_dir>`，指向 `SKILL.md` 时剥离文件名，仅指向 repo 根（无目录段）时拒。
3. 按 origin 从 `dynamic_settings.gitlab_instances` 匹配 GitLab 实例构造 client；未配置实例或缺 `private_token` 时拒。
4. `_resolve_head_sha`：查 `skill_dir` 在分支上的 HEAD commit；目录无 commit 视为被删/改名。
5. `_ensure_single_file_dir`：强制单文件约束（即便 sha 已入库也每次跑，开销小）。
6. `_fetch_skill_md` 拉该 sha 上的 `SKILL.md` 原文。
7. `validate_skill_content` 同步硬校验。
8. `write_external_skill` 写 OSS，`upsert_draft_version` 落版本表（draft），返回 `AddSkillResult`。

GitLab 访问统一经 `_parse_gitlab_json`，非法 JSON 或带 `error` 字段都转成 `SkillAddRefreshError`（带业务错误码），router 再转 HTTP body。

## 异步 LLM Verify 链路

`schedule_skill_verify(agent_config_id, item_id, commit_sha)` 与 mcp_verify_service 同构：

- Redis 抢锁（key 含三元组）→ 成功才投递 `LLMTaskPool`（`PRIORITY_BACKGROUND_CHECK`）；其他 Pod 持锁返回 False。投递失败释放锁。
- `_run_verify` 加载 OSS 上的 `SKILL.md` 与该 agent_config 的 `mcp_servers`，调 `validate_skill_for_agent` 做单轮 LLM 审计（内容安全 + MCP 依赖匹配，见 [[services/external-skill/validation-rules.md]]），按结果写回 `verified` / `rejected`。
- OSS 中找不到该版本 → 直接写 `rejected`（提示用户刷新）。
- 调度返回前用户已移除该 skill 或 config 不存在 → 跳过。

**verifying 不收敛保护**：LLM 调用抛未预期异常时不立即终态，而是累加 `verify_attempts` 并保留 `verifying` 等 Pod 启动扫描重投；连续达到 `_MAX_INTERNAL_ERROR_ATTEMPTS`（3）次后写 `rejected`，避免 LLM 持续畸形输出导致死循环。verified/rejected 写回都把 `verify_attempts` 清 0。

**Pod 启动扫描**：`scan_pending_and_reschedule` 遍历所有活跃 agent_config，把仍处 `verifying` 的 skill 经 `schedule_skill_verify` 重投，Redis 锁保证多 Pod 幂等。

## Ref-count 与 OSS 回收

`sync_external_skills_diff(new, existing)` 在 agent_config 保存时按 `(item_id, commit_sha)` 集合做 diff，调整版本表 `ref_count`。该函数永不抛异常（GC 失败只 log）：

- 新增项 `incr_ref_count`；incr miss 仅告警（条目未先经 add 流程）。
- 删除项 `decr_ref_count`，归 0 时按 **OSS 删除先行、成功后再删版本行** 的顺序回收。OSS 删失败则保留 Mongo 行待重试——否则版本行先消失而其它 agent 仍持同 sha 时元数据查不到。原子 `$inc` 无锁，允许「刚 GC 又被加回来」的竞态。

`gc_orphan_drafts(older_than_hours=24)` 单独回收 `draft=true && ref_count==0 && 超时` 的孤儿草稿——典型场景是用户打开 add 窗口选了 skill（已写 OSS + 版本表）但关页未 save。同样 OSS 删失败保留版本行下轮再试。
