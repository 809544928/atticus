---
name: code-investigation
description: >
  在 GitLab 仓库中追踪与问题相关的代码变更。查 MR、查提交、搜代码，
  定位近期哪些代码改动可能引发了生产问题。
---

# 代码追踪

利用 GitLab 工具链在仓库中追踪代码变更，定位与生产问题相关的代码改动。

## 何时使用

- 变更关联分析发现了近期部署，需要查看**具体改了什么代码**；
- 错误日志中出现了特定的**类名、方法名**，需要找到对应的源码位置；
- 需要了解某个服务**近期的 MR / 提交历史**，判断是否有可疑变更；
- 需要在代码中搜索特定的**配置项、常量、API 路径**等。

> 如果没有明确的代码仓库信息（project_url），本 skill 无法执行。
> 需要先从上下文中确认服务对应的 GitLab 仓库地址。

---

## 核心规则（必须遵守）

1. **先查 MR 再看提交**
   MR 包含完整的变更上下文（标题、描述、审核人）；提交粒度太细，直接看提交容易迷失方向。

2. **查已合并的 MR**
   排查生产问题时，只有 `state="merged"` 的 MR 才可能影响线上。`opened` 状态的 MR 尚未上线。

3. **搜索关键词来自日志/错误**
   不要凭想象搜索；用错误日志中出现的实际类名、方法名、异常名作为搜索关键词。

4. **`gitlab_clone_and_grep` 是兜底手段**
   优先使用 `gitlab_search_code`；仅在需要正则匹配或 search API 不可用时才用 clone_and_grep（对大仓库较慢）。

---

## 步骤 1：确定目标仓库

从上下文中获取 `project_url`（GitLab 项目的完整 URL）。来源可能是：
- Investigation context 中的服务信息
- 变更事件中的描述信息
- 用户明确提供的仓库地址

如果不确定仓库地址，可以用服务名向用户确认，不要猜测。

---

## 步骤 2：查看近期合并的 MR

```text
gitlab_list_merge_requests(
    project_url="https://gitlab.xxx.com/group/repo",
    state="merged",
    per_page=20
)
```

从 MR 列表中筛选可疑的 MR：
- 合并时间在问题发生之前的合理窗口内（通常 24-48h）
- MR 标题涉及可疑的功能模块或组件
- MR 作者与变更事件中的 `operator` 一致

---

## 步骤 3：深入可疑 MR

对筛选出的可疑 MR，获取详细信息：

```text
gitlab_get_merge_request(project_url=..., mr_iid=MR编号)
```

查看 MR 的描述、变更文件列表、审核状态。

进一步查看该 MR 的提交：
```text
gitlab_list_mr_commits(project_url=..., mr_iid=MR编号)
```

对关键提交查看具体 diff：
```text
gitlab_get_commit(project_url=..., sha="提交SHA")
```

---

## 步骤 4：对比两个分支/版本

当已知两个版本分支时（如从变更事件的 `releaseOrders` 中获取 `branch` 和 `branch_last`），可直接对比两个版本间的全部变更。

> 注意：`releaseOrders` 中的 `repo` 可能是 SSH 格式（如 `git@gitlab.xxx.com:group/repo.git`），需先转换为 HTTPS 格式（`https://gitlab.xxx.com/group/repo`）再作为 `project_url` 传入。

```text
gitlab_compare(
    project_url="https://gitlab.xxx.com/group/repo",
    from_ref="release/20260319-4",
    to_ref="release/20260320-1"
)
```

返回内容：
- `commit_count` / `commits`：两个版本间的 commit 数量和列表（默认最多 50 条，可通过 `max_commits` 调整）
- `changed_files_count` / `changed_files`：变更文件数量和路径列表
- `web_url`：GitLab 上的完整对比页面链接

与查 MR 的区别：`gitlab_compare` 看的是两个版本间的**全部变更**（可能包含多个 MR），而 MR 是单个合并请求的变更。当需要了解一次发布的整体变更范围时，优先用 compare。

---

## 步骤 5：代码搜索

当需要定位特定代码位置时：

**关键词搜索**：
```text
gitlab_search_code(
    project_url=...,
    query="NullPointerException"
)
```

适合搜索：异常类名、错误消息中的关键字段、配置键名、API 路径等。

**正则搜索（兜底）**：
```text
gitlab_clone_and_grep(
    project_url=...,
    pattern="timeout.*connection",
    path_prefix="src/main",
    max_results=50
)
```

适合搜索：需要正则匹配的复杂模式、需要限定目录范围的搜索。

---

## 步骤 6：查看特定文件

如果已经定位到具体文件路径，直接读取文件内容：

```text
gitlab_get_file(
    project_url=...,
    path="src/main/java/com/example/Service.java",
    ref="main"
)
```

也可以先用 `gitlab_list_dir` 浏览目录结构，确认文件位置：
```text
gitlab_list_dir(project_url=..., path="src/main/java/com/example")
```

---

## 步骤 7：形成发现

输出代码追踪的结论：
- 可疑 MR：编号、标题、作者、合并时间
- 关键变更：修改了哪些文件、改动的核心内容
- 与问题的关联：变更内容如何可能导致观察到的异常
- 建议：是否需要回滚、修复补丁或进一步审查

---

## 注意事项

- `project_url` 必须是完整的 GitLab 项目 URL（如 `https://gitlab.xxx.com/group/repo`），不能只传项目名。
- `gitlab_search_code` 是关键词搜索，不支持正则。需要正则时用 `gitlab_clone_and_grep`。
- `gitlab_list_commits` 支持 `path` 参数做路径过滤，可以只查某个目录下的提交历史。
- `ref` 参数默认是 `main` 分支；如果生产用的是其他分支（如 `master`、`release`），需要修改。
- 对于大型 monorepo，搜索范围可能很广；尽量通过 `path_prefix` 缩小搜索范围。
- `gitlab_compare` 不返回完整的 diff 内容（太大），只返回变更文件路径。如果需要看某个文件的具体改动，用 `gitlab_get_commit` 或 `gitlab_get_file` 进一步查看。
