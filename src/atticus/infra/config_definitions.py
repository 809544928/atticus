from typing import Optional


class ConfigDefinition:
    """Definition of a configuration item."""

    def __init__(
        self,
        key: str,
        description: str,
        config_type: type,
        default_value: any = None,
        required: bool = False,
    ):
        self.key = key
        self.description = description
        self.config_type = config_type
        self.default_value = default_value
        self.required = required


# =========================================================================
# Application Configuration
# =========================================================================

APP_CONFIGS = {
    "app_name": ConfigDefinition(
        key="app_name",
        description="Application name",
        config_type=str,
        default_value="Atticus",
        required=False,
    ),
    "debug": ConfigDefinition(
        key="debug",
        description="Enable debug mode (enables hot reload, verbose logging)",
        config_type=bool,
        default_value=False,
        required=False,
    ),
    "host": ConfigDefinition(
        key="host",
        description="API server host address",
        config_type=str,
        default_value="0.0.0.0",
        required=False,
    ),
    "port": ConfigDefinition(
        key="port",
        description="API server port number",
        config_type=int,
        default_value=8000,
        required=False,
    ),
    "atticus_admin_url": ConfigDefinition(
        key="atticus_admin_url",
        description="Atticus 前端可访问的根 URL，用于企微/邮件等通知中的跳转链接（如 https://atticus.example.com），不配置则通知中不展示链接",
        config_type=str,
        default_value="https://test-atticus-admin.yangqianguan.com",
        required=False,
    ),
}

# =========================================================================
# Logging Configuration
# =========================================================================

LOGGING_CONFIGS = {
    "log_dir": ConfigDefinition(
        key="log_dir",
        description="Log directory path (absolute path for production, e.g., /service/app/logs)",
        config_type=str,
        default_value="",
        required=False,
    ),
    "log_level": ConfigDefinition(
        key="log_level",
        description="Log level: DEBUG, INFO, WARN, ERROR (auto-set based on debug flag if not specified)",
        config_type=str,
        default_value=None,
        required=False,
    ),
}

# =========================================================================
# LLM Provider Configuration
# =========================================================================

