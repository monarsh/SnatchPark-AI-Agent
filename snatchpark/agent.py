"""Agent loop: builds the prompt with shared memory, calls MiniMax, runs tools."""

from __future__ import annotations

import datetime
import json
import logging
import threading

from .config import Config
from .llm import MiniMaxClient, strip_thinking
from .memory import MemoryStore

log = logging.getLogger("snatchpark.agent")

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "save_memory",
            "description": "Save a durable fact, preference or note to long-term memory. "
            "The memory is shared across all sessions, in the web chat and in the API chat.",
            "parameters": {
                "type": "object",
                "properties": {
                    "content": {"type": "string", "description": "The fact to remember, as one clear sentence."},
                    "tags": {"type": "string", "description": "Optional comma-separated keywords."},
                },
                "required": ["content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_memory",
            "description": "Search long-term memory saved in any earlier session.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "Keywords to search for."}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "delete_memory",
            "description": "Delete one memory by its id (the number shown as [#id]).",
            "parameters": {
                "type": "object",
                "properties": {"id": {"type": "integer", "description": "The memory id."}},
                "required": ["id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_current_time",
            "description": "Get the current date and time of the server (UTC).",
            "parameters": {"type": "object", "properties": {}},
        },
    },
]


class Agent:
    def __init__(self, cfg: Config, store: MemoryStore, llm: MiniMaxClient | None = None):
        self.cfg = cfg
        self.store = store
        self.llm = llm or MiniMaxClient(cfg)
        self._session_locks: dict = {}
        self._locks_guard = threading.Lock()

    def _session_lock(self, session_id: str) -> threading.Lock:
        with self._locks_guard:
            return self._session_locks.setdefault(session_id, threading.Lock())

    def _memory_block(self, message: str) -> tuple:
        relevant = self.store.search_memories(message, limit=self.cfg.memory_context)
        recent = self.store.list_memories(limit=5)
        seen, picked = set(), []
        for mem in relevant + recent:
            if mem["id"] not in seen:
                seen.add(mem["id"])
                picked.append(mem)
        if not picked:
            return "", []
        lines = [f"- [#{m['id']}] {m['content']}" for m in picked]
        block = (
            "\n\n## Shared long-term memory\n"
            "These memories were saved in earlier sessions (web chat or API chat). "
            "Use them when they are relevant.\n" + "\n".join(lines)
        )
        return block, [m["id"] for m in picked]

    def _run_tool(self, name: str, raw_args: str, session_id: str, channel: str) -> str:
        try:
            args = json.loads(raw_args) if raw_args else {}
            if not isinstance(args, dict):
                args = {}
        except json.JSONDecodeError:
            return "Error: tool arguments are not valid JSON."
        try:
            if name == "save_memory":
                mem_id = self.store.add_memory(
                    str(args.get("content", "")), str(args.get("tags", "")), channel, session_id
                )
                return f"Saved memory #{mem_id}."
            if name == "search_memory":
                hits = self.store.search_memories(str(args.get("query", "")), limit=10)
                if not hits:
                    return "No matching memories."
                return "\n".join(f"[#{m['id']}] {m['content']}" for m in hits)
            if name == "delete_memory":
                ok = self.store.delete_memory(int(args.get("id", 0)))
                return "Deleted." if ok else "No memory with that id."
            if name == "get_current_time":
                return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
        except (ValueError, TypeError) as exc:
            return f"Error: {exc}"
        return f"Error: unknown tool {name}."

    def chat(self, message: str, session_id: str | None = None, channel: str = "api") -> dict:
        message = (message or "").strip()
        if not message:
            raise ValueError("message is empty")
        session_id = self.store.ensure_session(session_id, channel, title=message[:80])

        with self._session_lock(session_id):
            history = [
                {"role": m["role"], "content": m["content"]}
                for m in self.store.get_messages(session_id, limit=self.cfg.max_history)
            ]
            block, memory_ids = self._memory_block(message)
            messages = [{"role": "system", "content": self.cfg.system_prompt + block}]
            messages += history
            messages.append({"role": "user", "content": message})

            tools_used = []
            reply_msg: dict = {}
            for _ in range(max(1, self.cfg.max_tool_rounds)):
                reply_msg = self.llm.chat(messages, tools=TOOLS)
                calls = reply_msg.get("tool_calls") or []
                if not calls:
                    break
                messages.append(
                    {"role": "assistant", "content": reply_msg.get("content") or "", "tool_calls": calls}
                )
                for call in calls:
                    fn = call.get("function") or {}
                    name = fn.get("name", "")
                    result = self._run_tool(name, fn.get("arguments", ""), session_id, channel)
                    tools_used.append({"name": name, "result": result})
                    messages.append({"role": "tool", "tool_call_id": call.get("id", ""), "content": result})
            else:
                # Tool round limit reached: ask for a final answer without tools.
                reply_msg = self.llm.chat(messages)

            reply = strip_thinking(reply_msg.get("content") or "") or "(no answer)"
            self.store.add_message(session_id, "user", message, channel)
            self.store.add_message(session_id, "assistant", reply, channel)

        return {
            "session_id": session_id,
            "reply": reply,
            "memories_used": memory_ids,
            "tools_used": tools_used,
        }
