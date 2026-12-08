# SnatchPark AI Agent

An AI agent that uses MiniMax (paid) or free OpenRouter models such as NVIDIA Nemotron 3 Ultra. It runs on a headless Debian server with an Intel (x86_64) CPU.

- **Web chat**: a browser page at `http://SERVER:8088/`.
- **API chat**: a REST API and an OpenAI-compatible API.
- **Shared memory**: one SQLite database. Web chat and API chat use the same sessions and the same long-term memory.
- **No extra packages**: only Python 3.9+ (standard library). No GPU is necessary.

## Install

```bash
git clone https://github.com/monarsh/SnatchPark-AI-Agent.git
cd SnatchPark-AI-Agent
sudo ./install.sh --openrouter-key YOUR_OPENROUTER_KEY   # free models (NVIDIA Nemotron 3 Ultra)
# or
sudo ./install.sh --minimax-key YOUR_MINIMAX_KEY         # paid MiniMax API
```

- Free key: https://openrouter.ai/keys (no payment needed). Default model `nvidia/nemotron-3-ultra-550b-a55b:free`.
- Paid key: https://platform.minimax.io. Default model `MiniMax-M3`.

To change the provider later, run the installer again with the other option. Memory and the agent API key do not change.

Options: `--port 8088`, `--host 0.0.0.0`, `--model MiniMax-M3`, `--no-start`.

The installer prints the web chat URL and the `AGENT_API_KEY`. Keep the key. The web chat asks for it once.

| Item | Path |
|---|---|
| Program | `/opt/snatchpark` |
| Config | `/etc/snatchpark/snatchpark.env` |
| Shared memory | `/var/lib/snatchpark/memory.db` |
| Service | `snatchpark.service` (systemd) |
| Command | `/usr/local/bin/snatchpark` |

## Uninstall

```bash
sudo ./uninstall.sh            # remove program and service, keep config and memory
sudo ./uninstall.sh --purge    # also delete config, memory and the system user
```

A copy of the uninstall script is also at `/opt/snatchpark/uninstall.sh`.

## Operate

```bash
sudo systemctl status snatchpark
sudo journalctl -u snatchpark -f
sudo systemctl restart snatchpark     # after a config change
snatchpark version
sudo snatchpark memory                # list the shared memory
sudo snatchpark config                # show the config (secrets hidden)
```

## API

Send the key in `Authorization: Bearer KEY` or `X-API-Key: KEY`.

| Method | Path | Use |
|---|---|---|
| GET | `/health` | Status and version (no key) |
| POST | `/api/chat` | `{"message": "...", "session_id": "optional"}` |
| GET | `/api/sessions` | List sessions from web and API |
| GET / DELETE | `/api/sessions/{id}` | Read or delete one session |
| GET | `/api/memory?q=words` | List or search the shared memory |
| POST | `/api/memory` | `{"content": "...", "tags": "optional"}` |
| DELETE | `/api/memory/{id}` | Delete one memory |
| POST | `/v1/chat/completions` | OpenAI-compatible chat |
| GET | `/v1/models` | OpenAI-compatible model list |

Example:

```bash
curl -s http://SERVER:8088/api/chat \
  -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"message": "Remember that my car plate is WXY 1234"}'
```

To continue a session, send the `session_id` from the answer. A session ID from the web chat also works in the API.

For the OpenAI-compatible endpoint, set the session with the `X-Session-Id` header or the `user` field. Only the last user message is used; the agent keeps the history itself.

```python
from openai import OpenAI
client = OpenAI(base_url="http://SERVER:8088/v1", api_key=KEY)
r = client.chat.completions.create(model="snatchpark-agent", user="my-session",
                                   messages=[{"role": "user", "content": "What is my car plate?"}])
print(r.choices[0].message.content)
```

## How memory works

1. Each session keeps its messages. The last `AGENT_MAX_HISTORY` messages go to the model.
2. Long-term memory is global. The model saves facts with the `save_memory` tool.
3. For each message, the agent finds related memories and puts them in the system prompt.
4. The model can also call `search_memory` and `delete_memory`.

## Model

| Provider | Cost | `MINIMAX_BASE_URL` | `MINIMAX_MODEL` |
|---|---|---|---|
| OpenRouter | Free (`:free` models, rate limited) | `https://openrouter.ai/api/v1` | `nvidia/nemotron-3-ultra-550b-a55b:free` |
| MiniMax | Paid | `https://api.minimax.io/v1` | `MiniMax-M3` |
| Local server | Free, needs much RAM | `http://127.0.0.1:8080/v1` | your model |

- If a model is gone (404) or rate limited (429), the agent tries the models in `MINIMAX_FALLBACK_MODELS` in order.
- If a model does not support tools, the agent answers without the memory tools for that call. Memories in the prompt still work.
- OpenRouter free models have daily request limits. The provider can log free requests: do not send secrets.
- OpenRouter can stop a free model at any time. If all configured models fail, the agent reads the live OpenRouter list and tries free models with tool support (`AUTO_FREE_MODELS=true`). `FREE_MODEL_PREFER` sets the order and `FREE_MODEL_EXCLUDE` (default `gemma,qwen,...`) blocks models.
- Config names start with `MINIMAX_` for history. They work for every provider.
- A full MiniMax model needs more than 128 GB RAM at 4-bit, so a local server on the Intel CPU is not practical for it.

## Development

```bash
python3 -m unittest discover -s tests -v
```

CI runs on GitHub-hosted runners: tests on Python 3.9, Debian 12 and Debian 13, and an install/uninstall test. Each push to `main` with a new `VERSION` makes a tag and a GitHub release.
