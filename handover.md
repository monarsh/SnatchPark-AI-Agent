# Handover

Read this file first in a new session.

## Current state

- Version: **0.7.1-rc.1** (pre-release; see `VERSION` and `snatchpark/__init__.py`). Last production version: **0.7.0**.
- Branch: `main`. CI creates the tag `vVERSION` and its GitHub release or pre-release. v0.1.0 has no GitHub release (tag push was blocked).
- Status: works. 25 unit tests pass. Install, run and uninstall were tested.
- The user tested a real MiniMax call: `MiniMax-M2` returned 404 (model removed). v0.2.0 uses `MiniMax-M3` with fallback. **Confirmed by the user: chat works on the real server with `MiniMax-M3`.**
- Then the MiniMax account returned HTTP 402 (no credit). The user wants a free model. v0.3.0 added OpenRouter free MiniMax models, but OpenRouter ended them (404 "unavailable for free").
- v0.4.0: default `nvidia/nemotron-3-ultra-550b-a55b:free`. The user asked for a free agentic model and said: not Gemma, not Qwen. Not confirmed by the user.
- The user's server: Intel N150, 8 GB RAM, headless Debian. The user asked for a local free model.
- v0.5.0: `install.sh --local` (Ollama + `granite4.1:3b`). Tested in the build session (4 cores): memory save in web chat 12 s, recall in API chat 7 s, both with tool calls.
- v0.6.0: the user asked for a delete-session button and to see what the AI is thinking. Done: delete buttons, live "Thinking and steps" panel (`/api/chat/stream`). Default local model `granite4.2:3b` (has thinking). Browser-tested with Playwright.
- The user wants to free disk space and keep only the local IBM Granite 4 3B model. `install.sh --prune` deletes other Ollama models and the CUDA/ROCm libraries. The cloud options (MiniMax, OpenRouter) stay in the code: they use no disk. Not yet confirmed by the user.
- Model tests (4 cores, 5 agent tasks): qwen3.5:4b 5/5 156 s; nemotron-3-nano:4b 4-5/5 ~185 s; granite4.2:3b 5/5 192-250 s; ministral-3:3b 5/5 no thinking; phi4-mini 2/5 (bad tool calls); lfm2.5:8b too big. The user did not choose a model yet (default stays granite4.2:3b).
- v0.7.0: the user wants a simpler live-thinking API for other systems: `/api/chat/live` (NDJSON, 4 keys) and live OpenAI stream (`delta.reasoning_content`). Tested with granite4.2:3b and the `openai` Python package.
- v0.7.1-rc.1: the user set new process rules (below). No code change. CI now makes pre-releases and selects the runner from the repository visibility.
- Not tested in the build session: a real MiniMax API call (no key).

## Working rules from the user (updated 2026-12-11)

1. Reply in English with Simplified Technical English: answer first, then reason, then steps. Max 15 lines. One idea per sentence, max 20 words. Active voice. Steps as instructions. No synonyms. No preamble. Do not repeat the question.
2. Semantic versioning. Each fix or change is a **pre-release** `X.Y.Z-rc.N`, and each pre-release must have a tag.
3. Make a **production** release `X.Y.Z` only when the user asks. It concludes the pre-releases since the last production release.
4. Release notes: each pre-release in `update.md`. Each production release in `releases.md` (concluded notes).
5. After each fix or change: update this `handover.md`, then commit and push to `main`.
6. Runner: GitHub-hosted for a public repository, self-hosted for a private repository. CI selects it from `github.event.repository.private`. The repository is public now.
7. Do not push tags: the session proxy blocks them. CI creates the tag and the release.

## Version change checklist

