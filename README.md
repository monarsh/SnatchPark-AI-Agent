# SnatchPark AI Agent

An AI agent that uses a free local model on your CPU (Ollama), free OpenRouter models such as NVIDIA Nemotron 3 Ultra, or MiniMax (paid). It runs on a headless Debian server with an Intel (x86_64) CPU.

- **Web chat**: a browser page at `http://SERVER:8088/`.
- **API chat**: a REST API and an OpenAI-compatible API.
- **Shared memory**: one SQLite database. Web chat and API chat use the same sessions and the same long-term memory.
- **No extra packages**: only Python 3.9+ (standard library). No GPU is necessary.

## Install

```bash
git clone https://github.com/monarsh/SnatchPark-AI-Agent.git
cd SnatchPark-AI-Agent
sudo ./install.sh --local                                # free local model on this CPU (no key)
# or
sudo ./install.sh --openrouter-key YOUR_OPENROUTER_KEY   # free cloud models (NVIDIA Nemotron 3 Ultra)
# or
sudo ./install.sh --minimax-key YOUR_MINIMAX_KEY         # paid MiniMax API
```

- Local: installs Ollama and `granite4.2:3b` (IBM Granite 4.2, 2.2 GB, tool calls, shows its thinking). Works with 8 GB RAM, for example an Intel N150. Other model: `--local-model granite4:1b`.
- Free disk space: `sudo ./install.sh --prune` deletes every Ollama model except the agent's model, and Ollama's GPU libraries if the server has no NVIDIA/AMD GPU (about 2.5 GB).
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

## Web chat

- **Thinking**: each answer shows a "Thinking and steps" panel: the model's thinking and the tool calls of the agent. The panel updates live while the model works. Click it to open or close it.
- **Delete a session**: the ✕ next to a session in the list, or the "Delete session" button at the top. The shared memory is kept.

## API

Send the key in `Authorization: Bearer KEY` or `X-API-Key: KEY`.

| Method | Path | Use |
|---|---|---|
| GET | `/health` | Status and version (no key) |
| POST | `/api/chat` | `{"message": "...", "session_id": "optional"}`. The answer has `reply`, `thinking`, `steps` |
| POST | `/api/chat/live` | Same body. **Simple live API** (see below): one JSON object per line |
| POST | `/api/chat/stream` | Same body. Server-sent events: `session`, `thinking`, `content`, `tool_call`, `tool_result`, `round`, `done`, `error` |
| GET | `/api/sessions` | List sessions from web and API |
| GET / DELETE | `/api/sessions/{id}` | Read or delete one session |
| GET | `/api/memory?q=words` | List or search the shared memory |
| POST | `/api/memory` | `{"content": "...", "tags": "optional"}` |
| DELETE | `/api/memory/{id}` | Delete one memory |
| POST | `/v1/chat/completions` | OpenAI-compatible chat |
| GET | `/v1/models` | OpenAI-compatible model list |

### Simple live API (for other systems): `POST /api/chat/live`

Body: `{"message": "...", "session_id": "optional"}`. The answer comes line by line. Each line is one JSON object with one of four keys:

| Line | Meaning |
|---|---|
| `{"thinking": "..."}` | A piece of the thinking. Tool calls show here as `[tool] name {...}` and `[result] ...` |
| `{"answer": "..."}` | A piece of the answer |
| `{"done": true, "session_id": "...", "reply": "...", "model": "...", "seconds": 1.2}` | End. `reply` is the full final answer |
| `{"error": "..."}` | End with an error |

```bash
curl -sN http://SERVER:8088/api/chat/live -H "Authorization: Bearer $KEY" \
  -H "Content-Type: application/json" -d '{"message": "Is 17 a prime number?"}'
```

```python
import json, requests
r = requests.post("http://SERVER:8088/api/chat/live", stream=True,
                  headers={"Authorization": "Bearer " + KEY}, json={"message": "Is 17 a prime number?"})
for line in r.iter_lines():
    obj = json.loads(line)
    if "thinking" in obj: print(obj["thinking"], end="", flush=True)
    elif "answer" in obj: print(obj["answer"], end="", flush=True)
    elif "done" in obj: session_id = obj["session_id"]
    elif "error" in obj: raise RuntimeError(obj["error"])
```

### OpenAI-compatible live stream

`POST /v1/chat/completions` with `"stream": true` streams live. The thinking is in `delta.reasoning_content` (the DeepSeek format, read by Open WebUI, LobeChat and others). The answer is in `delta.content`. Without streaming, the thinking is in `message.reasoning_content` (also `message.reasoning`).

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
| Local (Ollama) | Free, private, slower | `http://127.0.0.1:11434/v1` | `granite4.2:3b` |

- If a model is gone (404) or rate limited (429), the agent tries the models in `MINIMAX_FALLBACK_MODELS` in order.
- If a model does not support tools, the agent answers without the memory tools for that call. Memories in the prompt still work.
- OpenRouter free models have daily request limits. The provider can log free requests: do not send secrets.
- OpenRouter can stop a free model at any time. If all configured models fail, the agent reads the live OpenRouter list and tries free models with tool support (`AUTO_FREE_MODELS=true`). `FREE_MODEL_PREFER` sets the order and `FREE_MODEL_EXCLUDE` (default `gemma,qwen,...`) blocks models.
- Config names start with `MINIMAX_` for history. They work for every provider.
- A full MiniMax model needs more than 128 GB RAM at 4-bit, so it cannot run locally on a small server.

### Local model on a small Intel CPU (for example N150, 8 GB RAM)

- `install.sh --local` installs Ollama, downloads the model and sets: temperature 0.2, timeout 600 s, history 10 messages.
- Ollama listens on `127.0.0.1:11434` only. It keeps one model in RAM (`OLLAMA_KEEP_ALIVE=24h`) with an 8K context.
- Speed: a 3B model answers in some seconds to some tens of seconds on a 4-core CPU. Do not use models above about 4B on 8 GB RAM.
- Models that fit 8 GB RAM and support tools: `granite4.2:3b` (default, thinking), `granite4.1:3b`, `granite4:3b`, `granite4:1b` (faster), `llama3.2:3b`, `phi4-mini`.
- `uninstall.sh --purge` also removes Ollama and its models if `install.sh --local` installed Ollama.

## Development

```bash
python3 -m unittest discover -s tests -v
```

CI runs on GitHub-hosted runners: tests on Python 3.9, Debian 12 and Debian 13, and an install/uninstall test. Each push to `main` with a new `VERSION` makes a tag and a GitHub release.
