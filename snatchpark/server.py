"""HTTP server: web chat UI, REST API and an OpenAI-compatible endpoint."""

from __future__ import annotations

import hmac
import json
import logging
import re
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import __version__
from .agent import Agent
from .config import Config
from .llm import LLMError
from .memory import SESSION_ID_RE, MemoryStore

log = logging.getLogger("snatchpark.server")

WEB_DIR = Path(__file__).resolve().parent / "web"
MAX_BODY = 1024 * 1024


class HttpError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def _text_from_content(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            part.get("text", "") for part in content if isinstance(part, dict) and part.get("type") == "text"
        )
    return ""


class Handler(BaseHTTPRequestHandler):
    server_version = "SnatchPark/" + __version__
    protocol_version = "HTTP/1.1"

    # ----- helpers -----

    @property
    def app(self) -> "AgentServer":
        return self.server  # type: ignore[return-value]

    def log_message(self, fmt, *args):
        log.info("%s %s", self.address_string(), fmt % args)

    def _send(self, status: int, body: bytes, content_type: str, headers: dict | None = None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status: int, obj, headers: dict | None = None):
        self._send(status, json.dumps(obj).encode("utf-8"), "application/json", headers)

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            raise HttpError(413, "request body too large")
        raw = self.rfile.read(length) if length else b""
        if not raw:
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise HttpError(400, "body is not valid JSON")
        if not isinstance(data, dict):
            raise HttpError(400, "body must be a JSON object")
        return data

    def _check_auth(self):
        key = self.app.cfg.agent_api_key
        if not key:
            return
        given = self.headers.get("X-API-Key", "")
        auth = self.headers.get("Authorization", "")
        if auth.lower().startswith("bearer "):
            given = auth[7:].strip()
        if not hmac.compare_digest(given.encode("utf-8"), key.encode("utf-8")):
            raise HttpError(401, "invalid or missing API key")

    # ----- dispatch -----

    def do_GET(self):
        self._dispatch("GET")

    def do_HEAD(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_DELETE(self):
        self._dispatch("DELETE")

    def _dispatch(self, method: str):
        url = urlparse(self.path)
        path = url.path.rstrip("/") or "/"
        query = parse_qs(url.query)
        try:
            if method == "GET" and path in ("/", "/index.html"):
                html = (WEB_DIR / "index.html").read_bytes()
                return self._send(200, html, "text/html; charset=utf-8")
            if method == "GET" and path == "/health":
                return self._json(200, {"status": "ok", "version": __version__, "model": self.app.agent.llm.active_model})
            if path.startswith("/api/") or path.startswith("/v1/"):
                self._check_auth()
                return self._route_api(method, path, query)
            raise HttpError(404, "not found")
        except HttpError as exc:
            self._json(exc.status, {"error": exc.message})
        except ValueError as exc:
            self._json(400, {"error": str(exc)})
        except LLMError as exc:
            log.error("LLM error: %s", exc)
            self._json(502, {"error": str(exc)})
        except Exception:  # noqa: BLE001
            log.exception("Unhandled error")
            self._json(500, {"error": "internal server error"})

    def _route_api(self, method: str, path: str, query: dict):
        agent, store = self.app.agent, self.app.store

        if method == "POST" and path == "/api/chat":
            body = self._body()
            channel = body.get("channel") if body.get("channel") in ("web", "api") else "api"
            result = agent.chat(str(body.get("message", "")), body.get("session_id") or None, channel)
            return self._json(200, result)

        if method == "POST" and path == "/api/chat/stream":
            return self._chat_stream()

        if method == "GET" and path == "/api/sessions":
            return self._json(200, {"sessions": store.list_sessions()})

        m = re.fullmatch(r"/api/sessions/([A-Za-z0-9_.-]{1,64})", path)
        if m:
            sid = m.group(1)
            if method == "GET":
                if not store.session_exists(sid):
                    raise HttpError(404, "session not found")
                return self._json(200, {"session_id": sid, "messages": store.get_messages(sid)})
            if method == "DELETE":
                if not store.delete_session(sid):
                    raise HttpError(404, "session not found")
                return self._json(200, {"deleted": sid})

        if path == "/api/memory":
            if method == "GET":
                q = (query.get("q") or [""])[0]
                items = store.search_memories(q, limit=50) if q else store.list_memories()
                return self._json(200, {"memories": items})
            if method == "POST":
                body = self._body()
                mem_id = store.add_memory(str(body.get("content", "")), str(body.get("tags", "")), "api", "")
                return self._json(201, {"id": mem_id})

        m = re.fullmatch(r"/api/memory/(\d+)", path)
        if m and method == "DELETE":
            if not store.delete_memory(int(m.group(1))):
                raise HttpError(404, "memory not found")
            return self._json(200, {"deleted": int(m.group(1))})

        if method == "GET" and path == "/v1/models":
            return self._json(200, {"object": "list", "data": [
                {"id": "snatchpark-agent", "object": "model", "owned_by": "snatchpark"}]})

        if method == "POST" and path == "/v1/chat/completions":
            return self._openai_chat()

        raise HttpError(404, "not found")

    def _chat_stream(self):
        """Server-sent events: live thinking, answer pieces and tool steps, then a "done" event."""
        body = self._body()
        message = str(body.get("message", "")).strip()
        if not message:
            raise HttpError(400, "message is empty")
        sid = body.get("session_id") or None
        if sid is not None and not SESSION_ID_RE.match(str(sid)):
            raise HttpError(400, "session_id must match [A-Za-z0-9_.-]{1,64}")
        channel = body.get("channel") if body.get("channel") in ("web", "api") else "api"

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        client = {"gone": False}

        def send(event: dict) -> None:
            if client["gone"]:
                return  # the browser left: keep working, so the answer is still saved
            try:
                self.wfile.write(("data: " + json.dumps(event) + "\n\n").encode("utf-8"))
                self.wfile.flush()
            except OSError:
                client["gone"] = True

        try:
            result = self.app.agent.chat(message, sid, channel, on_event=send)
            send(dict(result, type="done"))
        except (LLMError, ValueError) as exc:
            log.error("Stream chat error: %s", exc)
            send({"type": "error", "error": str(exc)})
        except Exception:  # noqa: BLE001
            log.exception("Unhandled error in stream chat")
            send({"type": "error", "error": "internal server error"})

    def _openai_chat(self):
        body = self._body()
        msgs = body.get("messages") or []
        user_msgs = [m for m in msgs if isinstance(m, dict) and m.get("role") == "user"]
        if not user_msgs:
            raise HttpError(400, "messages must contain a user message")
        text = _text_from_content(user_msgs[-1].get("content"))
        sid = self.headers.get("X-Session-Id") or body.get("session_id") or body.get("user") or None
        result = self.app.agent.chat(text, sid, "api")

        completion_id = "chatcmpl-" + uuid.uuid4().hex
        created = int(time.time())
        headers = {"X-Session-Id": result["session_id"]}
        if body.get("stream"):
            chunks = [
                {"id": completion_id, "object": "chat.completion.chunk", "created": created,
                 "model": "snatchpark-agent", "session_id": result["session_id"],
                 "choices": [{"index": 0, "delta": {"role": "assistant", "content": result["reply"]},
                              "finish_reason": None}]},
                {"id": completion_id, "object": "chat.completion.chunk", "created": created,
                 "model": "snatchpark-agent", "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
            ]
            payload = "".join("data: " + json.dumps(c) + "\n\n" for c in chunks) + "data: [DONE]\n\n"
            return self._send(200, payload.encode("utf-8"), "text/event-stream", headers)

        return self._json(200, {
            "id": completion_id,
            "object": "chat.completion",
            "created": created,
            "model": "snatchpark-agent",
            "session_id": result["session_id"],
            "choices": [{"index": 0, "message": {"role": "assistant", "content": result["reply"],
                                                 "reasoning": result["thinking"]},
                         "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
        }, headers)


class AgentServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, cfg: Config, agent: Agent | None = None, store: MemoryStore | None = None):
        self.cfg = cfg
        self.store = store or MemoryStore(cfg.db_path)
        self.agent = agent or Agent(cfg, self.store)
        super().__init__((cfg.host, cfg.port), Handler)


def serve(cfg: Config) -> None:
    server = AgentServer(cfg)
    log.info("SnatchPark %s listening on http://%s:%d (model %s)",
             __version__, cfg.host, server.server_address[1], cfg.minimax_model)
    if not cfg.agent_api_key:
        log.warning("AGENT_API_KEY is empty: the API is open to anyone who can reach this port")
    if not cfg.minimax_api_key and not any(h in cfg.minimax_base_url for h in ("127.0.0.1", "localhost")):
        log.warning("MINIMAX_API_KEY is empty: chat requests to the cloud model will fail")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        server.store.close()