LLM_CONFIGS = {
    # Primary LLM configuration (JSON). Legacy fallback; prefer
    # llm_model_config + agent_model_routing.
    # provider: "azure" | "anthropic" | "openai", 未写则默认 azure
    "llm_config": ConfigDefinition(
        key="llm_config",
        description=(
            'Legacy primary LLM fallback (JSON). Azure: {"provider":"azure",'
            '"apiUrl":"...","apiKey":"...","model":"gpt-4o","version":"..."}. '
            'OpenAI-compatible: {"provider":"openai","apiUrl":"https://.../v1",'
            '"apiKey":"...","model":"deepseek-v4-pro"}. '
            'Anthropic: {"provider":"anthropic","model":"claude-3-5-sonnet-20241022",'
            '"apiKey":"..."}；'
            "apiUrl 可省略（用环境变量 ANTHROPIC_BASE_URL）；apiKey 也可用 ANTHROPIC_API_KEY"
        ),
        config_type=str,
        default_value=None,
        required=False,
    ),
    # Fast LLM for subagents (model key from llm_model_config).
    "llm_fast_model": ConfigDefinition(
        key="llm_fast_model",
        description=(
            "Fast/cheap LLM model for subagents. Value is a model key from llm_model_config. "
            'Example: "haiku-fast"'
        ),
        config_type=str,
        default_value="deepseek-v4-flash",
        required=False,
    ),
    # 巡检通知摘要专用模型，与 llm_fast_model 解耦（告警 auto_fill / MCP 判定不受影响）。
    "inspection_summary_model": ConfigDefinition(
        key="inspection_summary_model",
        description=(
            "巡检通知摘要专用 LLM 模型（llm_model_config 的 key）。"
            "未配置或找不到时回退到 llm_fast_model。"
            'Example: "deepseek-v4-pro"'
        ),
        config_type=str,
        default_value=None,
        required=False,
    ),
    # 巡检任务 LLM 并发上限（per Pod），超出的 YJob 线程会阻塞等待
    "inspection_max_concurrent": ConfigDefinition(
        key="inspection_max_concurrent",
        description="每个 Pod 巡检任务的最大 LLM 并发数，超出的任务排队等待。默认 10。",
        config_type=int,
        default_value=10,
        required=False,
    ),
    # 每个 Pod 的 LLM 最大并发数（超出排队），可动态调整
    "llm_max_concurrent_per_pod": ConfigDefinition(
        key="llm_max_concurrent_per_pod",
        description="每个 Pod 允许的 LLM 最大并发任务数，超出的请求按优先级排队。默认 20。",
        config_type=int,
        default_value=20,
        required=False,
    ),
    # LLM fallback chain：限流/配额超限时自动切换模型（JSON）。
    "llm_fallback_chain": ConfigDefinition(
        key="llm_fallback_chain",
        description=(
            "LLM 限流自动降级链（JSON）。models 为按优先级排序的模型名列表（对应 llm_model_config 的 key）。"
            "当 LLM 调用遇到限流（429）或配额超限时，自动尝试下一个模型。"
            '例: {"enabled": true, "models": ["opus-4.6", "gpt-5.4", "sonnet-4.6", "opus-4.5"]}'
        ),
        config_type=str,
        default_value=None,
        required=False,
    ),
    # Fast LLM 专用 fallback chain：与通用 llm_fallback_chain 独立。
    "llm_fast_fallback_chain": ConfigDefinition(
        key="llm_fast_fallback_chain",
        description=(
            "Fast LLM 专用限流降级链（JSON），格式同 llm_fallback_chain。"
            "仅对 create_subagent_llm(fast=True) 创建的模型生效。"
            "未配置时回退到通用 llm_fallback_chain。"
            '例: {"enabled": true, "models": ["haiku-fast", "gpt-4o-mini", "deepseek-v4-flash"]}'
        ),
        config_type=str,
        default_value=None,
        required=False,
    ),
    # 按模型名指定 LLM 配置（JSON：模型名 -> llm 配置）。供请求入口按名称选择模型。
    "llm_model_config": ConfigDefinition(
        key="llm_model_config",
        description=(
            '按模型名称映射 LLM 配置（JSON）。key 为自定义模型名（如 "gpt-4o"、"claude-sonnet"），'
            "value 为完整 llm 配置（可含 provider: azure|anthropic|openai）。"
            "用于 API 请求中通过 model 参数指定使用哪个模型。"
            '例: {"gpt-4o": {"provider":"azure","apiUrl":"...","apiKey":"...","model":"gpt-4o"}, '
            '"deepseek-v4-pro": {"provider":"openai","apiUrl":"https://.../v1","apiKey":"...","model":"deepseek-v4-pro"}}'
        ),
        config_type=str,
        default_value=None,
        required=False,
    ),
    # Chat 对话入口按 source 指定模型名（JSON：source -> llm_model_config key）。
    "chat_model_routing": ConfigDefinition(
        key="chat_model_routing",
        description=(
            "Chat 对话入口按 source 路由 LLM 模型（JSON）。"
            "key 为 source（chat_send / alert_discuss / inspection_discuss / "
            "quality_risk_discuss / sop_harness / inspection_harness / agent_harness），"
            "value 为 llm_model_config 的模型 key；可选 default 兜底。"
            "仅在请求未显式指定 model 时生效。"
            '例: {"chat_send":"deepseek-v4-pro","alert_discuss":"gpt-5.4","default":"deepseek-v4-pro"}'
        ),
        config_type=str,
        default_value=None,
        required=False,
    ),
    # 按 agent 指定默认模型名（JSON：agent 名 -> llm_model_config key）。
    "agent_model_routing": ConfigDefinition(
        key="agent_model_routing",
        description=(
            "按 Agent 名称指定默认 LLM 模型名（JSON）。key 为 agent 名，"
            "value 为 llm_model_config 的模型 key；"
            "可选 default 作为未命中 agent 时的兜底。优先级高于 legacy agent_llm_config。"
            '例: {"coordinator":"deepseek-v4-pro",'
            '"general-purpose":"deepseek-v4-pro","default":"gpt-5.4"}'
        ),
        config_type=str,
        default_value=None,
        required=False,
    ),
    # 多供应商模型池（JSON：池名 -> {models: [按优先级排序的 llm_model_config key]}）。
    "llm_model_pools": ConfigDefinition(
        key="llm_model_pools",
        description=(
            "多供应商模型池（JSON）。key 为池名，value.models 为按优先级排序的模型 key 列表"
            "（对应 llm_model_config 的 key）。告警/巡检场景可把模型路由值配成池名，"
            "运行时按顺序选择「未冻结且健康」的首个模型；429 触发其 capacity_group 冻结，"
            "真实失败（5xx/超时）计入健康度。模型的 capacity_group 在 llm_model_config 各项里配置"
            "（缺省为模型 key 自身）。"
            '例: {"alert_main": {"models": ["gpt-5.4", "ops-4.6", "sonnet-4.6"]}}'
        ),
        config_type=str,
        default_value=None,
        required=False,
    ),
    # 模型路由可调参数（JSON，所有字段可选，缺省走代码默认值）。
    "model_routing_params": ConfigDefinition(
        key="model_routing_params",
        description=(
            "模型路由可调参数（JSON，字段可选）。window_s 健康/QPS 滚动窗口秒数（默认 600）；"
            "bucket_s 统计分桶秒数（默认 60）；min_samples 计算健康度的最小样本数（默认 20，不足按 1.0）；"
            "unhealthy_threshold 健康度阈值（默认 0.6）；cooldown_s 429 冻结基础秒数（默认 60）；"
            "cooldown_jitter_s 冻结抖动上限秒数（默认 30）；max_fallback_hops 单次调用最大尝试模型数（默认 3）。"
            '例: {"window_s": 600, "unhealthy_threshold": 0.6, "cooldown_s": 60, "cooldown_jitter_s": 30}'
        ),
        config_type=str,
        default_value=None,
        required=False,
    ),
    "inspection_model_options": ConfigDefinition(
        key="inspection_model_options",
        description=(
            "巡检任务可选模型列表（JSON）。default 为所有人可见的模型名列表（llm_model_config 的 key，"
            "下拉直接展示模型名）；employeeGroups 为若干组「工号列表 + 该组共用额外模型列表」，"
            "与 default 合并去重，顺序为 default 在前，再按 employeeGroups 数组顺序、组内 models 顺序追加。"
            "兼容旧配置 byEmployee（工号→模型列表），等价于每组只含一人。"
            "可选 defaultPool（llm_model_pools 的池名）：配置后巡检以「用户所选模型」为主模型，"
            "仅在其调用失败时才从该池里 pick 备选重试（主模型在不在池内都无所谓）。"
            '例: {"default": ["ops-4.6", "gpt-5.4"], "defaultPool": "alert_main", "employeeGroups": ['
            '{"employees": ["10001", "10002"], "models": ["sonnet-4.5"]}]}'
        ),
        config_type=str,
        default_value="{}",
        required=False,
    ),
    # 按 agent 指定模型（JSON：agent 名 -> llm 配置）。Legacy fallback; prefer agent_model_routing.
    "agent_llm_config": ConfigDefinition(
        key="agent_llm_config",
        description=(
            "Legacy：按 agent 名称指定完整 LLM 配置（JSON）。"
            "建议迁移到 agent_model_routing + llm_model_config。"
            "key 为 agent 名，value 为 llm 配置（可含 provider: azure|anthropic|openai）。"
            '例: {"sop_executor": {"provider":"anthropic",'
            '"model":"claude-3-5-sonnet","apiKey":"...","apiUrl":"https://..."}}'
        ),
        config_type=str,
        default_value=None,
        required=False,
    ),
}

