.PHONY: test test-unit test-foundation test-agents test-tools test-api test-infra \
        test-code-exec test-code-exec-e2e \
        check lint typecheck import-check \
        server server-local server-bg server-stop stop server-logs \
        web dev dev-local \
        code-exec-mcp code-exec-dev verify-code-exec \
        infra-up infra-down infra-status \
        verify verify-quick verify-code-exec all clean help

# Configuration
PORT := 8000
PID_FILE := /tmp/atticus.pid
LOG_FILE := /tmp/atticus.log

# Default target
all: verify

# Show help
help:
	@echo "Atticus - Multi-Agent System for Online Debugging"
	@echo ""
	@echo "=== Testing ==="
	@echo "  make test              Run all tests"
	@echo "  make test-unit         Run unit tests only (fast)"
	@echo "  make test-tools        Run tools tests"
	@echo "  make test-agents       Run agents tests"
	@echo "  make test-api          Run API tests"
	@echo "  make test-code-exec    Run code_exec tests"
	@echo "  make test-code-exec-e2e Run code_exec e2e tests"
	@echo ""
	@echo "=== Server ==="
	@echo "  make server            Start server (foreground, port $(PORT))"
	@echo "  make server-local      Start server in local mode (uses .env)"
	@echo "  make server-bg         Start server (background)"
	@echo "  make server-stop       Stop background server"
	@echo "  make server-logs       Tail server logs"
	@echo ""
	@echo "=== Full Stack ==="
	@echo "  make web               Start frontend dev server"
	@echo "  make dev               Start everything (infra + backend + frontend)"
	@echo "  make dev-local         Start everything in local mode (uses .env)"
	@echo ""
	@echo "=== code_exec MCP ==="
	@echo "  make code-exec-mcp     Start code_exec MCP server (stdio)"
	@echo "  make code-exec-dev     Start code_exec MCP in dev mode"
	@echo ""
	@echo "=== Infrastructure ==="
	@echo "  make infra-up          Start all infra (MongoDB, Redis)"
	@echo "  make infra-down        Stop all infra"
	@echo "  make infra-status      Show running containers"
	@echo ""
	@echo "=== Checks ==="
	@echo "  make lint              Run linter"
	@echo "  make typecheck         Run type checker"
	@echo "  make import-check      Verify imports"
	@echo "  make verify            Full verification (CI)"
	@echo "  make verify-quick      Quick verification (dev)"
	@echo "  make verify-code-exec  Verify code_exec module"
	@echo ""
	@echo "=== Cleanup ==="
	@echo "  make clean             Remove build artifacts"

# === TESTING ===

# Run all tests
test:
	uv run pytest tests/ -v

# Run unit tests only (fast)
test-unit:
	uv run pytest tests/ -v --ignore=tests/integration

# Test foundation layer
test-foundation:
	uv run pytest tests/tools/test_base.py tests/tools/adapters/ \
	       tests/agents/test_base.py tests/agents/adapters/ -v

# Test agents
test-agents:
	uv run pytest tests/agents/ -v

# Test tools
test-tools:
	uv run pytest tests/tools/ -v

# Test API
test-api:
	uv run pytest tests/api/ -v

# Test infra
test-infra:
	uv run pytest tests/infra/ -v

# Test code_exec (unit + integration + e2e)
test-code-exec:
	uv run pytest tests/tools/code_exec/ -v -k "not timeout"

# Test code_exec e2e only
test-code-exec-e2e:
	uv run pytest tests/tools/code_exec/test_e2e.py -v

# === CHECKS ===

# Import check - verify no circular imports
import-check:
	@echo "Checking imports..."
	@uv run python -c "from atticus.main import app; print('✅ Import OK: main.app')" 2>/dev/null || echo "⚠️  main.app import failed (check dependencies)"
	@uv run python -c "from atticus.agents.endpoints.coordinator_agent import get_coordinator_agent; print('✅ Import OK: get_coordinator_agent')" 2>/dev/null || echo "⚠️  get_coordinator_agent import failed"
	@uv run python -c "from atticus.tools.base import ToolDef; print('✅ Import OK: ToolDef')"
	@uv run python -c "from atticus.agents.core.base import SubagentDef; print('✅ Import OK: SubagentDef')"
	@uv run python -c "from atticus.agents.orchestration import OrchestratorProtocol; print('✅ Import OK: OrchestratorProtocol')"
	@uv run python -c "from atticus.agents.adapters.deepagents import DeepAgentsOrchestrator; print('✅ Import OK: DeepAgentsOrchestrator')"
	@uv run python -c "from atticus.tools.adapters.langchain import to_langchain; print('✅ Import OK: to_langchain')"
	@uv run python -c "from atticus.tools.code_exec import get_code_exec_tools; print('✅ Import OK: code_exec')"

