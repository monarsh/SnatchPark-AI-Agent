# Change log (all versions)

The project uses semantic versioning: MAJOR.MINOR.PATCH.
Each fix or change is a pre-release `X.Y.Z-rc.N` with a tag and a GitHub pre-release.
A production release `X.Y.Z` concludes its pre-releases. Its notes are in `releases.md`.

## v0.7.1-rc.1 — 2026-12-11 (pre-release)

### Changed
- Release process: each fix or change is a pre-release `X.Y.Z-rc.N`. CI creates its tag and a GitHub pre-release.
- A production release `X.Y.Z` is made only when the user asks. CI takes its notes from the new `releases.md`.
- CI runner: GitHub-hosted (`ubuntu-latest`) for a public repository, `self-hosted` for a private repository.

## v0.7.0 — 2026-12-09

### Added
- Simple live API for other systems: `POST /api/chat/live`. One JSON object per line with one of four keys: `thinking`, `answer`, `done`, `error`. Tool calls and results show in `thinking` as `[tool] ...` and `[result] ...`.
- `POST /v1/chat/completions` with `"stream": true` now streams live (before: one chunk at the end). Thinking is in `delta.reasoning_content`. Works with the official `openai` Python package.
- Non-streamed OpenAI answers also have `message.reasoning_content` (`message.reasoning` stays).

### Fixed
- Live streams: a `<think>` tag split over two pieces no longer makes the answer show as thinking.

## v0.6.0 — 2026-12-09

### Added
- Web chat: delete a session with the ✕ in the session list or the "Delete session" button.
- Web chat: "Thinking and steps" panel for each answer. It shows the model's thinking and the agent's tool calls and results, live while the model works.
- Thinking and steps are saved with each answer and show again when a session opens (database migration adds `messages.meta`).
- API: `POST /api/chat/stream` (server-sent events). `/api/chat` answers also have `thinking`, `steps`, `model`, `seconds`. The OpenAI-compatible answer has `message.reasoning`.
- Thinking is read from `reasoning` / `reasoning_content` fields and from `<think>` blocks.
- `install.sh --prune`: delete every Ollama model except the agent's model, and the GPU libraries.

### Changed
- Default local model is `granite4.2:3b` (shows its thinking, tool calls). `install.sh` changes an old `granite4.1:3b` config and removes the old model.
- `install.sh --local` removes Ollama's NVIDIA CUDA and AMD ROCm libraries when the server has no such GPU (frees about 2.5 GB).

### Fixed
- Web chat: an empty or cancelled API key no longer opens the key prompt again and again.

## v0.5.0 — 2026-12-09

### Added
- Free local model: `sudo ./install.sh --local`. Installs Ollama and `granite4.1:3b` (IBM Granite 4.1 3B, 2.1 GB, tool calls). For small servers such as an Intel N150 with 8 GB RAM.
- `--local-model MODEL` to pick another Ollama model.
- Ollama settings for small servers: local access only, one model in RAM, 8K context.
- Local settings: temperature 0.2, timeout 600 s, history 10 messages. Cloud options set the cloud values again.
- `uninstall.sh --purge` removes Ollama and its models if SnatchPark installed Ollama.
- CI job: real install with Ollama on a GitHub-hosted runner, chat with tool calls, purge.

### Fixed
- The "MINIMAX_API_KEY is empty" warning no longer shows for a local model.
- The installer changes the config only after the model download succeeds.

## v0.4.0 — 2026-12-08

### Fixed
- Chat failed with `HTTP 404: This model is unavailable for free`. OpenRouter ended all free MiniMax models.

### Changed
- OpenRouter default model is now `nvidia/nemotron-3-ultra-550b-a55b:free` (free, tool calls, 1M context). Fallbacks: `nvidia/nemotron-3.5-super-vl:free`, `nvidia/nemotron-3.5-lightning:free`, `openrouter/free`.
- `install.sh` changes an old `minimax/...:free` config to the new defaults.

### Added
- Live free-model discovery (OpenRouter): if all configured models fail, the agent reads the model list and tries free models with tool support. Settings: `AUTO_FREE_MODELS`, `FREE_MODEL_PREFER`, `FREE_MODEL_EXCLUDE` (default excludes Gemma, Qwen and stealth models).

## v0.3.0 — 2026-12-08

### Added
- Free MiniMax models through OpenRouter: `sudo ./install.sh --openrouter-key KEY`. Default model `minimax/minimax-m3:free`, fallbacks `minimax/minimax-m3.1-flash:free`, `minimax/minimax-m2.7:free`, `minimax/minimax-m2.5:free`.
- `install.sh --minimax-key` also sets the MiniMax URL and models, so the provider can change in both directions.
- Fallback to the next model on HTTP 404 (model gone) and HTTP 429 (rate limit).
- If a model does not support tool calls, the agent sends the call again without tools.
- HTTP 402 (no credit) error now tells the user how to switch to the free models.

## v0.2.1 — 2026-12-08

### Changed
- Documentation only. The user confirmed that chat works on the real MiniMax API with `MiniMax-M3`. No code change.

## v0.2.0 — 2026-12-08

### Fixed
- Chat failed with `HTTP 404: The model "MiniMax-M2" is no longer available. (2069)`. MiniMax removed `MiniMax-M2` from its API. The default model is now `MiniMax-M3`.
- `install.sh` changes `MINIMAX_MODEL=MiniMax-M2` to `MiniMax-M3` in an existing config.

### Added
- Model fallback: if MiniMax says a model is not available, the agent tries the models in `MINIMAX_FALLBACK_MODELS` (default `MiniMax-M4,MiniMax-M3,MiniMax-M2.7,MiniMax-M2.5`) and keeps the first model that works.
- `/health` shows the model in use.

## v0.1.1 — 2026-12-08

### Fixed
- CI release: the release job now runs on each push to `main`. It reads `VERSION` and creates the tag `vX.Y.Z` and the GitHub release if they do not exist. Reason: tag pushes from the build session are blocked.
- CI: replace Debian 11 (end of life, packages removed from the mirror) with `python:3.9-slim` to keep Python 3.9 tests.
- `install.sh`: the summary step no longer stops the script when `hostname -I` or a config key is missing.

## v0.1.0 — 2026-12-08

First release.

### Added
- Agent that uses the MiniMax model through the OpenAI-compatible API (`MiniMax-M2` by default).
- Removes the `<think>` reasoning block from answers.
- Agent tools: `save_memory`, `search_memory`, `delete_memory`, `get_current_time`.
- Shared SQLite memory (`/var/lib/snatchpark/memory.db`). Web chat and API chat share sessions and long-term memory.
- Web chat UI at `/`: session list, shared memory panel, API key prompt.
- REST API: `/api/chat`, `/api/sessions`, `/api/memory`, `/health`.
- OpenAI-compatible API: `/v1/chat/completions` (with `stream`) and `/v1/models`.
- API key auth (`Authorization: Bearer` or `X-API-Key`).
- `install.sh`: system user, files, config with a random API key, systemd service with hardening.
- `uninstall.sh`: removes program and service; `--purge` also removes config, memory and user.
- CLI: `snatchpark serve | version | memory | config`.
- Tests with a fake MiniMax server, and CI on GitHub-hosted runners (Debian 11, 12, 13).
