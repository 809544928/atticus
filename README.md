# Atticus

Multi-Agent System for Online Debugging and Analysis.

## Tech Stack

| Layer | Technology |
|-------|-----------|
| Backend | Python 3.11+, FastAPI, LangChain, LangGraph |
| Frontend | Vue 3, Ant Design Vue, @yqg/max |
| LLM Providers | Azure OpenAI, Anthropic (Claude) |
| Observability | Langfuse |
| Storage | MongoDB, Redis |
| Package Manager | uv (backend), pnpm (frontend) |

## Project Structure

```
src/atticus/
├── agents/          # Agent definitions, orchestration, prompt templates
├── api/             # FastAPI route handlers (chat, inspection, alert, etc.)
├── business/        # Business-specific agent configs
├── infra/           # Config, observability, settings
├── models/          # Data models
├── services/        # Business logic services
├── tools/           # Tool integrations (SLS, GitLab, Grafana, Feishu, etc.)
└── main.py          # Application entry point
frontend/            # Vue 3 admin UI
tests/               # Unit and integration tests
specs/               # SDD workspace (specs, notes)
```

## Quick Start

### Prerequisites

- Python 3.11+
- [uv](https://docs.astral.sh/uv/)
- Node.js 18+ & pnpm
- Docker (for MongoDB & Redis)

### Setup

```bash
# Install backend dependencies
uv sync

# Install frontend dependencies
cd frontend && pnpm install && cd ..

# Copy env config
cp .env.example .env
# Edit .env with your API keys and credentials

# Start infrastructure (MongoDB + Redis)
make infra-up

# Start backend server (uses .env)
make server-local

# Start frontend dev server (separate terminal)
make web
```

### Full Stack (one command)

```bash
make dev-local    # Starts infra + backend + frontend
```

### Common Commands

```bash
make help           # Show all available targets
make test           # Run all tests
make test-unit      # Run unit tests only
make lint           # Run linter
make verify-quick   # Quick verification (imports + unit tests)
make infra-status   # Show running containers
make stop           # Stop background server
```

See `make help` for the full list.
