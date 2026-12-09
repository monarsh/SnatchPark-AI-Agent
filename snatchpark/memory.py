"""SQLite store for sessions, messages and shared long-term memory.

All channels (web, api) use the same database, so sessions and memories are shared.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import time
import uuid

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL DEFAULT '',
    channel TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    channel TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id, id);
CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    content TEXT NOT NULL,
    tags TEXT NOT NULL DEFAULT '',
    source_channel TEXT NOT NULL DEFAULT '',
    source_session TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
"""

SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_WORD_RE = re.compile(r"\w+", re.UNICODE)
_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "do", "does", "for", "from", "how",
    "i", "in", "is", "it", "me", "my", "of", "on", "or", "the", "to", "was", "what",
    "when", "where", "who", "why", "with", "you", "your", "about", "can", "did", "have",
}


def _tokens(text: str) -> set:
    return {w for w in _WORD_RE.findall(text.lower()) if w not in _STOPWORDS and len(w) > 1}


class MemoryStore:
    def __init__(self, path: str):
        if path != ":memory:":
            folder = os.path.dirname(os.path.abspath(path))
            os.makedirs(folder, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(path, check_same_thread=False, timeout=30)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.executescript(SCHEMA)
            cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(messages)")}
            if "meta" not in cols:  # v0.6.0: thinking and steps of each answer
                self._conn.execute("ALTER TABLE messages ADD COLUMN meta TEXT NOT NULL DEFAULT ''")
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ----- sessions -----

    def ensure_session(self, session_id: str | None, channel: str, title: str = "") -> str:
        if session_id is None or session_id == "":
            session_id = uuid.uuid4().hex
        if not SESSION_ID_RE.match(session_id):
            raise ValueError("session_id must match [A-Za-z0-9_.-]{1,64}")
        now = time.time()
        with self._lock:
            row = self._conn.execute("SELECT id FROM sessions WHERE id=?", (session_id,)).fetchone()
            if row is None:
                self._conn.execute(
                    "INSERT INTO sessions(id, title, channel, created_at, updated_at) VALUES (?,?,?,?,?)",
                    (session_id, title[:80], channel, now, now),
                )
            else:
                self._conn.execute("UPDATE sessions SET updated_at=? WHERE id=?", (now, session_id))
            self._conn.commit()
        return session_id

    def session_exists(self, session_id: str) -> bool:
        with self._lock:
            row = self._conn.execute("SELECT 1 FROM sessions WHERE id=?", (session_id,)).fetchone()
        return row is not None

    def list_sessions(self, limit: int = 100) -> list:
        with self._lock:
            rows = self._conn.execute(
                "SELECT s.id, s.title, s.channel, s.created_at, s.updated_at, "
                "(SELECT COUNT(*) FROM messages m WHERE m.session_id=s.id) AS message_count "
                "FROM sessions s ORDER BY s.updated_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def delete_session(self, session_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM sessions WHERE id=?", (session_id,))
            self._conn.commit()
        return cur.rowcount > 0

    # ----- messages -----

    def add_message(self, session_id: str, role: str, content: str, channel: str,
                    meta: dict | None = None) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO messages(session_id, role, content, channel, created_at, meta) VALUES (?,?,?,?,?,?)",
                (session_id, role, content, channel, time.time(), json.dumps(meta) if meta else ""),
            )
            self._conn.commit()

    def get_messages(self, session_id: str, limit: int | None = None) -> list:
        with self._lock:
            if limit:
                rows = self._conn.execute(
                    "SELECT role, content, channel, created_at, meta FROM messages WHERE session_id=? "
                    "ORDER BY id DESC LIMIT ?",
                    (session_id, limit),
                ).fetchall()
                rows = list(reversed(rows))
            else:
                rows = self._conn.execute(
                    "SELECT role, content, channel, created_at, meta FROM messages WHERE session_id=? ORDER BY id",
                    (session_id,),
                ).fetchall()
        out = []
        for r in rows:
            item = dict(r)
            raw = item.pop("meta", "")
            try:
                meta = json.loads(raw) if raw else {}
            except ValueError:
                meta = {}
            item["thinking"] = meta.get("thinking", "")
            item["steps"] = meta.get("steps", [])
            out.append(item)
        return out

    # ----- long-term memory (shared by every session and channel) -----

    def add_memory(self, content: str, tags: str = "", channel: str = "", session_id: str = "") -> int:
        content = content.strip()
        if not content:
            raise ValueError("memory content is empty")
        with self._lock:
            dup = self._conn.execute("SELECT id FROM memories WHERE content=?", (content,)).fetchone()
            if dup is not None:
                return int(dup["id"])
            cur = self._conn.execute(
                "INSERT INTO memories(content, tags, source_channel, source_session, created_at) "
                "VALUES (?,?,?,?,?)",
                (content, tags.strip(), channel, session_id, time.time()),
            )
            self._conn.commit()
        return int(cur.lastrowid)

    def delete_memory(self, memory_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM memories WHERE id=?", (int(memory_id),))
            self._conn.commit()
        return cur.rowcount > 0

    def list_memories(self, limit: int = 500) -> list:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM memories ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def search_memories(self, query: str, limit: int = 8) -> list:
        wanted = _tokens(query)
        if not wanted:
            return []
        scored = []
        for mem in self.list_memories(limit=5000):
            have = _tokens(mem["content"] + " " + mem["tags"])
            score = len(wanted & have)
            if score:
                scored.append((score, mem["id"], mem))
        scored.sort(key=lambda t: (t[0], t[1]), reverse=True)
        return [m for _, _, m in scored[:limit]]
