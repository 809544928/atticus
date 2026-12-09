---
type: tech-doc
summary: agent_config 装配成 deepagents subagent 的链路：prompt JSON 解析、domain knowledge 解析注入、MCP 去重门控对 prompt 提示的影响、external_skills 仅存引用、config_hash 口径
sources:
- src/atticus/business/config.py#BusinessConfig
- src/atticus/business/config.py#get_business_config()
- src/atticus/business/custom_agent.py#build_custom_analysis_subagents()
- src/atticus/infra/agent_config_store.py#AgentConfigStore
links:
- infra/mcp-verification-state.md
- services/external-skill/lifecycle.md
hash: 138a1f0a1e73f8a757000ab2d54ecac846c3beb36dba04cadfb8febbb2fc4017
---
业务侧把一条 `agent_config` 文档装配成可运行 deepagents subagent 的链路。理解这条链路是改动自定义 Agent 行为（数据源、MCP、domain knowledge 注入）时的前提。

## 装配链路

```
agent_config (Mongo)
  → get_business_config()        # 读 + 解析 prompt JSON
  → BusinessConfig
  → get_deepagent_subagents()    # 解析 domain knowledge + 合并 prompt
  → build_custom_analysis_subagents()  # 装工具 + 建 subagent def
  → deepagents subagent dict
```

`get_business_config(agent_name)` 直查 `agent_config` 集合**无缓存**，`agent_name` 为 `None` 时回落到 `"default"`。

## prompt 是 JSON，不是裸文本

`agent_config.prompt` 存的是 JSON 字符串：`{"analysis_guidelines": "...", "domain_knowledge": "..."}`。`_parse_prompt_json` 解析失败或非 dict 时静默返回 `(None, None)`，不会抛错。`domain_knowledge` 若是飞书 wiki 地址，`get_deepagent_subagents` 会先用 `resolve_domain_knowledge_content` 拉正文，再和 `analysis_guidelines` 拼成最终注入 prompt。

## MCP 去重门控影响 prompt 提示

`build_custom_analysis_subagents` 装工具时有一个易踩的不变量：subagent def 的 `has_mcp_servers` 判定必须基于**实际加载到的 `mcp_tools`**，而不是配置里的 `mcp_configs`。原因是 `load_tools_from_mcp_servers` 会跳过被去重标记为 `disabled_by_dedup` 的 MCP（见 [[infra/mcp-verification-state.md]]）。若用 config 数量判定，subagent 的 system prompt 会告诉 LLM "你有 MCP 工具"，但工具列表里其实没有，诱发 LLM 幻觉调用不存在的工具。

时间工具（`get_time_tools`）始终注入，确保 Agent 不会自己猜 "now" 或时间范围。

## external_skills 只存引用

`BusinessConfig.external_skills` / `AgentConfigModel.external_skills` 只存 ref（`item_id` + `commit_sha` + 名称/描述快照），运行期按 `(item_id, commit_sha)` 反查 `external_skill_versions` 拿元数据和 OSS 内容。不要假设 config 里有完整 skill 内容。

## config_hash 的口径

`BusinessConfig.config_hash()` 对 agent_name / description / feishu_root_node / metrics_sources / mcp_servers / external_skills / analysis_guidelines / domain_knowledge 做 sorted-key JSON 的 md5。它**不包含**运行时校验字段，因此 MCP/skill 的校验状态变化不会改变 config_hash——用它判断"用户是否改了配置"是安全的。
