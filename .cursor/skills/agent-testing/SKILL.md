---
name: agent-testing
description: Run and test the Atticus multi-agent system locally. Covers environment setup, starting services, executing tests, calling APIs, inspecting MongoDB/Langfuse data. Use when asked to test agents, run the server, debug agent behavior, write integration tests, or verify agent tool calls.
---

# Agent Testing

## Prerequisites Checklist

Before testing, verify these are running/configured:

```
- [ ] Docker running (`docker info`)
- [ ] Infra up (`make infra-up` → MongoDB :27017, Redis :6379)
- [ ] .env exists (copy from .env.example if not)
- [ ] ANTHROPIC_API_KEY set in .env (required for LLM calls)
- [ ] uv installed (`uv --version`)
```

## Quick Start

**Always start with `make dev-local`** — this brings up the full stack (infra + backend + frontend) in one command.

```bash
make dev-local
```

Once running, present these URLs to the user so they can verify from a UX perspective:

| Service | URL | Purpose |
|---------|-----|---------|
| Frontend | http://localhost:8888 | Atticus web UI (umi/max dev server) |
| Backend API | http://localhost:8000 | FastAPI backend |
| Health check | http://localhost:8000/health | Verify backend is alive |
| API docs | http://localhost:8000/docs | Swagger UI |

After startup, always verify:
```bash
curl http://localhost:8000/health
# → {"status":"healthy","service":"atticus"}
```

Then tell the user: "Backend and frontend are running. Open http://localhost:8888 to check the UI."

## Authentication

All chat / agent APIs require SSO authentication via Cookie header.

| Env | Cookie Name | `.env` key |
|-----|-------------|------------|
| Test (default) | `YQG_UNITE_TOKEN_TEST` | `auth_token_cookie_name=YQG_UNITE_TOKEN_TEST` |
| Prod | `YQG_UNITE_TOKEN_PROD` | `auth_token_cookie_name=YQG_UNITE_TOKEN_PROD` |

**Test-env SSO token:**
```
847247A81546799B9BA7FE5780F4CEA18069D4314F965E4859E78880D237B5EDB5E5E8F4107D3697-00276-01
```

**Prod-env SSO token:**
```
61ED6B5D210301BF798703BAD7FFB4D6283A618D2AD970C0F2873F03ED4BEF808672F0560F1DC495-00059-01
```

Usage example (test env, default):
```bash
curl -X POST http://localhost:8000/atticus/chat/open-send \
  -H "Content-Type: application/json" \
  -b "YQG_UNITE_TOKEN_TEST=847247A81546799B9BA7FE5780F4CEA18069D4314F965E4859E78880D237B5EDB5E5E8F4107D3697-00276-01" \
  -d '{"question": "你好"}'
```

The token is validated against `chidori_api_base_url` (default: `https://chidori-admin-test.yangqianguan.com`).

**If a token returns 401 or "认证失败", it has expired. Stop and ask the user to provide a fresh token. Do not attempt to bypass or work around authentication.**

**When is PROD token needed?**

The PROD token is ONLY needed for routes that proxy to `alert_api_base_url` (rhino alert-admin backend). These are **management/UI endpoints**, not agent analysis tools:

| Route | Purpose | Needs PROD token |
|-------|---------|-----------------|
| `/atticus/alert-analysis/groups` | List alert groups (dropdown) | Yes |
| `/atticus/alert-analysis/employees` | List notify persons | Yes |
| `/atticus/alert-analysis/tickets` | Query alert tickets list | Yes |
| `/atticus/alert-analysis/ticket/detail` | Ticket detail | Yes |
| `/atticus/alert-analysis/ticket/process` | Process ticket | Yes |
| `/atticus/alert-analysis/ticket/resolve` | Resolve ticket | Yes |
| `/atticus/dashboard/alert-stats` | Dashboard alert statistics | Yes |
| `/atticus/dashboard/alert-filter-options` | Dashboard filter options | Yes |
| `/atticus/inspection/tasks` (create/update) | Resolve notify_persons to emails | Yes |

