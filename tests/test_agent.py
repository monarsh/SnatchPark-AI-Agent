"""Tests. They use a fake MiniMax server, so no API key or network is needed.

Run: python3 -m unittest discover -s tests -v
"""

import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from snatchpark import __version__  # noqa: E402
from snatchpark.agent import Agent  # noqa: E402
from snatchpark.config import Config, load_config  # noqa: E402
from snatchpark.llm import MiniMaxClient, strip_thinking  # noqa: E402
from snatchpark.memory import MemoryStore  # noqa: E402
from snatchpark.server import AgentServer  # noqa: E402


class FakeMiniMax(BaseHTTPRequestHandler):
    """Acts like the MiniMax chat completions endpoint.

    - "remember X" -> calls save_memory(X), then answers "Saved."
    - anything else -> answers with the memory lines it found in the system prompt.
    """

    requests = []

    def log_message(self, *args):
        pass

    def do_GET(self):
        models = [
            {"id": "paid/model", "pricing": {"prompt": "0.000001", "completion": "0.000002"},
             "supported_parameters": ["tools"], "context_length": 100},
            {"id": "free/no-tools:free", "pricing": {"prompt": "0", "completion": "0"},
             "supported_parameters": [], "context_length": 100},
            {"id": "google/gemma-x:free", "pricing": {"prompt": "0", "completion": "0"},
             "supported_parameters": ["tools"], "context_length": 900},
            {"id": "openrouter/free", "pricing": {"prompt": "0", "completion": "0"},
             "supported_parameters": ["tools"], "context_length": 800},
            {"id": "nvidia/agent:free", "pricing": {"prompt": "0", "completion": "0"},
             "supported_parameters": ["tools"], "context_length": 500},
        ]
        out = json.dumps({"data": models}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeMiniMax.requests.append(body)
        if body["model"] == "Busy" or (body["model"] == "NoTools" and body.get("tools")):
            code = 429 if body["model"] == "Busy" else 404
            out = json.dumps({"error": {"message": "Rate limited" if code == 429
                                        else "No endpoints found that support tool use."}}).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)
            return
        if body["model"] == "MiniMax-Gone":
            out = json.dumps({"type": "error", "error": {"type": "not_found_error",
                              "message": 'The model "MiniMax-Gone" is no longer available. (2069)'}}).encode()
            self.send_response(404)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)
            return
        msgs = body["messages"]
        last = msgs[-1]
        if last["role"] == "tool":
            msg = {"role": "assistant", "content": "<think>done</think>Saved."}
        elif last["content"].lower().startswith("remember "):
            fact = last["content"][9:]
            msg = {"role": "assistant", "content": "", "tool_calls": [{
                "id": "call_1", "type": "function",
                "function": {"name": "save_memory", "arguments": json.dumps({"content": fact})}}]}
        else:
            system = msgs[0]["content"]
            mems = [line for line in system.splitlines() if line.startswith("- [#")]
            msg = {"role": "assistant", "content": "<think>hmm</think>MEMS:" + "|".join(mems)}
        if body.get("stream"):
            return self._stream(msg)
        out = json.dumps({"choices": [{"index": 0, "message": msg, "finish_reason": "stop"}],
                          "base_resp": {"status_code": 0, "status_msg": ""}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)


    def _stream(self, msg):
        """Send msg as OpenAI-style SSE chunks: reasoning field, content in pieces, tool call args in pieces."""
        def delta(d):
            return "data: " + json.dumps({"choices": [{"index": 0, "delta": d}]}) + "\n\n"
        parts = [": PROCESSING\n\n", delta({"role": "assistant", "reasoning": "Let me "}),
                 delta({"reasoning": "think."})]
        content = msg.get("content") or ""
        if content:
            half = len(content) // 2
            parts += [delta({"content": content[:half]}), delta({"content": content[half:]})]
        for i, call in enumerate(msg.get("tool_calls") or []):
            args = call["function"]["arguments"]
            parts.append(delta({"tool_calls": [{"index": i, "id": call["id"], "type": "function",
                                                "function": {"name": call["function"]["name"],
                                                             "arguments": args[:5]}}]}))
            parts.append(delta({"tool_calls": [{"index": i, "function": {"arguments": args[5:]}}]}))
        parts.append("data: [DONE]\n\n")
        out = "".join(parts).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)