# =========================================================================
# Vision Provider Configuration
# =========================================================================

VISION_CONFIGS = {
    # Vision config (JSON format, same as llm_config). If not set, uses llm_config.
    "vision_config": ConfigDefinition(
        key="vision_config",
        description=(
            "Vision LLM configuration (JSON). If not set, uses llm_config. "
            'Example: {"apiUrl": "https://...", "apiKey": "...", "model": "gpt-4o", "version": "2025-03-01-preview"}'
        ),
        config_type=str,
        default_value=None,
        required=False,
    ),
}

# =========================================================================
# Feishu Configuration
# =========================================================================

FEISHU_CONFIGS = {
    "feishu_app_id": ConfigDefinition(
        key="feishu_app_id",
        description="Feishu application ID",
        config_type=str,
        default_value="",
        required=False,
    ),
    "feishu_app_secret": ConfigDefinition(
        key="feishu_app_secret",
        description="Feishu application secret",
        config_type=str,
        default_value="",
        required=False,
    ),
    "feishu_base_url": ConfigDefinition(
        key="feishu_base_url",
        description="Feishu API base URL",
        config_type=str,
        default_value="https://open.feishu.cn/open-apis",
        required=False,
    ),
    "feishu_tenant_domain": ConfigDefinition(
        key="feishu_tenant_domain",
        description="Feishu 租户页面域名（用于拼 wiki/docx 用户可访问链接，非 API 域名）",
        config_type=str,
        default_value="https://fintopia.feishu.cn",
        required=False,
    ),
    "feishu_default_parent_node": ConfigDefinition(
        key="feishu_default_parent_node",
        description="Default Feishu parent node token (default folder to browse). Wiki Space ID will be auto-detected from this.",
        config_type=str,
        default_value="E4J9w8sZdiGTe3kmMsucIfLEn8e",
        required=False,
    ),
    "custom_analysis_feishu_root_node": ConfigDefinition(
        key="custom_analysis_feishu_root_node",
        description="Feishu root node for custom_analysis agent's SOP directory",
        config_type=str,
        default_value=None,
        required=False,
    ),
}

# =========================================================================
# Langfuse Configuration (LLM Observability)
# =========================================================================

LANGFUSE_CONFIGS = {
    "langfuse_enabled": ConfigDefinition(
        key="langfuse_enabled",
        description="Enable/disable Langfuse tracing for LLM observability",
        config_type=bool,
        default_value=True,
        required=False,
    ),
    "langfuse_secret_key": ConfigDefinition(
        key="langfuse_secret_key",
        description="Langfuse secret key (get from https://cloud.langfuse.com or self-hosted)",
        config_type=str,
        default_value="sk-lf-e342ee30-01e3-4e20-88c2-6b8e3d78b0af",
        required=False,
    ),
    "langfuse_public_key": ConfigDefinition(
        key="langfuse_public_key",
        description="Langfuse public key (get from https://cloud.langfuse.com or self-hosted)",
        config_type=str,
        default_value="pk-lf-a0cb49e9-5f99-4c60-bd7f-88fa2b89b73e",
        required=False,
    ),
    "langfuse_host": ConfigDefinition(
        key="langfuse_host",
        description="Langfuse host URL (HTTPS). Example: https://test-langfuse.yangqianguan.com",
        config_type=str,
        default_value="http://localhost:3001/",
        required=False,
    ),
    "langfuse_project_id": ConfigDefinition(
        key="langfuse_project_id",
        description="Langfuse project id for UI deep links (/project/{id}/traces/...) and tRPC requests. Leave empty to disable tRPC tools.",
        config_type=str,
        default_value="",
        required=False,
    ),
    "langfuse_admin_session_token": ConfigDefinition(
        key="langfuse_admin_session_token",
        description=(
            "Langfuse admin session cookie value (next-auth.session-token). "
            "Used by Quality-Risk Analyst Agent to call tRPC endpoints that are unavailable via public API. "
            "Refresh manually if invalidated; token does not auto-expire while admin stays signed in."
        ),
        config_type=str,
        default_value="",
        required=False,
    ),
    "langfuse_flush_at_exit": ConfigDefinition(
        key="langfuse_flush_at_exit",
        description="Flush traces before exit (useful for short-lived processes)",
        config_type=bool,
        default_value=True,
        required=False,
    ),
    "langfuse_anonymize_user_id": ConfigDefinition(
        key="langfuse_anonymize_user_id",
        description="Hash user_id before sending to Langfuse (disable for self-hosted instances where raw email is acceptable)",
        config_type=bool,
        default_value=False,
        required=False,
    ),
}

# =========================================================================
# Web Search Configuration (Tavily)
# =========================================================================

WEB_SEARCH_CONFIGS = {
    "tavily_api_key": ConfigDefinition(
        key="tavily_api_key",
        description="Tavily API key for web search (get from https://tavily.com)",
        config_type=str,
        default_value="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",
        required=False,
    ),
}

# =========================================================================
# MongoDB Configuration
# =========================================================================