**Agent analysis itself does NOT need PROD token.** Once you have a ticket/alert to analyze, the agent uses APM/SLS/AppCenter tools which authenticate independently.

Pass PROD token via `X-Prod-Admin-Cookie` header (overrides regular cookie):

```bash
# List available alert tickets (needs PROD token)
curl "http://localhost:8000/atticus/alert-analysis/tickets?pageSize=5" \
  -H "X-Prod-Admin-Cookie: YQG_UNITE_TOKEN_PROD=61ED6B5D210301BF798703BAD7FFB4D6283A618D2AD970C0F2873F03ED4BEF808672F0560F1DC495-00059-01" \
  -b "YQG_UNITE_TOKEN_TEST=847247A81546799B9BA7FE5780F4CEA18069D4314F965E4859E78880D237B5EDB5E5E8F4107D3697-00276-01"

# Trigger alert analysis on a specific ticket (no PROD token needed)
curl -X POST http://localhost:8000/atticus/agent/default/run \
  -H "Content-Type: application/json" \
  -d '{"query": "分析告警工单 TICKET_ID 的根因"}'
```

**Tools that do NOT need PROD token** (work out of the box):
- SLS log search — uses Aliyun credentials (`sls_region_config`)
- Rhino APM (`apm_overview`, `apm_golden_metrics`, etc.) — no auth, internal network
- AppCenter (app region resolution) — no auth, internal network
- Agent chat/run endpoints — only need test SSO cookie for user identity

## Environment Configuration

The `.env` file is required for local mode. Critical variables:

| Variable | Required | Purpose |
|----------|----------|---------|
| `mongodb_url` | Yes | Default: `mongodb://localhost:27017` |
| `mongodb_database` | Yes | Default: `atticus` |
| `redis_url` | Yes | Default: `redis://:myredissecret@localhost:6379/0` |
| `llm_config` | Yes | Primary LLM config JSON (fallback when agent-specific config is absent) |
| `agent_llm_config` | Yes | Per-agent LLM config; `"default"` key used by chat agents |
| `llm_model_config` | Yes | Model pool: model-name → LLM config (used by `chat_model_routing` and `/send` `model` param) |
| `chat_model_routing` | Optional | JSON mapping source → model key in `llm_model_config`, e.g. `{"open_chat":"doubao-seed-2-pro"}` |
| `chidori_api_base_url` | Yes | SSO validation endpoint; default: `https://chidori-admin-test.yangqianguan.com` |
| `auth_token_cookie_name` | Yes | SSO cookie name; default: `YQG_UNITE_TOKEN_TEST` |
| `langfuse_enabled` | Optional | Set `true` to trace LLM calls |
| `langfuse_public_key` | If langfuse | Langfuse project public key |
| `langfuse_secret_key` | If langfuse | Langfuse project secret key |
| `langfuse_host` | If langfuse | Langfuse server URL |

### LLM Configuration Notes

The `.env` ships with `llm_config` and `agent_llm_config` pointing to a proxy with **placeholder API keys** (`your-proxy-api-key`). These will cause Anthropic calls to fail with retries. Two ways to fix:

1. **Replace placeholder keys** in `llm_config` / `agent_llm_config` with real proxy keys.
2. **Add `agent_model_routing`** to route all agents to `llm_model_config` entries (which have real keys):
   ```
   agent_model_routing={"default":"sonnet-4.6","default-opus":"opus-4.6","explore-subagent":"haiku-4.5"}
   ```
3. **Route specific chat sources** via `chat_model_routing` (optional, for per-source model override):
   ```
   chat_model_routing={"open_chat":"sonnet-4.6"}
   ```

LLM lookup order: `chat_model_routing[source]` → `agent_model_routing[agent_name]` → `agent_model_routing.default` → `agent_llm_config[agent_name]` → `agent_llm_config.default` → `llm_config`.

