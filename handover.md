# Handover

Read this file first in a new session.

## Current state

- Version: **0.2.1** (see `VERSION` and `snatchpark/__init__.py`).
- Branch: `main`. CI creates tag `v0.2.1` and its GitHub release. v0.1.0 has no GitHub release (tag push was blocked).
- Status: works. 14 unit tests pass. Install, run and uninstall were tested.
- The user tested a real MiniMax call: `MiniMax-M2` returned 404 (model removed). v0.2.0 uses `MiniMax-M3` with fallback. **Confirmed by the user: chat works on the real server with `MiniMax-M3`.**
- Not tested in the build session: a real MiniMax API call (no key).

## Working rules from the user

1. Reply in English with Simplified Technical English: answer first, then reason, then steps. Max 15 lines. One idea per sentence. Active voice. No synonyms. No preamble. Do not repeat the question.
2. For each fix or change: increase the version (semantic versioning).
3. Add release notes for each version to `update.md`.
4. Update this `handover.md`.
5. Commit and push to `main`. CI creates the tag `vX.Y.Z` and the release (do not push tags: the session proxy blocks them).
6. Use GitHub-hosted runners for CI.

## Version change checklist

1. Change `VERSION` and `__version__` in `snatchpark/__init__.py` (a test checks they match).
2. Add a `## vX.Y.Z — date` section to the top of `update.md`.
3. Update this file.
4. Run `python3 -m unittest discover -s tests -v`.
5. Commit and push `main`. The CI `release` job creates tag `vX.Y.Z` and the GitHub release from `VERSION` and `update.md`.

## Architecture

| File | Purpose |
|---|---|
| `snatchpark/config.py` | Loads config: env vars > `/etc/snatchpark/snatchpark.env` > defaults |
| `snatchpark/llm.py` | MiniMax client (urllib, retries on 429/5xx), `strip_thinking()` |
| `snatchpark/memory.py` | SQLite: `sessions`, `messages`, `memories`. Keyword search for memories |
| `snatchpark/agent.py` | Agent loop: memory in system prompt, tool calls, saves user + final answer only |
| `snatchpark/server.py` | `ThreadingHTTPServer`: web page, REST API, OpenAI-compatible API, auth |
| `snatchpark/web/index.html` | Web chat (vanilla JS, key in localStorage) |
| `install.sh` / `uninstall.sh` | Debian install with systemd; uninstall with `--purge` |
| `tests/test_agent.py` | Tests with a fake MiniMax server |
| `.github/workflows/ci.yml` | Tests (Python 3.9, Debian 12/13), install test, release from `VERSION` on push to `main` |

## Design decisions

- Standard library only. Reason: simple install on a headless Debian server, no pip and no venv.
- Cloud MiniMax API by default. Reason: MiniMax models are too large for CPU-only inference. `MINIMAX_BASE_URL` can point to a local llama.cpp server.
- One SQLite connection with a lock, WAL mode. Enough for a small team.
- Model fallback (`MINIMAX_FALLBACK_MODELS`): MiniMax removes old models. On a "model not available" error the client tries the next model.
- Memory search is keyword overlap, not embeddings. Simple and has no dependencies.

## Ideas for next versions

- Real token streaming from MiniMax to the web chat.
- Embedding-based memory search.
- More tools (web fetch, shell commands with an allow list).
- HTTPS (use a reverse proxy such as Caddy or nginx for now).