MONGODB_CONFIGS = {
    "mongodb_url": ConfigDefinition(
        key="mongodb_url",
        description="MongoDB connection URL (for Execution Agent, stores reports and execution logs)",
        config_type=str,
        default_value="mongodb://localhost:27017",
        required=False,
        # May contain password
    ),
    "mongodb_database": ConfigDefinition(
        key="mongodb_database",
        description="MongoDB database name for storing reports and execution logs",
        config_type=str,
        default_value="atticus",
        required=False,
    ),
}

# =========================================================================
# Redis Configuration
# =========================================================================

REDIS_CONFIGS = {
    "redis_url": ConfigDefinition(
        key="redis_url",
        description="Redis connection URL (used as stream buffer for chat)",
        config_type=str,
        default_value="redis://:myredissecret@localhost:6379/0",
        required=False,
    ),
    "redis_cluster": ConfigDefinition(
        key="redis_cluster",
        description="是否使用 Redis Cluster（测试/生产若为阿里云集群版需设为 true）",
        config_type=bool,
        default_value=True,
        required=False,
    ),
}

# =========================================================================
# LangGraph / Session Memory Configuration
# =========================================================================

LANGGRAPH_CONFIGS = {
    "langgraph_checkpoint_ttl_seconds": ConfigDefinition(
        key="langgraph_checkpoint_ttl_seconds",
        description="LangGraph MongoDB checkpointer TTL in seconds (0 to disable). Default: 7 days.",
        config_type=int,
        default_value=7 * 24 * 60 * 60,
        required=False,
    ),
    "artifacts_dir": ConfigDefinition(
        key="artifacts_dir",
        description=(
            "Local directory for agent file artifacts (large tool results, etc.). "
            "Each session creates a subdirectory for isolation. "
            "Must be writable; in K8s use an emptyDir mount. "
            "Default: /tmp/atticus_artifacts"
        ),
        config_type=str,
        default_value="/tmp/atticus_artifacts",
        required=False,
    ),
}

# =========================================================================
# Prompt Env (Section 2) - single key, JSON
# =========================================================================

PROMPT_ENV_CONFIGS = {
    "prompt_env_config": ConfigDefinition(
        key="prompt_env_config",
        description=(
            "Env section for agent system prompt (JSON). "
            "Fields: version (default 1.0), observability_stack (default langfuse), deployment_platform (default k8s). "
            "region is read from env var zone; infra_stack is fixed python."
        ),
        config_type=str,
        default_value='{"version":"1.0","observability_stack":"langfuse","deployment_platform":"k8s"}',
        required=False,
    ),
}

# =========================================================================
# Agent config (system editors from config center)
# =========================================================================

AGENT_CONFIG_CONFIGS = {
    "agent_config_system_editors": ConfigDefinition(
        key="agent_config_system_editors",
        description='JSON array of employee numbers (工号) who can create/edit system-type agents, e.g. ["12345"]',
        config_type=str,
        default_value="[]",
        required=False,
    ),
    "dashboard_viewers": ConfigDefinition(
        key="dashboard_viewers",
        description=(
            "Legacy dashboard viewer list. The dashboard page is visible to all users; "
            'use quality_risk_viewers to gate the quality analysis tab. e.g. ["12345","67890"]'
        ),
        config_type=str,
        default_value="[]",
        required=False,
    ),
    "quality_risk_viewers": ConfigDefinition(
        key="quality_risk_viewers",
        description='JSON array of employee numbers (工号) who can view the dashboard quality analysis tab, e.g. ["12345","67890"]',
        config_type=str,
        default_value="[]",
        required=False,
    ),
    "risk_control_viewers": ConfigDefinition(
        key="risk_control_viewers",
        description='JSON array of employee numbers (工号) who can view the risk control console, e.g. ["12345","67890"]',
        config_type=str,
        default_value="[]",
        required=False,
    ),
    "eval_center_viewers": ConfigDefinition(
        key="eval_center_viewers",
        description=(
            "JSON array of employee numbers (工号) who can view the Lifesaver eval center "
            '(评测中心) pages in the Atticus web UI, e.g. ["12345","67890"]'
        ),
        config_type=str,
        default_value="[]",
        required=False,
    ),
    "admin_mode_users": ConfigDefinition(
        key="admin_mode_users",
        description=(
            "JSON array of employee numbers (工号) who can toggle 管理员模式 on the chat "
            "(console) page; toggling on routes requests to /send (full fields), "
            'off routes to /open-send (gated open API). e.g. ["12345","67890"]'
        ),
        config_type=str,
        default_value="[]",
        required=False,
    ),
}

# =========================================================================
# Alert analysis (reanalyze SOP link override)
# =========================================================================

ALERT_ANALYSIS_CONFIGS = {
    "alert_analysis_model_routing": ConfigDefinition(
        key="alert_analysis_model_routing",
        description=(
            "告警分析按 alertType 选择 LLM 模型名（对应 llm_model_config 的 key）。"
            "JSON 为扁平映射：key 为告警类型 alertType（如 CUSTOMIZE），value 为模型名"
            "或 llm_model_pools 的池名（配成池名则启用多供应商路由）；"
            "可选 key default 为未命中时的兜底。请求体显式传 model 时优先生效。"
            '例: {"CUSTOMIZE": "gpt-5.4", "STANDARD": "alert_main", "default": "alert_main"}'
        ),
        config_type=str,
        default_value="{}",
        required=False,
    ),
}

# =========================================================================
# All Configuration Definitions
# =========================================================================

ALL_CONFIG_DEFINITIONS: dict[str, ConfigDefinition] = {
    **APP_CONFIGS,
    **LOGGING_CONFIGS,
    **LLM_CONFIGS,
    **VISION_CONFIGS,
    **FEISHU_CONFIGS,
    **LANGFUSE_CONFIGS,
    **WEB_SEARCH_CONFIGS,
    **MONGODB_CONFIGS,
    **REDIS_CONFIGS,
    **LANGGRAPH_CONFIGS,
    **PROMPT_ENV_CONFIGS,
    **AGENT_CONFIG_CONFIGS,
    **ALERT_ANALYSIS_CONFIGS,
}

