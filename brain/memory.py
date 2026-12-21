"""轻量记忆库（SQLite）：第一阶段只负责如实记录事件，为第二阶段“长期记忆”预留接口。"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from typing import Any, Dict, List, Optional


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


class Memory:
    def __init__(self, db_path: str):
        self.db_path = db_path
        parent = os.path.dirname(os.path.abspath(db_path))
        os.makedirs(parent, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    content TEXT NOT NULL,
                    meta TEXT NOT NULL DEFAULT '{}'
                );
                CREATE INDEX IF NOT EXISTS idx_events_kind ON events(kind, id);
                CREATE TABLE IF NOT EXISTS facts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    key TEXT NOT NULL,
                    value TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT ''
                );
                """
            )
            self._conn.commit()

    def add_event(self, kind: str, content: str, meta: Optional[Dict[str, Any]] = None) -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO events(ts, kind, content, meta) VALUES (?,?,?,?)",
                (_now(), kind, content, json.dumps(meta or {}, ensure_ascii=False)),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def recent_events(self, limit: int = 50, kind: str = "") -> List[Dict[str, Any]]:
        limit = max(1, min(int(limit), 500))
        with self._lock:
            if kind:
                rows = self._conn.execute(
                    "SELECT id, ts, kind, content, meta FROM events WHERE kind=? ORDER BY id DESC LIMIT ?",
                    (kind, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT id, ts, kind, content, meta FROM events ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        out = []
        for r in rows:
            try:
                meta = json.loads(r["meta"])
            except ValueError:
                meta = {}
            out.append({"id": r["id"], "ts": r["ts"], "kind": r["kind"], "content": r["content"], "meta": meta})
        return out

    def add_fact(self, key: str, value: str, source: str = "") -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO facts(ts, key, value, source) VALUES (?,?,?,?)",
                (_now(), key, value, source),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def facts(self) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT id, ts, key, value, source FROM facts ORDER BY id DESC").fetchall()
        return [dict(r) for r in rows]

    def stats(self) -> Dict[str, Any]:
        with self._lock:
            events = self._conn.execute("SELECT COUNT(*) AS n FROM events").fetchone()["n"]
            facts = self._conn.execute("SELECT COUNT(*) AS n FROM facts").fetchone()["n"]
        return {"events": events, "facts": facts, "db": self.db_path}

    def close(self) -> None:
        with self._lock:
            self._conn.close()
