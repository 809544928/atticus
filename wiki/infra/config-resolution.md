---
type: tech-doc
summary: 动态配置三级回退(Config Center→env→代码默认值)、USE_DOTENV 本地模式、_FORCE_REFRESH_KEYS 强制刷新与代价、启动期 config_definitions 校验
sources:
- src/atticus/infra/config.py#DynamicSettings
- src/atticus/infra/config.py#get_config_value()
- src/atticus/infra/config.py#_FORCE_REFRESH_KEYS
- src/atticus/infra/config.py#validate_config_center_configs()
links: []
hash: e16eef09c0828467db4101479ff0923db7bf5b59542f10dc1fd72a394ea373e4
---
运行期配置如何解析。所有动态配置都通过 `dynamic_settings`（`DynamicSettings` 单例）读取，背后是 Config Center + 环境变量 + 代码内默认值的三级回退。改配置读取行为前需要理解这条链路，否则容易踩"改了 Config Center 但代码没及时拿到"或"本地跑不起来"的坑。

## 三级回退链

`dynamic_settings.<key>` 触发 `__getattr__` → `get_config_value_typed`：

1. Config Center（SDK 客户端）：先精确查 key，再做大小写不敏感查找（兼容远端 key 与本地定义不一致）。
2. 环境变量：Config Center 未配置或未命中时回落到 `os.getenv`。
3. 代码默认值：仍为空时取 `config_definitions.py` 里该 key 的 `default_value`。

返回值会按 `config_definitions.py` 的类型定义转换（bool / int / float / str）；转换失败时记 warning 并退回字符串值，不抛错。

## 本地模式绕过 Config Center

`USE_DOTENV=1`（或 `--local`）时跳过 Config Center 初始化，只从 `.env` + 环境变量读。这是本地/测试环境零依赖 Config Center 的开关。

## 缓存与强制刷新

SDK 的 `LongPollingClient` 每 30 秒自动 `reload_cache`，绝大多数 key 够用。少数对时效性敏感的 key 列在 `_FORCE_REFRESH_KEYS`（如各类 `*_model_routing`、`llm_*` 模型配置、`langfuse_admin_session_token`、各类 viewers/editors 名单）——读取这些 key 时会先强制 `reload_cache` 再取值，不等轮询。

修改风险：往 `_FORCE_REFRESH_KEYS` 加 key 会让每次读取都触发一次远端刷新，频繁读的 key 不要加进去。

## 启动校验

`validate_config_center_configs` 在启动时对照 `ALL_CONFIG_DEFINITIONS`：缺失的 `required` key 和 Config Center 里存在但未在 `config_definitions.py` 定义的未知 key 都会被报为 issue（warning，不阻断启动）。新增配置 key 应同步在 `config_definitions.py` 登记，否则会被判为 unknown。