def start(server):
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    return server


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fake = start(ThreadingHTTPServer(("127.0.0.1", 0), FakeMiniMax))

    @classmethod
    def tearDownClass(cls):
        cls.fake.shutdown()
        cls.fake.server_close()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = Config(
            minimax_api_key="test",
            minimax_base_url=f"http://127.0.0.1:{self.fake.server_address[1]}/v1",
            host="127.0.0.1",
            port=0,
            agent_api_key="secret",
            db_path=os.path.join(self.tmp.name, "memory.db"),
        )

    def tearDown(self):
        self.tmp.cleanup()


class TestUnits(Base):
    def test_version_file_matches(self):
        with open(os.path.join(ROOT, "VERSION")) as fh:
            self.assertEqual(fh.read().strip(), __version__)

    def test_strip_thinking(self):
        self.assertEqual(strip_thinking("<think>a\nb</think>\nHello"), "Hello")
        self.assertEqual(strip_thinking("x</think>Hi"), "Hi")
        self.assertEqual(strip_thinking("Plain"), "Plain")

    def test_config_file_and_env(self):
        path = os.path.join(self.tmp.name, "c.env")
        with open(path, "w") as fh:
            fh.write("# comment\nAGENT_PORT=9000\nMINIMAX_MODEL='M-Test'\n")
        cfg = load_config(path)
        self.assertEqual(cfg.port, 9000)
        self.assertEqual(cfg.minimax_model, "M-Test")
        os.environ["AGENT_PORT"] = "9100"
        try:
            self.assertEqual(load_config(path).port, 9100)
        finally:
            del os.environ["AGENT_PORT"]

    def test_memory_search_and_dedupe(self):
        store = MemoryStore(self.cfg.db_path)
        a = store.add_memory("User's favourite colour is blue")
        b = store.add_memory("User's favourite colour is blue")
        store.add_memory("Server runs Debian on an Intel CPU")
        self.assertEqual(a, b)
        hits = store.search_memories("what colour do I like?")
        self.assertEqual(len(hits), 1)
        self.assertIn("blue", hits[0]["content"])
        self.assertTrue(store.delete_memory(a))
        self.assertEqual(store.search_memories("colour"), [])

    def test_split_thinking(self):
        from snatchpark.llm import split_thinking
        self.assertEqual(split_thinking({"content": "<think>plan</think>Hi"}), ("plan", "Hi"))
        self.assertEqual(split_thinking({"content": "Hi", "reasoning": "why"}), ("why", "Hi"))
        self.assertEqual(split_thinking({"content": "a</think>Hi"}), ("a", "Hi"))
        self.assertEqual(split_thinking({"content": None}), ("", ""))

    def test_think_router(self):
        from snatchpark.agent import _ThinkRouter
        events = []
        r = _ThinkRouter(events.append)
        for piece in ["<thi", "nk>pl", "an</th", "ink>Hel", "lo <b>"]:
            r.feed("content", piece)
        r.feed("content", " <th")
        r.flush()
        r.feed("thinking", "x")
        text = lambda kind: "".join(e["text"] for e in events if e["type"] == kind)
        self.assertEqual(text("thinking"), "planx")
        self.assertEqual(text("content"), "Hello <b> <th")

    def test_old_database_is_migrated(self):
        import sqlite3
        conn = sqlite3.connect(self.cfg.db_path)
        conn.executescript(
            "CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL, "
            "role TEXT NOT NULL, content TEXT NOT NULL, channel TEXT NOT NULL, created_at REAL NOT NULL);"
            "INSERT INTO messages(session_id, role, content, channel, created_at) VALUES ('s1','user','hi','web',1);")
        conn.close()
        store = MemoryStore(self.cfg.db_path)
        msgs = store.get_messages("s1")
        self.assertEqual(msgs[0]["content"], "hi")
        self.assertEqual(msgs[0]["steps"], [])

    def test_invalid_session_id(self):
        store = MemoryStore(self.cfg.db_path)
        with self.assertRaises(ValueError):
            store.ensure_session("../bad id", "api")