Pre-release (each fix or change):
1. Choose the next version: `X.Y.Z` from the change type (patch, minor, major) since the last production release. Add `-rc.N`. Example: `0.7.1-rc.1`, then `0.7.1-rc.2`; a new feature changes it to `0.8.0-rc.1`.
2. Change `VERSION` and `__version__` in `snatchpark/__init__.py` (a test checks they match).
3. Add a `## vX.Y.Z-rc.N — date (pre-release)` section to the top of `update.md`.
4. Update this file. Run `python3 -m unittest discover -s tests -v`.
5. Commit and push `main`. The CI `release` job creates tag `vX.Y.Z-rc.N` and a GitHub pre-release with notes from `update.md`.

Production (only when the user asks):
1. Set `VERSION` and `__version__` to `X.Y.Z` (no `-rc`).
2. Add a `## vX.Y.Z — date` section to `releases.md`: conclude all its pre-release notes.
3. Add a short `## vX.Y.Z — date` section to `update.md`.
4. Update this file, run the tests, commit and push `main`. CI creates tag `vX.Y.Z` and the latest GitHub release with notes from `releases.md`.

## Architecture

| File | Purpose |
|---|---|
| `snatchpark/config.py` | Loads config: env vars > `/etc/snatchpark/snatchpark.env` > defaults |
| `snatchpark/llm.py` | MiniMax client (urllib, retries on 429/5xx), `strip_thinking()` |
| `snatchpark/memory.py` | SQLite: `sessions`, `messages`, `memories`. Keyword search for memories |
| `snatchpark/agent.py` | Agent loop: memory in system prompt, tool calls, live events (`on_event`), saves user + final answer with thinking/steps in `meta` |
| `snatchpark/server.py` | `ThreadingHTTPServer`: web page, REST API, `/api/chat/stream` (SSE, web UI), `/api/chat/live` (NDJSON, simple), OpenAI-compatible API (live stream), auth |
| `snatchpark/web/index.html` | Web chat (vanilla JS, key in localStorage) |
| `install.sh` / `uninstall.sh` | Debian install with systemd; `--local` installs Ollama; uninstall with `--purge` (removes Ollama only if SnatchPark installed it: marker `/etc/snatchpark/.ollama-installed-by-snatchpark`) |
| `tests/test_agent.py` | Tests with a fake MiniMax server |
| `.github/workflows/ci.yml` | Tests (Python 3.9, Debian 12/13), install test, real local-model test (`local-model` job), release or pre-release from `VERSION` on push to `main` |
| `update.md` / `releases.md` | Notes for all versions / concluded notes for production releases |

## Design decisions

- Standard library only. Reason: simple install on a headless Debian server, no pip and no venv.
- Cloud MiniMax API by default. Reason: MiniMax models are too large for CPU-only inference. `MINIMAX_BASE_URL` can point to a local llama.cpp server.
- One SQLite connection with a lock, WAL mode. Enough for a small team.
- Providers: config names stay `MINIMAX_*` for all providers (MiniMax, OpenRouter, local). `install.sh --openrouter-key` or `--minimax-key` sets URL, key, model and fallbacks.
- Model fallback (`MINIMAX_FALLBACK_MODELS`): on 404 (model gone) or 429 (rate limit) the client tries the next model. Free OpenRouter models change often.
- If a model does not support tools, the client retries the same call without tools.
- Local model: `granite4.2:3b`. `ollama show` lists tools + thinking (the ollama.com page shows no `tools` badge, but tool calls work). It returns thinking in the `reasoning` field. Ollama models stay in `/usr/share/ollama`.
- Free-model discovery (`discover_free_models` in `llm.py`): OpenRouter only. Reads `GET /models`, keeps price 0 + `tools` support, removes `FREE_MODEL_EXCLUDE`, sorts by `FREE_MODEL_PREFER`. Cache 1 hour. Used only after all configured models fail.
- Memory search is keyword overlap, not embeddings. Simple and has no dependencies.

## Ideas for next versions

- Real token streaming from MiniMax to the web chat.
- Embedding-based memory search.
- More tools (web fetch, shell commands with an allow list).
- HTTPS (use a reverse proxy such as Caddy or nginx for now).
