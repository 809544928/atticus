import logging
import os
import threading
from pathlib import Path

from dotenv import load_dotenv

logger = logging.getLogger(__name__)

# Check if local mode is enabled (USE_DOTENV=1 or --local flag)
_use_dotenv = os.getenv("USE_DOTENV", "").lower() in ("1", "true", "yes")

if _use_dotenv:
    # Local mode: load .env file, skip config-center
    _dotenv_path = Path(__file__).parent.parent.parent.parent / ".env"
    if _dotenv_path.exists():
        load_dotenv(_dotenv_path)
        logger.info(f"Local mode: loaded config from {_dotenv_path}")
    else:
        logger.warning(f"Local mode enabled but .env not found at {_dotenv_path}")

_config_center_client = None
_config_center_lock = threading.Lock()
_config_center_enabled = False

# SDK 的 LongPollingClient 每 30 秒自动 reload_cache，绝大多数场景够用。
# 若需要读取时强制拉最新（不等轮询），可将 key 加入此集合。
# 注意：频繁 reload_cache 会增加远端请求，仅对时效性要求高的 key 启用。
_FORCE_REFRESH_KEYS: frozenset[str] = frozenset(
    {
        "agent_llm_config",
        "agent_model_routing",
        "agent_config_system_editors",
        "chat_model_routing",
        "dashboard_viewers",
        "quality_risk_viewers",
        "risk_control_viewers",
        "eval_center_viewers",
        "admin_mode_users",
        "llm_config",
        "llm_fast_fallback_chain",
        "llm_fast_model",
        "llm_model_config",
        "vision_config",
        # Langfuse admin session rotates manually; must pick up immediately for tRPC.
        "langfuse_admin_session_token",
    }
)


def _init_config_center_client():
    global _config_center_client, _config_center_enabled

    # Skip config-center in local mode
    if _use_dotenv:
        logger.info("Local mode: skipping config-center, using environment variables")
        return None

    try:
        # Try to import config center client
        # Reduce SDK log verbosity (set to WARNING to suppress INFO/ERROR logs)
        import logging

        from client.Client import Client

        sdk_loggers = [
            logging.getLogger("client.ConfigManager"),
            logging.getLogger("client.ConfigServerAware"),
            logging.getLogger("client.Client"),
            logging.getLogger("client.LongPollingClient"),
        ]
        for sdk_logger in sdk_loggers:
            sdk_logger.setLevel(logging.WARNING)

        # Try to load from config.ini first
        config_ini_path = Path(__file__).parent.parent.parent.parent / "config.ini"

        if config_ini_path.exists():
            cluster_env = os.getenv("ENV") or "dev"
            original_env = os.getenv("ENV") or "dev"
            if cluster_env != original_env:
                os.environ["ENV"] = cluster_env

            logger.info(
                f"Initializing Config Center client from {config_ini_path} "
                f"(environment: {cluster_env})"
            )

            try:
                client = Client()
                _config_center_client = client
                _config_center_enabled = True
                logger.info("Config Center client initialized successfully")
                return client
            finally:
                # Restore original ENV if we modified it
                if original_env is None:
                    os.environ.pop("ENV", None)
                else:
                    os.environ["ENV"] = original_env
        else:
            # Try to build client from environment variables
            config_service_url = os.getenv("CONFIG_SERVICE_URL")
            config_name = os.getenv("CONFIG_NAME", "atticus")
            config_profile = os.getenv("CONFIG_PROFILE") or os.getenv("ENV", "dev")

            if config_service_url:
                logger.info(
                    f"Initializing Config Center client from environment: "
                    f"{config_service_url}, {config_name}, {config_profile}"
                )
                client = Client.build_client(config_service_url, config_name, config_profile)
                _config_center_client = client
                _config_center_enabled = True
                logger.info("Config Center client initialized successfully")
                return client
            else:
                logger.debug("Config Center not configured (no config.ini or CONFIG_SERVICE_URL)")
                return None

    except ImportError as e:
        logger.warning(f"Config Center SDK not available: {e}. Using environment variables only.")
        return None
    except Exception as e:
        logger.warning(
            f"Failed to initialize Config Center client: {e}. Using environment variables only."
        )
        return None


def _get_config_center_client():
    global _config_center_client

    # Fast path: return if already initialized
    if _config_center_client is not None:
        return _config_center_client

    # First check without lock (fast path)
    if _config_center_client is None:
        # Perform time-consuming initialization OUTSIDE the lock
        # This may involve network calls and long polling
        temp_client = _init_config_center_client()

        # Now enter the lock only for the final check and assignment
        with _config_center_lock:
            # Double-check: another thread might have initialized it while we were creating temp_client
            if _config_center_client is None:
                _config_center_client = temp_client
            # If another thread initialized it, temp_client will be discarded (no harm)

    return _config_center_client


def _try_refresh_config_client(client: any) -> None:
    """调用 SDK 的 reload_cache / refresh 以拉取远端最新配置。"""
    for method_name in ("reload_cache", "refresh", "reload", "reload_configs"):
        method = getattr(client, method_name, None)
        if callable(method):
            try:
                method()
                return
            except Exception as e:
                logger.debug("Config center %s() failed: %s", method_name, e)
    return