For **backend-only unit testing**, `make test-unit` does not need any LLM key — all LLM calls are mocked.

## Testing Inspection Tasks

Inspection tasks are the scheduled patrol jobs that verify system consistency (e.g. VS config audits).

```bash
# Trigger an inspection task manually (runs locally, no yjob needed)
curl -X POST http://localhost:8000/atticus/inspection/tasks/{TASK_ID}/trigger \
  -b "YQG_UNITE_TOKEN_TEST=847247A81546799B9BA7FE5780F4CEA18069D4314F965E4859E78880D237B5EDB5E5E8F4107D3697-00276-01"

# Example: trigger the "xx" VS consistency check (eu region)
curl -X POST http://localhost:8000/atticus/inspection/tasks/6a05a01cb750a5003d63c0a6/trigger \
  -b "YQG_UNITE_TOKEN_TEST=847247A81546799B9BA7FE5780F4CEA18069D4314F965E4859E78880D237B5EDB5E5E8F4107D3697-00276-01"
```

Inspection tasks run asynchronously. Monitor progress:
- Logs: `grep TRACE_ID /Users/fubiqi/code/atticus/application.log | grep -v "config.*Local"`
- MongoDB: `db.request_logs.findOne({trace_id: "TRACE_ID"}, {answer: 1})`
- Result: `GET /atticus/inspection/history/{trace_id}`

### YJob (remote dependency — not needed for testing)

YJob is the remote cron scheduler for production. Locally it logs startup errors (`Required env vars not set`, `findScheduler failed`) — these are harmless and only matter if you edit inspection task cron/burst config via the API. For testing, just use `/trigger` to run tasks directly.

## Infrastructure

Docker Compose file: `.devcontainer/docker-compose.yml`

```bash
make infra-up       # Start MongoDB + Redis
make infra-down     # Stop all
make infra-status   # Show running containers
```

MongoDB: `mongodb://localhost:27017` (no auth, database: `atticus`)
Redis: `redis://:myredissecret@localhost:6379/0`

## Running Tests

```bash
make test            # All tests
make test-unit       # Unit tests only (fast, no infra needed)
make test-api        # API route tests
make test-tools      # Tool tests
make test-agents     # Agent tests
make test-infra      # Infrastructure tests
make test-code-exec  # code_exec sandbox tests
make verify-quick    # import-check + unit tests
```

Test configuration:
- Framework: pytest with `asyncio_mode = "auto"`
- Use `@pytest.mark.asyncio` on async tests (auto mode handles it)
- Use `@pytest.mark.parametrize` for similar test cases
- Fixtures in `tests/conftest.py`: `mock_runtime`, `mock_http_client`, `fixed_now`

## API Endpoints for Testing

Base URL: `http://localhost:8000`

### Core Agent APIs

| Method | Path | Purpose |
|--------|------|---------|
| POST | `/atticus/agent/{agent_name}/run` | Run agent (async, non-streaming) |
| POST | `/atticus/chat/open-send` | Open chat (streaming via SSE) |
| POST | `/atticus/chat/open-send-mcp` | Open chat (sync, for MCP) |
| GET | `/atticus/chat/session/pendingTrace?traceId=X` | Poll agent run result |
| GET | `/atticus/chat/session/detail?sessionId=X` | Full conversation |

### Chat Example (with auth)

```bash
# 1. Send open-chat request (returns traceId)
curl -X POST http://localhost:8000/atticus/chat/open-send \
  -H "Content-Type: application/json" \
  -b "YQG_UNITE_TOKEN_TEST=847247A81546799B9BA7FE5780F4CEA18069D4314F965E4859E78880D237B5EDB5E5E8F4107D3697-00276-01" \
  -d '{"question": "你好"}'

# 2. Poll result (replace TRACE_ID); wait ~15-30s for LLM
curl "http://localhost:8000/atticus/chat/session/pendingTrace?traceId=TRACE_ID" \
  -b "YQG_UNITE_TOKEN_TEST=847247A81546799B9BA7FE5780F4CEA18069D4314F965E4859E78880D237B5EDB5E5E8F4107D3697-00276-01"
# → answered: true when done

# 3. Agent run (no auth needed for this endpoint)
curl -X POST http://localhost:8000/atticus/agent/default/run \
  -H "Content-Type: application/json" \
  -d '{"query": "使用 code_exec 工具计算 1+1"}'
```

