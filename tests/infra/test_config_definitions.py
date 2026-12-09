"""Tests for configuration definitions."""

from atticus.infra.config_definitions import (
    ALL_CONFIG_DEFINITIONS,
    APM_CONFIGS,
    APP_CONFIGS,
    CUSTOM_METRICS_MCP_CONFIGS,
    FEISHU_CONFIGS,
    LANGFUSE_CONFIGS,
    LANGGRAPH_CONFIGS,
    LLM_CONFIGS,
    LOGGING_CONFIGS,
    MONGODB_CONFIGS,
    SLS_CONFIGS,
    VISION_CONFIGS,
    WEB_SEARCH_CONFIGS,
    ConfigDefinition,
    get_config_definition,
)


class TestConfigDefinition:
    """Tests for ConfigDefinition class."""

    def test_config_definition_creation(self):
        """Test creating a ConfigDefinition instance."""
        config = ConfigDefinition(
            key="test_key",
            description="Test description",
            config_type=str,
            default_value="default",
            required=True,
        )

        assert config.key == "test_key"
        assert config.description == "Test description"
        assert config.config_type == str
        assert config.default_value == "default"
        assert config.required is True

    def test_config_definition_defaults(self):
        """Test ConfigDefinition with default values."""
        config = ConfigDefinition(
            key="test",
            description="Test",
            config_type=int,
        )

        assert config.default_value is None
        assert config.required is False

    def test_config_definition_various_types(self):
        """Test ConfigDefinition with various config_type values."""
        # String type
        str_config = ConfigDefinition(
            key="str_config",
            description="String config",
            config_type=str,
            default_value="hello",
        )
        assert str_config.config_type == str

        # Int type
        int_config = ConfigDefinition(
            key="int_config",
            description="Int config",
            config_type=int,
            default_value=42,
        )
        assert int_config.config_type == int

        # Bool type
        bool_config = ConfigDefinition(
            key="bool_config",
            description="Bool config",
            config_type=bool,
            default_value=False,
        )
        assert bool_config.config_type == bool


class TestAppConfigs:
    """Tests for APP_CONFIGS definitions."""

    def test_app_name_config(self):
        """Test app_name configuration."""
        config = APP_CONFIGS["app_name"]
        assert config.key == "app_name"
        assert config.config_type == str
        assert config.default_value == "Atticus"
        assert config.required is False

    def test_debug_config(self):
        """Test debug configuration."""
        config = APP_CONFIGS["debug"]
        assert config.key == "debug"
        assert config.config_type == bool
        assert config.default_value is False

    def test_host_config(self):
        """Test host configuration."""
        config = APP_CONFIGS["host"]
        assert config.key == "host"
        assert config.config_type == str
        assert config.default_value == "0.0.0.0"

    def test_port_config(self):
        """Test port configuration."""
        config = APP_CONFIGS["port"]
        assert config.key == "port"
        assert config.config_type == int
        assert config.default_value == 8000


class TestLoggingConfigs:
    """Tests for LOGGING_CONFIGS definitions."""

    def test_log_dir_config(self):
        """Test log_dir configuration."""
        config = LOGGING_CONFIGS["log_dir"]
        assert config.key == "log_dir"
        assert config.config_type == str
        assert config.default_value == ""

    def test_log_level_config(self):
        """Test log_level configuration."""
        config = LOGGING_CONFIGS["log_level"]
        assert config.key == "log_level"
        assert config.config_type == str
        assert config.default_value is None


class TestLLMConfigs:
    """Tests for LLM_CONFIGS definitions."""

    def test_llm_config(self):
        """Test llm_config configuration."""
        config = LLM_CONFIGS["llm_config"]
        assert config.key == "llm_config"
        assert config.config_type == str
        assert config.default_value is None

    def test_llm_fast_model(self):
        """Test llm_fast_model configuration."""
        config = LLM_CONFIGS["llm_fast_model"]
        assert config.key == "llm_fast_model"
        assert config.config_type is str
        assert config.default_value == "deepseek-v4-flash"
        assert "llm_fast_config" not in LLM_CONFIGS

    def test_llm_fast_fallback_chain(self):
        """Test llm_fast_fallback_chain configuration."""
        config = LLM_CONFIGS["llm_fast_fallback_chain"]
        assert config.key == "llm_fast_fallback_chain"
        assert config.config_type is str
        assert config.default_value is None

    def test_agent_model_routing_config(self):
        """Test agent_model_routing configuration."""
        config = LLM_CONFIGS["agent_model_routing"]
        assert config.key == "agent_model_routing"
        assert config.config_type is str
        assert config.default_value is None

    def test_chat_model_routing_config(self):
        """Test chat_model_routing configuration."""
        config = LLM_CONFIGS["chat_model_routing"]
        assert config.key == "chat_model_routing"
        assert config.config_type is str
        assert config.default_value is None