def get_config_value(key: str, default: any = None) -> any:
    client = _get_config_center_client()
    if not client:
        # Fallback to environment variable
        return os.getenv(key, default)

    try:
        if key in _FORCE_REFRESH_KEYS:
            _try_refresh_config_client(client)

        # First check if the key exists in configs to avoid SDK ERROR logs
        configs = client.get_configs()
        if not configs:
            pass
        elif key in configs:
            value = configs[key]
            if value is not None:
                return value
        else:
            # 大小写不敏感查找，兼容远端 key 与本地定义不一致
            key_lower = key.lower()
            for k, v in configs.items():
                if k is not None and k.lower() == key_lower and v is not None:
                    return v
    except Exception as e:
        logger.debug(f"Failed to get config '{key}' from Config Center: {e}")

    # Fallback to environment variable
    env_value = os.getenv(key)
    if env_value is not None:
        return env_value

    return default


def _convert_config_value(value: any, config_def) -> any:
    if not config_def:
        return str(value) if value is not None else None

    try:
        if config_def.config_type == bool:
            if isinstance(value, str):
                return value.lower() in ("true", "1", "yes", "on")
            return bool(value)
        elif config_def.config_type == int:
            return int(value)
        elif config_def.config_type == float:
            return float(value)
        else:
            return str(value)
    except (ValueError, TypeError) as e:
        logger.warning(
            f"Failed to convert config '{config_def.key}' value '{value}' to {config_def.config_type.__name__}: {e}. "
            f"Using string value."
        )
        return str(value)


def get_config_value_typed(key: str, default: any = None) -> any:
    from atticus.infra.config_definitions import get_config_definition

    # Get raw value from Config Center
    raw_value = get_config_value(key, default)

    if raw_value is None:
        return default

    # Get type definition and convert
    key_lower = key.lower()
    config_def = get_config_definition(key_lower)
    converted_value = _convert_config_value(raw_value, config_def)

    return converted_value if converted_value is not None else default


def validate_config_center_configs() -> list[str]:
    from atticus.infra.config_definitions import ALL_CONFIG_DEFINITIONS

    client = _get_config_center_client()
    if not client:
        return []  # Config Center not enabled, skip validation

    errors = []

    try:
        configs = client.get_configs()
        if not configs:
            return []  # No configs loaded, skip validation

        config_keys = {key.lower() for key in configs.keys()}

        # Check required configurations
        for key, config_def in ALL_CONFIG_DEFINITIONS.items():
            if config_def.required and key not in config_keys:
                errors.append(f"Required configuration '{key}' is missing from Config Center")

        # Check for unknown configuration keys
        for config_key in config_keys:
            if config_key not in ALL_CONFIG_DEFINITIONS:
                errors.append(
                    f"Unknown configuration key '{config_key}' in Config Center (not defined in config_definitions.py)"
                )

        if errors:
            logger.warning(f"Config Center validation found {len(errors)} issue(s)")
            for error in errors:
                logger.warning(f"  - {error}")

    except Exception as e:
        logger.warning(f"Failed to validate Config Center configurations: {e}")

    return errors


def print_config_center_configs():
    from atticus.infra.config_definitions import get_config_definition

    client = _get_config_center_client()
    if not client:
        logger.info("   Config Center: not enabled")
        return

    try:
        configs = client.get_configs()
        if not configs:
            logger.info("   Config Center: enabled but no configurations found")
            return

        logger.info(f"   Config Center: loaded {len(configs)} configurations")
        logger.info("   Config Center configurations:")

        for key, value in sorted(configs.items()):
            # Get config definition for description
            config_def = get_config_definition(key)

            # Format output with description if available
            if config_def:
                desc = f"  # {config_def.description}"
            else:
                desc = ""

            logger.info(f"      {key} = {value}{desc}")

    except Exception as e:
        logger.warning(f"   Config Center: failed to print configurations: {e}")


class DynamicSettings:
    def __getattr__(self, name: str) -> any:
        from atticus.infra.config_definitions import get_config_definition

        # Try to get from Config Center first
        value = get_config_value_typed(name)

        if value is not None:
            return value

        # Fallback to default value from config_definitions.py
        config_def = get_config_definition(name)
        if config_def and config_def.default_value is not None:
            return config_def.default_value

        return None

    def __getitem__(self, key: str) -> any:
        """Support dictionary-like access: dynamic_settings['key']"""
        return getattr(self, key)

    def get(self, key: str, default: any = None) -> any:
        """Get configuration value with default.

        Args:
            key: Configuration key
            default: Default value if not found

        Returns:
            Configuration value or default
        """
        value = get_config_value_typed(key)
        if value is not None:
            return value

        # Fallback to default value from config_definitions.py
        from atticus.infra.config_definitions import get_config_definition

        config_def = get_config_definition(key)
        if config_def and config_def.default_value is not None:
            return config_def.default_value

        return default


# Dynamic settings (always fetches latest from Config Center)
dynamic_settings = DynamicSettings()
