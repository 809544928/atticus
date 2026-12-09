# Changelog

All notable changes to this project will be documented in this file.

## [Unreleased]

- [atticus] rework external skill validation: slim sync path to schema/size, move script / prompt-injection / MCP-contract checks to single-turn async LLM judge per (agent, skill), fail-closed loader filter, agent_config save triggers diff-aware reverify, Pod startup + 300s periodic scan picks up stuck `verifying` items (2026-05-26)
- `200e905` - [atticus] add unified thinking_effort config for LLM reasoning control (2026-04-16, D600336)
- `8061a88` - [atticus] fix AlertApiClient params to match latest yqg_alert API (2026-04-02, D596169)
- `f0ba1fb` - [atticus] add proxy endpoints for ticket detail, reason tags, and file upload (2026-04-02, D596064)
- `3ef1951` - [atticus] add guideline to sync superpowers artifacts to specs/ (2026-04-01, D595742)
- `61fd638` - [atticus] add AlertApiClient methods for ticket detail, reason tags, and file upload (2026-04-01, D595708)
- `b936d34` - [atticus] add Claude Code and Cursor hooks for auto-formatting and import checks (2026-03-31, D595235)
- `6e34aa2` - [atticus] optimize gitlab/phabricator tools for debug agent performance (2026-03-25)
- `6f0f0a0` - [atticus] fix outdated tests and broken imports across codebase (2026-03-25)
- `45eb6cb` - [atticus] fix langfuse sessions/users of observability (2026-03-25)
- `d07c459` - [atticus] add AST-based security validation to code_exec tool (2026-03-25)
- `3eb1c2b` - [atticus] support image upload to OSS and improve chat input UX (2026-03-25)
- `80b1084` - [atticus] fix upload-image response format to match frontend interceptor (2026-03-25)
- `d4e3051` - bug fix (2026-03-25)
- `3c10011` - bug fix (2026-03-25)