class TestVisionConfigs:
    """Tests for VISION_CONFIGS definitions."""

    def test_vision_config(self):
        """Test vision_config configuration."""
        config = VISION_CONFIGS["vision_config"]
        assert config.key == "vision_config"
        assert config.config_type == str
        assert config.default_value is None


class TestFeishuConfigs:
    """Tests for FEISHU_CONFIGS definitions."""

    def test_feishu_app_id_config(self):
        """Test feishu_app_id configuration."""
        config = FEISHU_CONFIGS["feishu_app_id"]
        assert config.key == "feishu_app_id"
        assert config.config_type == str

    def test_feishu_app_secret_config(self):
        """Test feishu_app_secret configuration."""
        config = FEISHU_CONFIGS["feishu_app_secret"]
        assert config.key == "feishu_app_secret"
        assert config.config_type == str

    def test_feishu_base_url_config(self):
        """Test feishu_base_url configuration."""
        config = FEISHU_CONFIGS["feishu_base_url"]
        assert config.key == "feishu_base_url"
        assert "feishu.cn" in config.default_value

    def test_feishu_default_parent_node_config(self):
        """Test feishu_default_parent_node configuration."""
        config = FEISHU_CONFIGS["feishu_default_parent_node"]
        assert config.key == "feishu_default_parent_node"
        assert config.default_value is not None


class TestLangfuseConfigs:
    """Tests for LANGFUSE_CONFIGS definitions."""

    def test_langfuse_enabled_config(self):
        """Test langfuse_enabled configuration."""
        config = LANGFUSE_CONFIGS["langfuse_enabled"]
        assert config.key == "langfuse_enabled"
        assert config.config_type == bool
        assert config.default_value is True

    def test_langfuse_secret_key_config(self):
        """Test langfuse_secret_key configuration."""
        config = LANGFUSE_CONFIGS["langfuse_secret_key"]
        assert config.key == "langfuse_secret_key"
        assert config.config_type == str

    def test_langfuse_host_config(self):
        """Test langfuse_host configuration."""
        config = LANGFUSE_CONFIGS["langfuse_host"]
        assert config.key == "langfuse_host"
        assert "localhost" in config.default_value or "langfuse" in config.default_value


class TestWebSearchConfigs:
    """Tests for WEB_SEARCH_CONFIGS definitions."""

    def test_tavily_api_key_config(self):
        """Test tavily_api_key configuration."""
        config = WEB_SEARCH_CONFIGS["tavily_api_key"]
        assert config.key == "tavily_api_key"
        assert config.config_type == str


class TestMongoDBConfigs:
    """Tests for MONGODB_CONFIGS definitions."""

    def test_mongodb_url_config(self):
        """Test mongodb_url configuration."""
        config = MONGODB_CONFIGS["mongodb_url"]
        assert config.key == "mongodb_url"
        assert config.config_type == str
        assert "mongodb://" in config.default_value

    def test_mongodb_database_config(self):
        """Test mongodb_database configuration."""
        config = MONGODB_CONFIGS["mongodb_database"]
        assert config.key == "mongodb_database"
        assert config.config_type == str
        assert config.default_value == "atticus"


class TestLanggraphConfigs:
    """Tests for LANGGRAPH_CONFIGS definitions."""

    def test_checkpoint_ttl_config(self):
        """Test langgraph_checkpoint_ttl_seconds configuration."""
        config = LANGGRAPH_CONFIGS["langgraph_checkpoint_ttl_seconds"]
        assert config.key == "langgraph_checkpoint_ttl_seconds"
        assert config.config_type == int
        # Default is 7 days in seconds
        assert config.default_value == 7 * 24 * 60 * 60


