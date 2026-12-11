# Production releases

Each production release concludes its pre-releases. The details of each version are in `update.md`.

## v0.7.0 — 2026-12-09

Production state before the pre-release process. It includes v0.1.0 to v0.7.0:
- AI agent for a headless Debian server with an Intel CPU. Install and uninstall scripts with systemd.
- Web chat and API chat with memory shared across sessions.
- Model providers: local Ollama (`granite4.2:3b`, default with `--local`), OpenRouter free models, MiniMax API. Model fallback.
- Web chat: delete session, live "Thinking and steps" panel.
- APIs: `/api/chat`, `/api/chat/stream` (SSE), `/api/chat/live` (simple NDJSON), OpenAI-compatible `/v1/chat/completions` with live thinking in `delta.reasoning_content`.
- `install.sh --prune` frees disk space (other Ollama models, unused GPU libraries).