# =========================================================================
# Custom Metrics MCP Configuration
# =========================================================================

CUSTOM_METRICS_MCP_CONFIGS = {
    "custom_metrics_query_url": ConfigDefinition(
        key="custom_metrics_query_url",
        description=(
            "HTTP endpoint for datasource query (POST). "
            "Expected path like /mcp/executeDatasourceQuery."
        ),
        config_type=str,
        default_value="https://alert-api.yangqianguan.com/mcp/executeDatasourceQuery",
        required=False,
    ),
    "query_validator_config": ConfigDefinition(
        key="query_validator_config",
        description=(
            "Pre-execution query validator (JSON string). "
            "enabled — master switch: false skips all layers and validator metrics. "
            "enable_layer3_dryrun — remote EXPLAIN for MySQL/ClickHouse (extra RTT). "
            "enable_dryrun_slow_engines — add Hive/Lindorm when layer3 is on. "
            "enable_prompt_injection — inject datasource schema + rules into coordinator prompt. "
            'Example: {"enabled": true, "enable_layer3_dryrun": false, '
            '"enable_dryrun_slow_engines": false, "enable_prompt_injection": true}'
        ),
        config_type=str,
        default_value=(
            '{"enabled": true, "enable_layer3_dryrun": false, '
            '"enable_dryrun_slow_engines": false, "enable_prompt_injection": false}'
        ),
        required=False,
    ),
    "datasource_query_timeouts": ConfigDefinition(
        key="datasource_query_timeouts",
        description=(
            "Per-engine timeouts (seconds) for execute_datasource_query, JSON string. "
            'Schema: {"connect": float, "write": float, "pool": float, '
            '"read_default": float, "read_by_engine": {<db_type>: float}}. '
            "connect/write/pool apply to ALL engines and short-circuit "
            "non-query failures (DNS, TCP). read_by_engine overrides "
            "read_default per engine. Hive defaults to 120s because MR/Tez "
            "scheduling itself takes 30+s; HBase defaults to 60s for big "
            "scans; Redis stays at 30s — its agents are taught to keep "
            "SCAN COUNT small. Unknown engines fall back to read_default. "
            'Example: {"connect": 5, "write": 10, "pool": 5, '
            '"read_default": 30, "read_by_engine": {"hive": 120, "hbase": 60}}'
        ),
        config_type=str,
        default_value=(
            '{"connect": 5, "write": 10, "pool": 5, '
            '"read_default": 30, '
            '"read_by_engine": {"hive": 120, "hbase": 60}}'
        ),
        required=False,
    ),
}

# Append custom metrics MCP configs
ALL_CONFIG_DEFINITIONS.update(CUSTOM_METRICS_MCP_CONFIGS)

DASHBOARD_INFLUX_CONFIGS = {
    "influx_adoption_datasource_name": ConfigDefinition(
        key="influx_adoption_datasource_name",
        description=(
            "Datasource name used to query TICKET_PROCESS_ATTICUS adoption "
            "metrics from InfluxDB (via custom_metrics_query_url)."
        ),
        config_type=str,
        default_value="YQG",
        required=False,
    ),
    "influx_write_config": ConfigDefinition(
        key="influx_write_config",
        description=(
            "InfluxDB 1.x write connection as JSON (contains SECRET). "
            "Shape: "
            '{"url": "http://host:8086", "db": "atticus", '
            '"rp": "one_month", "username": "...", "password": "..."}. '
            "When empty or missing 'url'/'db', the writer runs in no-op "
            "mode and emit() calls are silently discarded — safe for "
            "local/test environments."
        ),
        config_type=str,
        default_value="",
        required=False,
    ),
}

ALL_CONFIG_DEFINITIONS.update(DASHBOARD_INFLUX_CONFIGS)

# =========================================================================
# APM (Rhino) Configuration
# =========================================================================

APM_CONFIGS = {
    "apm_rhino_base_url": ConfigDefinition(
        key="apm_rhino_base_url",
        description="Base URL for APM API",
        config_type=str,
        default_value="https://rhino.fintopia.tech",
        required=False,
    ),
    "apm_appcenter_base_url": ConfigDefinition(
        key="apm_appcenter_base_url",
        description="Base URL for AppCenter OpenAPI (used to resolve appId by exact app name).",
        config_type=str,
        default_value="https://appcenter.fintopia.tech",
        required=False,
    ),
    "apm_aone_extra_base_url": ConfigDefinition(
        key="apm_aone_extra_base_url",
        description="Base URL for Aone-Extra OpenAPI (used to query release order details).",
        config_type=str,
        default_value="https://aone-extra.fintopia.tech",
        required=False,
    ),
}

ALL_CONFIG_DEFINITIONS.update(APM_CONFIGS)

# =========================================================================
# SLS (Aliyun Log Service) Configuration
# =========================================================================