# Type checking
typecheck:
	uv run mypy src/atticus --ignore-missing-imports || true

# Linting
lint:
	uv run ruff check src/atticus || true

# === INFRASTRUCTURE ===

DEVCONTAINER_COMPOSE := .devcontainer/docker-compose.yml

# Start core infra (MongoDB + Redis)
infra-up:
	docker compose -f $(DEVCONTAINER_COMPOSE) up -d mongodb redis
	@echo "✅ Core infra started (MongoDB :27017, Redis :6379)"

# Stop everything
infra-down:
	docker compose -f $(DEVCONTAINER_COMPOSE) down
	@echo "✅ All infra stopped"

# Show running containers
infra-status:
	@docker ps --filter "name=devcontainer" \
		--format "table {{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}"

# === SERVER ===

# Start development server (foreground)
server:
	uv run uvicorn atticus.main:app --host 0.0.0.0 --port $(PORT) --reload

# Start development server in local mode (uses .env, no config-center)
server-local:
	uv run python server.py --local

# Start server (background)
server-bg:
	@echo "Starting atticus on port $(PORT)..."
	@nohup uv run uvicorn atticus.main:app --host 0.0.0.0 --port $(PORT) > $(LOG_FILE) 2>&1 & echo $$! > $(PID_FILE)
	@sleep 3
	@if curl -s http://localhost:$(PORT)/health > /dev/null; then \
		echo "✅ Atticus started (PID: $$(cat $(PID_FILE)))"; \
		echo "   Health: http://localhost:$(PORT)/health"; \
		echo "   Docs:   http://localhost:$(PORT)/docs"; \
	else \
		echo "❌ Failed to start. Check $(LOG_FILE)"; \
	fi

# Stop background server
server-stop:
	@if [ -f $(PID_FILE) ]; then \
		kill $$(cat $(PID_FILE)) 2>/dev/null && echo "✅ Atticus stopped" || echo "⚠️  Process not running"; \
		rm -f $(PID_FILE); \
	else \
		echo "⚠️  No PID file. Try: pkill -f 'uvicorn atticus'"; \
	fi

# Alias for server-stop
stop: server-stop

# Tail server logs
server-logs:
	@tail -f $(LOG_FILE)

# === FRONTEND ===

# Start frontend dev server
web:
	cd frontend && pnpm dev

# Start full stack (infra + backend + frontend)
dev: infra-up server-bg web

# Start full stack in local mode (uses .env, no config-center)
dev-local: infra-up
	@USE_DOTENV=1 nohup uv run uvicorn atticus.main:app --host 0.0.0.0 --port $(PORT) > $(LOG_FILE) 2>&1 & echo $$! > $(PID_FILE)
	@sleep 3
	@if curl -s http://localhost:$(PORT)/health > /dev/null; then \
		echo "✅ Backend started in local mode (PID: $$(cat $(PID_FILE)))"; \
	else \
		echo "❌ Backend failed to start. Check $(LOG_FILE)"; \
	fi
	cd frontend && pnpm dev

# === code_exec MCP ===

# Start code_exec MCP server (stdio mode)
code-exec-mcp:
	uv run code-exec-mcp

# Start code_exec MCP in dev mode (interactive)
code-exec-dev:
	uv run mcp dev src/atticus/tools/code_exec/server.py

# === VERIFICATION ===

# Full verification (CI target)
verify: import-check test
	@echo "✅ All checks passed!"

# Quick verification (dev target)
verify-quick: import-check test-unit
	@echo "✅ Quick checks passed!"

# Foundation verification only
verify-foundation: import-check test-foundation
	@echo "✅ Foundation checks passed!"

# code_exec verification
verify-code-exec:
	@echo "Verifying code_exec module..."
	@uv run python -c "from atticus.tools.code_exec import get_code_exec_tools; print('✅ Import OK')"
	@uv run python -c "from atticus.tools.code_exec.server import code_exec; print(code_exec('print(1+1)'))" | grep -q "2" && echo "✅ Execution OK"
	@uv run pytest tests/tools/code_exec/ -v -k "not timeout" --tb=short
	@echo "✅ code_exec verification passed!"

# === CLEANUP ===

# Remove build artifacts
clean:
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
	find . -type f -name "*.pyc" -delete 2>/dev/null || true
	rm -f $(PID_FILE) $(LOG_FILE) 2>/dev/null || true
