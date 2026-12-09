# Atticus Project Guidelines

## HTTP Client Patterns

### Use dedicated client classes for external APIs

Before implementing HTTP calls to external services, check if a preset client exists or should be created. Follow the `PhabricatorClient` / `AlertApiClient` pattern:

```
src/atticus/tools/{service_name}/
├── __init__.py
├── client.py    # Dedicated client class
└── tools.py     # LangChain tools using the client
```

**Client class features:**
- Connection pooling via shared `httpx.AsyncClient`
- Retry with exponential backoff (`@with_retry` decorator)
- TTL-based caching for rarely-changing data
- Singleton factory (`get_{service}_client()`)

```python
# Bad - new client per request, no retry, no pooling
async def fetch_data():
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.get(url)
        return resp.json()

# Good - use preset client with pooling and retry
client = get_alert_client()
data = await client.fetch_data()
```

**When to create a new client:**
- 3+ functions calling the same external API
- Need retry logic for transient failures
- Data suitable for caching (e.g., config, user lists)

**Reference implementations:**
- `src/atticus/tools/phabricator/client.py`
- `src/atticus/tools/alert_api/client.py`

## Testing Conventions

### Use pytest.mark.parametrize for similar test cases

When testing multiple inputs of the same type (e.g., blocked modules, allowed modules, dangerous builtins), use `@pytest.mark.parametrize` instead of writing separate test functions:

```python
# Bad - repetitive
def test_blocks_os():
    assert not validate("import os").valid

def test_blocks_subprocess():
    assert not validate("import subprocess").valid

def test_blocks_sys():
    assert not validate("import sys").valid

# Good - parametrized
@pytest.mark.parametrize("module,code", [
    ("os", "import os"),
    ("subprocess", "import subprocess"),
    ("sys", "import sys"),
])
def test_blocks_dangerous_module(module, code):
    result = validate(code)
    assert not result.valid
    assert "not allowed" in result.error
```

Benefits:
- Reduces code duplication
- Better test output (shows which parameter failed)
- Easier to add new test cases

### Avoid testing internal functions directly

Do not write tests that directly call functions prefixed with `_` (private/internal). Instead, test through the public API that uses them.

```python
# Bad - testing internal function directly
def test_normalize_transport_stdio():
    assert _normalize_transport("stdio") == "stdio"

# Good - test through public API that uses the internal function
def test_build_mcp_client_config_stdio():
    mock_server = MagicMock()
    mock_server.type = "stdio"
    configs = _build_mcp_client_config([mock_server])
    assert configs["server"]["transport"] == "stdio"
```

If an internal function truly needs direct testing, consider making it public (remove the `_` prefix).

## Feature Planning

### Sync superpowers artifacts to specs/

When using superpowers skills (`superpowers:writing-plans`, `superpowers:brainstorming`, etc.), files are created in `docs/superpowers/`. **Copy these to `specs/` for git tracking:**

```bash
# After superpowers skill generates files in docs/superpowers/
cp docs/superpowers/plans/2026-04-01-feature-name.md specs/feature-name/plan.md
cp docs/superpowers/specs/2026-04-01-feature-name.md specs/feature-name/spec.md
```

**Target structure:**
```
specs/
├── .active                    # Current working feature
├── feature-name/
│   ├── plan.md               # From docs/superpowers/plans/
│   └── spec.md               # From docs/superpowers/specs/
└── another-feature/
    └── plan.md
```

**Why sync:**
- `docs/superpowers/` is ephemeral and may be gitignored
- `specs/` is tracked and serves as feature documentation
- Consistent location for both `/sdd-*` skills and superpowers skills