SLS_CONFIGS = {
    "sls_region_config": ConfigDefinition(
        key="sls_region_config",
        description=(
            "SLS configuration by region (JSON). "
            'Example: {"cn": {"projectName": "xxx", "endpoint": "cn-beijing.log.aliyuncs.com", '
            '"accessId": "xxx", "accessKey": "xxx"}, "id": {...}}'
        ),
        config_type=str,
        default_value=None,
        required=False,
    ),
    "sls_default_region": ConfigDefinition(
        key="sls_default_region",
        description="Default SLS region to use (e.g., 'cn', 'id'). Defaults to 'cn'.",
        config_type=str,
        default_value="cn",
        required=False,
    ),
    "istio_logstore": ConfigDefinition(
        key="istio_logstore",
        description="SLS logstore name for Istio sidecar access logs. Defaults to 'istio'.",
        config_type=str,
        default_value="istio",
        required=False,
    ),
    "k8s_event_logstore": ConfigDefinition(
        key="k8s_event_logstore",
        description="SLS logstore name for Kubernetes cluster events. Defaults to 'k8s-event'.",
        config_type=str,
        default_value="k8s-event",
        required=False,
    ),
}

ALL_CONFIG_DEFINITIONS.update(SLS_CONFIGS)

# =========================================================================
# Alert API Configuration
# =========================================================================

ALERT_API_CONFIGS = {
    "alert_api_base_url": ConfigDefinition(
        key="alert_api_base_url",
        description="Base URL for Alert API (ticket detail endpoint)",
        config_type=str,
        default_value="http://localhost:9300",
        required=False,
    ),
    "alert_pre_verification_enabled": ConfigDefinition(
        key="alert_pre_verification_enabled",
        description=(
            "告警分析前验真开关（配置中心 / 环境变量）。"
            "为 true 时对 alert 分析请求执行预验真（可能短路）；"
            "为 false 时不调用验真，行为与未实现验真时一致。"
        ),
        config_type=bool,
        default_value=True,
        required=False,
    ),
    "alert_pre_verification_append_query_enabled": ConfigDefinition(
        key="alert_pre_verification_append_query_enabled",
        description=(
            "验真通过后是否把验真结果追加到 query。"
            "仅在 alert_pre_verification_enabled=true 时生效；"
            "默认 false，表示即使验真通过也不改写 query。"
        ),
        config_type=bool,
        default_value=False,
        required=False,
    ),
}

ALL_CONFIG_DEFINITIONS.update(ALERT_API_CONFIGS)

# =========================================================================
# Lifesaver Service Configuration
# =========================================================================

LIFESAVER_CONFIGS = {
    "lifesaver_base_url": ConfigDefinition(
        key="lifesaver_base_url",
        description=(
            "Base URL for atticus-lifesaver service, e.g. "
            "'http://atticus-lifesaver:8110'. Defaults to local development "
            "'http://127.0.0.1:8110' when unset."
        ),
        config_type=str,
        default_value="http://127.0.0.1:8110",
        required=False,
    ),
}

ALL_CONFIG_DEFINITIONS.update(LIFESAVER_CONFIGS)

# =========================================================================
# GitLab Configuration (Code Analysis subagent)
# =========================================================================

GITLAB_CONFIGS = {
    "gitlab_instances": ConfigDefinition(
        key="gitlab_instances",
        description=(
            'GitLab instances (JSON array). Each item: {"name": "...", "url": "https://gitlab.example.com", "private_token": "glpat-xxx"}. '
            "Used by Code Analysis subagent to query files, MR, commits. Empty or unset => subagent not registered."
        ),
        config_type=str,
        default_value=None,
        required=False,
    ),
}

ALL_CONFIG_DEFINITIONS.update(GITLAB_CONFIGS)

# =========================================================================
# Phabricator Configuration (Code Review)
# =========================================================================

PHABRICATOR_CONFIGS = {
    "phabricator_instance": ConfigDefinition(
        key="phabricator_instance",
        description=(
            "Phabricator 实例配置 (JSON object)。"
            '格式: {"url": "https://code.example.com", "token": "api-xxx"}。'
            "用于读取 Differential（代码评审）内容。未配置则 Phabricator 工具不可用。"
        ),
        config_type=str,
        default_value=None,
        required=False,
    ),
}

ALL_CONFIG_DEFINITIONS.update(PHABRICATOR_CONFIGS)

# =========================================================================
# Grafana Configuration
# =========================================================================

GRAFANA_CONFIGS = {
    "grafana_base_url": ConfigDefinition(
        key="grafana_base_url",
        description="Grafana base URL (e.g. https://grafana.example.com). Extracted from dashboard URL if not set.",
        config_type=str,
        default_value="",
        required=False,
    ),
    "grafana_service_account_token": ConfigDefinition(
        key="grafana_service_account_token",
        description="Grafana Service Account Token for API access (Bearer auth)",
        config_type=str,
        default_value="",
        required=False,
    ),
}

ALL_CONFIG_DEFINITIONS.update(GRAFANA_CONFIGS)

# =========================================================================
# Yjob Configuration (自动巡检调度)
# =========================================================================

YJOB_CONFIGS = {
    "yjob_config": ConfigDefinition(
        key="yjob_config",
        description=(
            "Yjob 配置（JSON）。字段：app_name（必填，与 Yjob Admin 中 App 一致）、scheduler_url（Executor 调度中心地址）、"
            "admin_url（Client 用 Admin API 地址）、token（Admin 写操作鉴权）、executor_port（Executor 端口，默认 8080）、"
            "可选 service_name、namespace、cluster_name（K8s 信息）；"
            "inspection_service_tag_list（JSON 数组，字符串列表，巡检任务 BeanJob 下发到 Executor 时使用的 service tag，具体 tag 由环境在配置中心填写）。"
            '例：{"app_name":"atticus","scheduler_url":"http://...","admin_url":"http://...","token":"...",'
            '"inspection_service_tag_list":["cluster-prod","region-cn"]}'
        ),
        config_type=str,
        default_value=None,
        required=False,
    ),
}

ALL_CONFIG_DEFINITIONS.update(YJOB_CONFIGS)

# =========================================================================
# Adoption Reminder Configuration (巡检采纳退闭提醒)
# =========================================================================