class TestCustomMetricsMCPConfigs:
    """Tests for CUSTOM_METRICS_MCP_CONFIGS definitions."""

    def test_custom_metrics_query_url_config(self):
        """Test custom_metrics_query_url configuration."""
        config = CUSTOM_METRICS_MCP_CONFIGS["custom_metrics_query_url"]
        assert config.key == "custom_metrics_query_url"
        assert config.config_type == str


class TestAPMConfigs:
    """Tests for APM_CONFIGS definitions."""

    def test_apm_rhino_base_url_config(self):
        """Test apm_rhino_base_url configuration."""
        config = APM_CONFIGS["apm_rhino_base_url"]
        assert config.key == "apm_rhino_base_url"
        assert config.config_type == str
        assert "rhino" in config.default_value

    def test_apm_appcenter_base_url_config(self):
        """Test apm_appcenter_base_url configuration."""
        config = APM_CONFIGS["apm_appcenter_base_url"]
        assert config.key == "apm_appcenter_base_url"
        assert config.config_type == str


class TestSLSConfigs:
    """Tests for SLS_CONFIGS definitions."""

    def test_sls_region_config(self):
        """Test sls_region_config configuration."""
        config = SLS_CONFIGS["sls_region_config"]
        assert config.key == "sls_region_config"
        assert config.config_type == str

    def test_sls_default_region_config(self):
        """Test sls_default_region configuration."""
        config = SLS_CONFIGS["sls_default_region"]
        assert config.key == "sls_default_region"
        assert config.default_value == "cn"


class TestAllConfigDefinitions:
    """Tests for ALL_CONFIG_DEFINITIONS aggregation."""

    def test_all_configs_combined(self):
        """Test that all config groups are in ALL_CONFIG_DEFINITIONS."""
        all_keys = set(ALL_CONFIG_DEFINITIONS.keys())

        # Check that configs from each group are present
        for key in APP_CONFIGS:
            assert key in all_keys
        for key in LOGGING_CONFIGS:
            assert key in all_keys
        for key in LLM_CONFIGS:
            assert key in all_keys
        for key in FEISHU_CONFIGS:
            assert key in all_keys
        for key in LANGFUSE_CONFIGS:
            assert key in all_keys
        for key in MONGODB_CONFIGS:
            assert key in all_keys
        for key in APM_CONFIGS:
            assert key in all_keys
        for key in SLS_CONFIGS:
            assert key in all_keys

    def test_all_configs_are_config_definitions(self):
        """Test that all values are ConfigDefinition instances."""
        for key, value in ALL_CONFIG_DEFINITIONS.items():
            assert isinstance(value, ConfigDefinition), f"{key} is not a ConfigDefinition"

    def test_all_keys_match_config_keys(self):
        """Test that dictionary keys match ConfigDefinition.key values."""
        for dict_key, config in ALL_CONFIG_DEFINITIONS.items():
            assert dict_key == config.key, f"Mismatch: {dict_key} != {config.key}"


class TestGetConfigDefinition:
    """Tests for get_config_definition function."""

    def test_get_existing_config(self):
        """Test getting an existing config definition."""
        config = get_config_definition("app_name")
        assert config is not None
        assert config.key == "app_name"

    def test_get_config_case_insensitive(self):
        """Test that lookup is case-insensitive."""
        config1 = get_config_definition("APP_NAME")
        config2 = get_config_definition("app_name")
        config3 = get_config_definition("App_Name")

        assert config1 is not None
        assert config2 is not None
        assert config3 is not None
        assert config1.key == config2.key == config3.key

    def test_get_nonexistent_config(self):
        """Test getting a nonexistent config definition."""
        config = get_config_definition("nonexistent_key")
        assert config is None

    def test_get_various_configs(self):
        """Test getting various config definitions."""
        configs_to_test = [
            "debug",
            "mongodb_url",
            "feishu_app_id",
            "langfuse_enabled",
            "llm_config",
            "agent_model_routing",
        ]

        for key in configs_to_test:
            config = get_config_definition(key)
            assert config is not None, f"Config {key} not found"
            assert config.key == key
