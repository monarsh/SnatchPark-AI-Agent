"""Agent loop: builds the prompt with shared memory, calls MiniMax, runs tools."""

from __future__ import annotations

import datetime
import json
import logging
import threading
import time

from .config import Config
from .llm import MiniMaxClient, split_thinking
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

    def chat(self, message: str, session_id: str | None = None, channel: str = "api",
             on_event=None) -> dict:
        """Answer one user message.

        on_event(event) gets live events (the answer is then streamed from the model):
          {"type": "session", "session_id"}            first event
          {"type": "thinking", "text"}                 a piece of the model's thinking
          {"type": "content", "text"}                  a piece of the answer
          {"type": "tool_call", "name", "arguments"}   the agent runs a tool
          {"type": "tool_result", "name", "result"}    the tool result
          {"type": "round"}                            the model is called again after tools
        """
        message = (message or "").strip()
        if not message:
            raise ValueError("message is empty")
        session_id = self.store.ensure_session(session_id, channel, title=message[:80])
        emit = on_event or (lambda event: None)
        emit({"type": "session", "session_id": session_id})

        with self._session_lock(session_id):
            history = [
                {"role": m["role"], "content": m["content"]}
                for m in self.store.get_messages(session_id, limit=self.cfg.max_history)
            ]
            block, memory_ids = self._memory_block(message)
            messages = [{"role": "system", "content": self.cfg.system_prompt + block}]
            messages += history
            messages.append({"role": "user", "content": message})

            tools_used, steps, thoughts = [], [], []
            started = time.time()

            def call_model(tools):
                router = _ThinkRouter(emit) if on_event else None
                msg = self.llm.chat(messages, tools=tools, on_delta=router.feed if router else None)
                if router:
                    router.flush()
                thinking, text = split_thinking(msg)
                if thinking:
                    thoughts.append(thinking)
                    steps.append({"type": "thinking", "text": thinking})
                return msg, text

            reply_msg, text = {}, ""
            for round_no in range(max(1, self.cfg.max_tool_rounds)):
                if round_no:
                    emit({"type": "round"})
                reply_msg, text = call_model(TOOLS)
                calls = reply_msg.get("tool_calls") or []
                if not calls:
                    break
                # Keep the raw content (with <think>) for models that use interleaved thinking.
                messages.append(
                    {"role": "assistant", "content": reply_msg.get("content") or "", "tool_calls": calls}
                )
                for call in calls:
                    fn = call.get("function") or {}
                    name, args = fn.get("name", ""), fn.get("arguments", "")
                    step = {"type": "tool_call", "name": name, "arguments": args}
                    steps.append(step)
                    emit(step)
                    result = self._run_tool(name, args, session_id, channel)
                    step = {"type": "tool_result", "name": name, "result": result}
                    steps.append(step)
                    emit(step)
                    tools_used.append({"name": name, "result": result})
                    messages.append({"role": "tool", "tool_call_id": call.get("id", ""), "content": result})
            else:
                # Tool round limit reached: ask for a final answer without tools.
                emit({"type": "round"})
                reply_msg, text = call_model(None)

            reply = text or "(no answer)"
            meta = {
                "thinking": "\n\n".join(thoughts),
                "steps": steps,
                "model": self.llm.active_model,
                "seconds": round(time.time() - started, 1),
            }
            self.store.add_message(session_id, "user", message, channel)
            self.store.add_message(session_id, "assistant", reply, channel, meta)

        return {
            "session_id": session_id,
            "reply": reply,
            "thinking": meta["thinking"],
            "steps": steps,
            "model": meta["model"],
            "seconds": meta["seconds"],
            "memories_used": memory_ids,
            "tools_used": tools_used,
        }


class _ThinkRouter:
    """Sends streamed pieces to on_event. Text inside <think>...</think> in the content goes to "thinking".

    A tag can be split over two pieces ("<thi" + "nk>"), so a possible start of a tag is kept until the next piece.
    """

    def __init__(self, emit):
        self.emit = emit
        self.in_think = False
        self.held = ""

    def _out(self, text: str) -> None:
        if text:
            self.emit({"type": "thinking" if self.in_think else "content", "text": text})

    def flush(self) -> None:
        """Send the text kept back at the end of the stream."""
        held, self.held = self.held, ""
        self._out(held)

    def feed(self, kind: str, text: str) -> None:
        if kind == "thinking":
            self.emit({"type": "thinking", "text": text})
            return
        text = self.held + text
        self.held = ""
        while text:
            tag = "</think>" if self.in_think else "<think>"
            idx = text.find(tag)
            if idx >= 0:
                self._out(text[:idx])
                self.in_think = not self.in_think
                text = text[idx + len(tag):]
                continue
            # Keep back the end of the text if it can be the start of the tag.
            keep = next((n for n in range(min(len(tag) - 1, len(text)), 0, -1) if tag.startswith(text[-n:])), 0)
            self._out(text[:len(text) - keep])
            self.held = text[len(text) - keep:]
            return