ADOPTION_REMINDER_CONFIGS = {
    "adoption_reminder_escalation_minutes": ConfigDefinition(
        key="adoption_reminder_escalation_minutes",
        description=(
            "采纳提醒退闭时间表（JSON 数组，单位分钟），基于报告 created_at 的绝对偏移。"
            "数组长度即最大提醒次数。默认 [30, 90, 210] 表示产出后 30min、1.5h、3.5h 各提醒一次。"
        ),
        config_type=str,
        default_value="[30, 90, 210]",
        required=False,
    ),
    "adoption_reminder_min_interval_minutes": ConfigDefinition(
        key="adoption_reminder_min_interval_minutes",
        description="两次采纳提醒之间的最小间隔（分钟），防止因调度延迟导致多次提醒扎堆。默认 20。",
        config_type=int,
        default_value=20,
        required=False,
    ),
}

ALL_CONFIG_DEFINITIONS.update(ADOPTION_REMINDER_CONFIGS)

# =========================================================================
# Auth Configuration (Chidori token verification)
# =========================================================================

AUTH_CONFIGS = {
    "chidori_api_base_url": ConfigDefinition(
        key="chidori_api_base_url",
        description="Chidori API base URL for auth token verification",
        config_type=str,
        default_value="https://chidori-admin-test.yangqianguan.com",
        required=False,
    ),
    "auth_token_cookie_name": ConfigDefinition(
        key="auth_token_cookie_name",
        description="Cookie name for auth token (test: YQG_UNITE_TOKEN_TEST, prod: YQG_UNITE_TOKEN_PROD)",
        config_type=str,
        default_value="YQG_UNITE_TOKEN_TEST",
        required=False,
    ),
}

ALL_CONFIG_DEFINITIONS.update(AUTH_CONFIGS)

# =========================================================================
# Aliyun OSS Configuration (Chat Image Storage)
# =========================================================================

OSS_CONFIGS = {
    "oss.aliyun.accessKeyId": ConfigDefinition(
        key="oss.aliyun.accessKeyId",
        description="Aliyun OSS Access Key ID",
        config_type=str,
        default_value=None,
        required=False,
    ),
    "oss.aliyun.accessKeySecret": ConfigDefinition(
        key="oss.aliyun.accessKeySecret",
        description="Aliyun OSS Access Key Secret",
        config_type=str,
        default_value=None,
        required=False,
    ),
    "oss.aliyun.endpoint": ConfigDefinition(
        key="oss.aliyun.endpoint",
        description="Aliyun OSS endpoint (e.g. oss-cn-shanghai.aliyuncs.com)",
        config_type=str,
        default_value=None,
        required=False,
    ),
    "oss.aliyun.bucket": ConfigDefinition(
        key="oss.aliyun.bucket",
        description="Aliyun OSS bucket name",
        config_type=str,
        default_value=None,
        required=False,
    ),
    "oss.aliyun.domain": ConfigDefinition(
        key="oss.aliyun.domain",
        description="Aliyun OSS public-read domain for image URLs (CDN or bucket domain)",
        config_type=str,
        default_value=None,
        required=False,
    ),
}

ALL_CONFIG_DEFINITIONS.update(OSS_CONFIGS)

# =========================================================================
# Service Topology Configuration (direct HTTP; replaces topology MCP)
# =========================================================================

TOPOLOGY_CONFIGS = {
    "topology_api_base_url": ConfigDefinition(
        key="topology_api_base_url",
        description="Base URL for Service Topology HTTP API (direct call, no MCP).",
        config_type=str,
        default_value="https://rhino.fintopia.tech",
        required=False,
    ),
}

ALL_CONFIG_DEFINITIONS.update(TOPOLOGY_CONFIGS)

# =========================================================================
# Preset MCP Server Configuration (Profiling)
# =========================================================================

PRESET_MCP_CONFIGS = {
    "profiling_mcp_url": ConfigDefinition(
        key="profiling_mcp_url",
        description="CPU Profiling (Pyroscope) MCP Server URL (streamable-http).",
        config_type=str,
        default_value="https://mcp.fintopia.tech/component-service?token=LkImAVFyXRVABFsKGHliRnUCA38HeHlHFQEISHMqR2AKWhEwTiUTfAQ5T2YJTH0VeEJaZg8=",
        required=False,
    ),
}

ALL_CONFIG_DEFINITIONS.update(PRESET_MCP_CONFIGS)

# =========================================================================
# Quality Risk Scan Thresholds
# =========================================================================

QUALITY_RISK_CONFIGS = {
    "quality_risk_thresholds": ConfigDefinition(
        key="quality_risk_thresholds",
        description=(
            "质量风控扫描阈值（JSON）。"
            "字段：trace_duration_s（长 trace 阈值，秒，默认 300）、"
            "tool_call_duration_s（长工具调用阈值，秒，默认 60）、"
            "trace_cost_usd（高额 trace 阈值，美元，默认 7）、"
            "session_cost_usd（高额 session 阈值，美元，默认 14）。"
            '例: {"trace_duration_s": 300, "tool_call_duration_s": 60, "trace_cost_usd": 7, "session_cost_usd": 14}'
        ),
        config_type=str,
        default_value='{"trace_duration_s": 1800, "tool_call_duration_s": 60, "trace_cost_usd": 7, "session_cost_usd": 14}',
        required=False,
    ),
}

ALL_CONFIG_DEFINITIONS.update(QUALITY_RISK_CONFIGS)

# =========================================================================
# Code Execution
# =========================================================================

CODE_EXEC_CONFIGS = {
    "code_exec_timeout": ConfigDefinition(
        key="code_exec_timeout",
        description="code_exec tool timeout in seconds (filesystem mode)",
        config_type=int,
        default_value=120,
        required=False,
    ),
}

