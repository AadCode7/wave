"""Local SQLite memory for successful task strategies, without screenshots or typed secrets."""
from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _sanitize_goal(value: str) -> str:
    text = " ".join(str(value or "").split())
    # Avoid retaining text-entry payloads inside otherwise useful task goals.
    text = re.sub(r"\\b(type|enter|write|paste)\\s+(.+?)\\s+(into|in)\\s+", r"\\1 [REDACTED] \\3 ", text, flags=re.IGNORECASE)
    return text[:240]


def _tokens(value: str) -> set[str]:
    return {token for token in re.findall(r"[a-z0-9_]{3,}", str(value or "").casefold())
            if token not in {"into", "from", "with", "then", "please", "wave", "open", "click", "type"}}


class TaskMemory:
    def __init__(self, database_path: str | Path = "data/task_memory.sqlite3") -> None:
        self.path = Path(database_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS successful_tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                goal TEXT NOT NULL,
                strategy_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                success_count INTEGER NOT NULL DEFAULT 1
            )""")
            db.execute("CREATE INDEX IF NOT EXISTS idx_successful_tasks_goal ON successful_tasks(goal)")
            db.commit()

    def _connect(self):
        db = sqlite3.connect(str(self.path), timeout=5)
        db.row_factory = sqlite3.Row
        return db

    def record_success(self, goal: str, actions: list[dict[str, Any]]) -> None:
        safe_goal = _sanitize_goal(goal)
        if not safe_goal or not actions:
            return
        strategy = []
        for action in actions[:20]:
            strategy.append({
                "operation": str(action.get("operation") or "")[:50],
                "tool_id": str(action.get("tool_id") or "")[:50],
                "target_phrase": str(action.get("target_phrase") or action.get("target") or "")[:100],
                "description": _sanitize_goal(str(action.get("description") or ""))[:180],
            })
        with closing(self._connect()) as db:
            db.execute("""INSERT INTO successful_tasks(goal, strategy_json, created_at)
                          VALUES (?, ?, ?)""",
                       (safe_goal, json.dumps(strategy, ensure_ascii=False),
                        datetime.now(timezone.utc).isoformat()))
            db.commit()

    def find_similar(self, goal: str, *, limit: int = 3) -> list[dict[str, Any]]:
        query_tokens = _tokens(goal)
        if not query_tokens:
            return []
        with closing(self._connect()) as db:
            rows = db.execute("SELECT goal, strategy_json, created_at, success_count FROM successful_tasks ORDER BY id DESC LIMIT 300").fetchall()
        ranked = []
        for row in rows:
            tokens = _tokens(row["goal"])
            union = query_tokens | tokens
            score = len(query_tokens & tokens) / len(union) if union else 0.0
            if score >= 0.35:
                ranked.append({"goal": row["goal"], "strategy": json.loads(row["strategy_json"]),
                               "score": round(score, 3), "created_at": row["created_at"],
                               "success_count": row["success_count"]})
        return sorted(ranked, key=lambda item: item["score"], reverse=True)[:max(1, min(limit, 10))]
