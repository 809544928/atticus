# Atticus Codex Instructions

## Project Context

- Atticus is a multi-agent debugging and analysis system with a Python backend and Vue frontend.
- Local development assumes MongoDB and Redis are started via `make infra-up`.
- The local MongoDB service is expected on `localhost:27017`.

## MCP Usage

- Prefer the `mongodb` MCP when you need to inspect local data, collections, or document shape for Atticus.
- Treat the `mongodb` MCP as the source of truth for runtime data before guessing schemas from code.
- Prefer the `langfuse` MCP or Langfuse skill when working on prompts, prompt management, Langfuse-driven eval flows, or trace analysis.
- Prefer the `langfuse-docs` MCP or Langfuse docs/skill when you need current Langfuse documentation.

## Local Environment

- Read runtime configuration from `.env` when verifying Atticus-specific behavior.
- For MongoDB-backed features, assume `mongodb_url` and `mongodb_database` in `.env` are authoritative for this workspace.
- For Langfuse-backed features, assume `langfuse_host`, `langfuse_public_key`, and `langfuse_secret_key` in `.env` are authoritative for this workspace.
- Do not print secrets from `.env` in responses.

## Development Workflow

- Use `make infra-up` to start MongoDB and Redis if local infrastructure is needed.
- Use `make server-local` for backend development against `.env`.
- Use `make dev-local` for full local stack startup.
- Use `make verify-quick` for fast validation when a full test run is unnecessary.

## Codebase Conventions

- Before implementing HTTP calls to external services, check whether a dedicated client class should be used following existing `client.py` patterns in `src/atticus/tools/`.
- Prefer parametrized pytest cases for repeated test patterns.
- Avoid writing tests that directly target private helper functions when a public API path exists.

## Planning Artifacts

- When project planning produces long-lived design artifacts, keep them under `specs/` so they remain tracked with the repository.