class TestAgent(Base):
    def test_memory_shared_between_web_and_api(self):
        store = MemoryStore(self.cfg.db_path)
        agent = Agent(self.cfg, store, MiniMaxClient(self.cfg))

        r1 = agent.chat("remember the parking code is 4411", channel="web")
        self.assertEqual(r1["reply"], "Saved.")
        self.assertEqual(r1["tools_used"][0]["name"], "save_memory")

        r2 = agent.chat("what is the parking code?", channel="api")
        self.assertNotEqual(r1["session_id"], r2["session_id"])
        self.assertIn("parking code is 4411", r2["reply"])
        self.assertNotIn("<think>", r2["reply"])

        # Session history is stored and can be continued from another channel.
        agent.chat("hello again", session_id=r1["session_id"], channel="api")
        msgs = store.get_messages(r1["session_id"])
        self.assertEqual([m["channel"] for m in msgs], ["web", "web", "api", "api"])


class TestModelFallback(Base):
    def test_falls_back_when_model_is_gone(self):
        self.cfg.minimax_model = "MiniMax-Gone"
        self.cfg.minimax_fallback_models = "MiniMax-Gone,MiniMax-M3"
        llm = MiniMaxClient(self.cfg)
        agent = Agent(self.cfg, MemoryStore(self.cfg.db_path), llm)
        self.assertTrue(agent.chat("hello")["reply"].startswith("MEMS:"))
        self.assertEqual(llm.active_model, "MiniMax-M3")
        self.assertEqual(FakeMiniMax.requests[-1]["model"], "MiniMax-M3")

    def test_falls_back_when_rate_limited(self):
        self.cfg.minimax_model = "Busy"
        self.cfg.minimax_fallback_models = "minimax/minimax-m3:free"
        llm = MiniMaxClient(self.cfg)
        llm.chat([{"role": "user", "content": "hi"}])
        self.assertEqual(llm.active_model, "minimax/minimax-m3:free")

    def test_retries_without_tools(self):
        self.cfg.minimax_model = "NoTools"
        self.cfg.minimax_fallback_models = ""
        agent = Agent(self.cfg, MemoryStore(self.cfg.db_path), MiniMaxClient(self.cfg))
        self.assertTrue(agent.chat("hello")["reply"].startswith("MEMS:"))
        self.assertNotIn("tools", FakeMiniMax.requests[-1])

    def test_discovers_free_models_when_all_configured_fail(self):
        self.cfg.minimax_model = "MiniMax-Gone"
        self.cfg.minimax_fallback_models = "Busy"
        llm = MiniMaxClient(self.cfg)
        llm._is_openrouter = lambda: True
        self.assertEqual(llm.discover_free_models(), ["nvidia/agent:free", "openrouter/free"])
        llm.chat([{"role": "user", "content": "hi"}])
        self.assertEqual(llm.active_model, "nvidia/agent:free")

    def test_no_discovery_when_disabled(self):
        self.cfg.auto_free_models = False
        llm = MiniMaxClient(self.cfg)
        llm._is_openrouter = lambda: True
        self.assertEqual(llm.discover_free_models(), [])

    def test_error_when_no_model_is_available(self):
        from snatchpark.llm import LLMError
        self.cfg.minimax_model = "MiniMax-Gone"
        self.cfg.minimax_fallback_models = ""
        with self.assertRaises(LLMError) as ctx:
            MiniMaxClient(self.cfg).chat([{"role": "user", "content": "hi"}])
        self.assertIn("MINIMAX_MODEL", str(ctx.exception))