### Management APIs

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/health` | Health check |
| GET | `/atticus/internal/pool-stats` | LLM task pool stats |
| GET | `/atticus/agent/config/list` | List agent configs |
| POST | `/atticus/agent/config/save` | Create/update agent config |
| POST | `/atticus/inspection/task/run` | Trigger inspection task |
| GET | `/atticus/reports/list` | List generated reports |

## Inspecting Data

### MongoDB (via MCP or mongosh)

```bash
# Collections in atticus database:
# - request_logs: all agent request/response logs
# - agent_checkpoints: LangGraph state snapshots
# - checkpoint_writes: checkpoint write operations
# - agent_config: agent configurations
# - inspection_tasks: scheduled inspection tasks
# - reports: generated reports
# - tool_audit_logs: tool call audit trail

# Example: recent requests
docker exec devcontainer-mongodb-1 mongosh --quiet atticus --eval \
  'db.request_logs.find({},{query:1,agent_name:1,timestamp:1}).sort({timestamp:-1}).limit(5).forEach(printjson)'

# Example: agent configs
docker exec devcontainer-mongodb-1 mongosh --quiet atticus --eval \
  'db.agent_config.find({is_deleted:{$ne:true}}).forEach(printjson)'
```

With MongoDB MCP plugin configured (`MDB_MCP_CONNECTION_STRING=mongodb://localhost:27017/atticus`), you can query directly in conversation.

### Langfuse (via plugin)

When `langfuse_enabled=true`, all LLM calls are traced. Use the Langfuse plugin to:
- List recent traces: filter by session_id or trace_id from request_logs
- Inspect token usage, latency, tool calls per trace
- Review prompt/completion pairs for debugging

## Troubleshooting

| Problem | Fix |
|---------|-----|
| `Connection refused :27017` | `make infra-up` |
| `Connection refused :6379` | `make infra-up` |
| `ModuleNotFoundError` | `uv sync` to install deps |
| LLM calls hang / retry forever | `llm_config` or `agent_llm_config` has placeholder API key; see LLM Configuration Notes above |
| YJob errors on startup | Expected locally — yjob scheduler is a remote dependency, harmless |
| Inspection takes very long | VS consistency checks can make 100+ MCP calls; check if agent is using `batch_mcp_call` |
| 401 / auth errors on chat API | Pass SSO cookie via `-b "YQG_UNITE_TOKEN_TEST=<token>"`; see Authentication section |
| Import errors | `make import-check` to diagnose |
| Server won't start | Check `/tmp/atticus.log` |
| Tests fail on async | Ensure `pytest-asyncio` installed, `asyncio_mode = "auto"` in pyproject.toml |

## Project Structure Reference

```
src/atticus/
├── main.py              # FastAPI app, router registration, lifespan
├── api/                 # All HTTP endpoints
│   ├── routes.py        # /health, /pool-stats, /user/me
│   ├── agent/           # /atticus/agent/* (run, config)
│   ├── chat/            # /atticus/chat/* (stream, open-chat, history)
│   ├── inspection/      # /atticus/inspection/* (scheduled tasks)
│   ├── alert_analysis/  # /atticus/alert-analysis/*
│   ├── dashboard/       # /atticus/dashboard/*
│   └── reports/         # /atticus/reports/*
├── agents/              # Agent definitions, orchestration, routing
├── tools/               # Tool implementations (code_exec, apm, feishu, etc.)
├── infra/               # Database, config, auth, observability
├── services/            # Business logic layer
├── models/              # Pydantic schemas
└── mcp_server/          # MCP server for code_exec
```