ALL_CONFIG_DEFINITIONS.update(CODE_EXEC_CONFIGS)

# =========================================================================
# Trace Lifecycle / Per-Agent Concurrency
# =========================================================================

TRACE_LIFECYCLE_CONFIGS = {
    "agent_max_concurrent": ConfigDefinition(
        key="agent_max_concurrent",
        description=(
            "Per-agent 并发上限（JSON dict）。按 agent_name 指定各 agent 最大同时执行的 trace 数，"
            '超出硬拒绝。例: {"default": 30, "alert_xxx": 5}。'
            '解析顺序：先查 agent_name 显式配置 → 再查 "default" key → 最后代码兜底 20。'
        ),
        config_type=str,
        default_value=None,
        required=False,
    ),
    "legacy_trace_compat_enabled": ConfigDefinition(
        key="legacy_trace_compat_enabled",
        description=(
            "Recovery 是否同时扫描老格式 atticus:trace:active_set 索引（限时双读兼容期）。"
            "上线时设为 true，老格式数据自然过期（≥ 1 周）后置为 false。"
            "动态生效，无需发版。"
        ),
        config_type=bool,
        default_value=True,
        required=False,
    ),
}

ALL_CONFIG_DEFINITIONS.update(TRACE_LIFECYCLE_CONFIGS)

# =========================================================================
# Ticket System (自定义工单系统)
# =========================================================================

TICKET_CONFIGS = {
    "ticket_default_sop": ConfigDefinition(
        key="ticket_default_sop",
        description=(
            "工单默认 SOP 链接。事件入参未携带 sop 时作为兜底，"
            "用于工单分析 / 验证 / 回写各阶段共同遵循的 SOP（飞书 wiki 链接或文本指令）。"
        ),
        config_type=str,
        default_value="",
        required=False,
    ),
    "ticket_default_verify_plan": ConfigDefinition(
        key="ticket_default_verify_plan",
        description=(
            "工单 POST CHECK 默认验证计划（JSON）。字段：initial_delay_min（首次延迟，默认 1）、"
            "interval_min（执行间隔分钟，默认 1）、consecutive（连续通过几次即关闭，默认 3）、"
            "max_runs（最多执行多少次，超出退回待确认，默认 12）、checks（检查项数组，可选）。"
            '例: {"initial_delay_min":1,"interval_min":1,"consecutive":3,"max_runs":12}'
        ),
        config_type=str,
        default_value='{"initial_delay_min":1,"interval_min":1,"consecutive":3,"max_runs":12}',
        required=False,
    ),
    "ticket_default_priority": ConfigDefinition(
        key="ticket_default_priority",
        description="工单默认优先级（事件未携带 priority 时兜底）。取值 P0/P1/P2/P3，默认 P3。",
        config_type=str,
        default_value="P3",
        required=False,
    ),
    "ticket_default_notify_group": ConfigDefinition(
        key="ticket_default_notify_group",
        description="工单默认通知接收组（source_meta.notify.group_id 为空时兜底），不配置则不发群通知。",
        config_type=str,
        default_value="",
        required=False,
    ),
    "ticket_default_agent_name": ConfigDefinition(
        key="ticket_default_agent_name",
        description="工单分析/验证/回写默认使用的 Agent 名称（对应 agent_config）。不配置则回落 coordinator。",
        config_type=str,
        default_value="",
        required=False,
    ),
    "ticket_intake_tokens": ConfigDefinition(
        key="ticket_intake_tokens",
        description=(
            "工单接入方 X-Atticus-Token 鉴权 + 限流配置（JSON）。key 为 token，"
            "value 为对象 {source, rate_limit_per_min?}。source 必填用于标识来源；"
            "rate_limit_per_min 可选，>0 时按该值/分钟限流，缺省/<=0 不限流。"
            "Redis 不可用时限流降级放行。例: "
            '{"tok_pay_xxx":{"source":"pay-gateway","rate_limit_per_min":60},'
            '"tok_risk_yyy":{"source":"risk-engine"}}'
        ),
        config_type=str,
        default_value="{}",
        required=False,
    ),
}

ALL_CONFIG_DEFINITIONS.update(TICKET_CONFIGS)

# =========================================================================
# rag 反向集成（Phase 2.5：atticus UI 一站式绑定企微机器人 → rag /api/bot-agent/*）
# =========================================================================

RAG_INTEGRATION_CONFIGS = {
    "rag_endpoint": ConfigDefinition(
        key="rag_endpoint",
        description=(
            "rag 服务的对内 base URL（含 scheme + host + port，末尾无斜杠）。"
            "atticus 后端调 rag /api/bot-agent/bind、/unbind 时使用；"
            "网关/内网直连地址即可，无需鉴权 token（rag 侧当前不做应用层鉴权，"
            "依赖网关/内网边界做访问控制）。例：http://rag.internal:8080"
        ),
        config_type=str,
        default_value="",
        required=False,
    ),
    # 注：rag category 现在在代码里固化为常量 "atticus"
    # （见 atticus/api/agent/rag_binding_routes.py 的 _ATTICUS_CATEGORY），
    # 不再作为运行时配置，避免运营误改导致 rag 侧 category_registry 找不到。
    # 若未来需要按环境切换 category，再在此处恢复 rag_default_category 定义。
}

ALL_CONFIG_DEFINITIONS.update(RAG_INTEGRATION_CONFIGS)


def get_config_definition(key: str) -> Optional[ConfigDefinition]:
    return ALL_CONFIG_DEFINITIONS.get(key) or ALL_CONFIG_DEFINITIONS.get(key.lower())