class TestServer(Base):
    def setUp(self):
        super().setUp()
        self.server = start(AgentServer(self.cfg))
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.server.store.close()
        super().tearDown()

    def req(self, method, path, body=None, key="secret", headers=None):
        h = {"Content-Type": "application/json"}
        if key:
            h["Authorization"] = "Bearer " + key
        h.update(headers or {})
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(self.base + path, data=data, headers=h, method=method)
        try:
            with urllib.request.urlopen(r, timeout=10) as resp:
                return resp.status, resp.read().decode(), dict(resp.headers)
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode(), dict(exc.headers)

    def test_health_and_web_page(self):
        status, body, _ = self.req("GET", "/health", key=None)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["version"], __version__)
        status, body, _ = self.req("GET", "/", key=None)
        self.assertEqual(status, 200)
        self.assertIn("SnatchPark AI Agent", body)

    def test_auth_required(self):
        self.assertEqual(self.req("GET", "/api/sessions", key=None)[0], 401)
        self.assertEqual(self.req("GET", "/api/sessions", key="wrong")[0], 401)
        self.assertEqual(self.req("GET", "/api/sessions", key=None, headers={"X-API-Key": "secret"})[0], 200)

    def test_web_and_api_share_memory(self):
        status, body, _ = self.req("POST", "/api/chat", {"message": "remember my car is a red Axia", "channel": "web"})
        self.assertEqual(status, 200, body)
        web_sid = json.loads(body)["session_id"]

        # OpenAI-compatible API chat in a new session sees the memory.
        status, body, headers = self.req("POST", "/v1/chat/completions", {
            "model": "snatchpark-agent", "messages": [{"role": "user", "content": "what car do I drive?"}]})
        self.assertEqual(status, 200, body)
        data = json.loads(body)
        self.assertIn("red Axia", data["choices"][0]["message"]["content"])
        self.assertNotEqual(data["session_id"], web_sid)
        self.assertEqual(headers.get("X-Session-Id"), data["session_id"])

        status, body, _ = self.req("GET", "/api/memory")
        self.assertEqual(len(json.loads(body)["memories"]), 1)
        status, body, _ = self.req("GET", "/api/sessions")
        channels = sorted(s["channel"] for s in json.loads(body)["sessions"])
        self.assertEqual(channels, ["api", "web"])

    def test_session_and_memory_crud(self):
        status, body, _ = self.req("POST", "/api/memory", {"content": "Office is in Cyberjaya"})
        self.assertEqual(status, 201)
        mem_id = json.loads(body)["id"]
        self.assertEqual(self.req("DELETE", f"/api/memory/{mem_id}")[0], 200)
        self.assertEqual(self.req("DELETE", f"/api/memory/{mem_id}")[0], 404)

        status, body, _ = self.req("POST", "/api/chat", {"message": "hi", "session_id": "my-session"})
        self.assertEqual(json.loads(body)["session_id"], "my-session")
        status, body, _ = self.req("GET", "/api/sessions/my-session")
        self.assertEqual(len(json.loads(body)["messages"]), 2)
        self.assertEqual(self.req("DELETE", "/api/sessions/my-session")[0], 200)
        self.assertEqual(self.req("GET", "/api/sessions/my-session")[0], 404)

    def test_bad_requests(self):
        self.assertEqual(self.req("POST", "/api/chat", {"message": ""})[0], 400)
        self.assertEqual(self.req("POST", "/api/chat", {"message": "x", "session_id": "bad id!"})[0], 400)
        self.assertEqual(self.req("GET", "/nope", key=None)[0], 404)

    def test_chat_stream_shows_thinking_and_steps(self):
        status, body, headers = self.req("POST", "/api/chat/stream",
                                         {"message": "remember the gate code is 777", "channel": "web"})
        self.assertEqual(status, 200)
        self.assertIn("text/event-stream", headers.get("Content-Type", ""))
        events = [json.loads(line[6:]) for line in body.splitlines() if line.startswith("data: ")]
        types = [e["type"] for e in events]
        self.assertEqual(types[0], "session")
        self.assertIn("thinking", types)
        self.assertIn("tool_call", types)
        self.assertIn("tool_result", types)
        self.assertEqual(types[-1], "done")
        call = next(e for e in events if e["type"] == "tool_call")
        self.assertEqual(json.loads(call["arguments"]), {"content": "the gate code is 777"})
        done = events[-1]
        self.assertEqual(done["reply"], "Saved.")  # <think>done</think> moved to thinking
        self.assertIn("Let me think.", done["thinking"])
        self.assertIn("done", done["thinking"])

        # Thinking and steps are saved and come back with the session.
        status, body, _ = self.req("GET", "/api/sessions/" + done["session_id"])
        saved = json.loads(body)["messages"][1]
        self.assertIn("Let me think.", saved["thinking"])
        self.assertIn("tool_call", [st["type"] for st in saved["steps"]])

        # Memory saved by the stream chat is visible to the API chat.
        status, body, _ = self.req("POST", "/api/chat", {"message": "what is the gate code?"})
        self.assertIn("gate code is 777", json.loads(body)["reply"])

    def test_chat_stream_bad_request(self):
        self.assertEqual(self.req("POST", "/api/chat/stream", {"message": " "})[0], 400)
        self.assertEqual(self.req("POST", "/api/chat/stream", {"message": "x", "session_id": "a b"})[0], 400)
        self.assertEqual(self.req("POST", "/api/chat/stream", {"message": "x"}, key=None)[0], 401)

    def test_chat_live_simple_lines(self):
        status, body, headers = self.req("POST", "/api/chat/live", {"message": "remember the door code is 4321"})
        self.assertEqual(status, 200)
        self.assertIn("application/x-ndjson", headers.get("Content-Type", ""))
        lines = [json.loads(l) for l in body.splitlines() if l.strip()]
        for obj in lines:  # every line has exactly one of the four keys
            self.assertEqual(len({"thinking", "answer", "done", "error"} & set(obj)), 1, obj)
        thinking = "".join(o.get("thinking", "") for o in lines)
        self.assertIn("Let me think.", thinking)
        self.assertIn("[tool] save_memory", thinking)
        self.assertIn("[result] Saved memory", thinking)
        done = lines[-1]
        self.assertTrue(done["done"])
        self.assertEqual(done["reply"], "Saved.")
        self.assertTrue(done["session_id"])
        self.assertEqual(self.req("POST", "/api/chat/live", {"message": ""})[0], 400)

    def test_openai_stream_is_live_with_reasoning(self):
        status, body, headers = self.req("POST", "/v1/chat/completions", {
            "stream": True, "user": "oa-1", "messages": [{"role": "user", "content": "remember x is 5"}]})
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("X-Session-Id"), "oa-1")
        chunks = [json.loads(l[6:]) for l in body.splitlines() if l.startswith("data: {")]
        deltas = [c["choices"][0]["delta"] for c in chunks]
        reasoning = "".join(d.get("reasoning_content", "") for d in deltas)
        content = "".join(d.get("content", "") for d in deltas)
        self.assertIn("Let me think.", reasoning)
        self.assertIn("[tool] save_memory", reasoning)
        self.assertIn("Saved.", content)
        self.assertEqual(chunks[-1]["choices"][0]["finish_reason"], "stop")
        self.assertTrue(body.strip().endswith("data: [DONE]"))

    def test_openai_stream(self):
        status, body, _ = self.req("POST", "/v1/chat/completions", {
            "stream": True, "messages": [{"role": "user", "content": "hi"}]})
        self.assertEqual(status, 200)
        self.assertTrue(body.strip().endswith("data: [DONE]"))


if __name__ == "__main__":
    unittest.main()
