"""Local SQLite task ledger for the QuantGrid AI organization.

The ledger records plans, state transitions and agent evidence. It is not an
execution engine: it has no broker, deployment, shell, network or secret access.
"""
from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


TASK_STATUSES = frozenset({
    "planned", "running", "blocked", "passed", "failed",
    "needs_owner_approval",
})
TRANSITIONS = {
    "planned": frozenset({"running", "blocked", "needs_owner_approval"}),
    "running": frozenset({"blocked", "passed", "failed", "needs_owner_approval"}),
    "blocked": frozenset({"running", "needs_owner_approval", "failed"}),
    "needs_owner_approval": frozenset(),
    "passed": frozenset(),
    "failed": frozenset({"planned"}),
}
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
_MAX_TEXT = 2000
_MAX_EVIDENCE = 50


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _text(value: Any, field: str, *, limit: int = _MAX_TEXT) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f"{field} must be a non-empty string of at most {limit} characters")
    return value.strip()


def _identifier(value: Any, field: str) -> str:
    result = _text(value, field, limit=128)
    if not _ID.fullmatch(result):
        raise ValueError(f"{field} contains unsupported characters")
    return result


def _evidence(value: Any) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, (list, tuple)) or len(value) > _MAX_EVIDENCE:
        raise ValueError("evidence must be a list of at most 50 references")
    result = [_text(item, "evidence item", limit=500) for item in value]
    return result


class AgentLedger:
    """Transactional local task store with append-only audit events."""

    def __init__(self, database: str | Path):
        self.database = Path(database)
        self.database.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS agent_tasks (
                    task_id TEXT PRIMARY KEY,
                    project TEXT NOT NULL,
                    title TEXT NOT NULL,
                    owner TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (status IN
                        ('planned','running','blocked','passed','failed','needs_owner_approval')),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS agent_task_events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id TEXT NOT NULL REFERENCES agent_tasks(task_id),
                    actor TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    from_status TEXT,
                    to_status TEXT,
                    summary TEXT NOT NULL,
                    evidence_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_agent_task_events_task
                    ON agent_task_events(task_id, event_id);
                """
            )

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.database), timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    @staticmethod
    def _task(row: sqlite3.Row) -> dict[str, Any]:
        return dict(row)

    def create_task(
        self, *, task_id: str, project: str, title: str, owner: str
    ) -> dict[str, Any]:
        task_id = _identifier(task_id, "task_id")
        project = _identifier(project, "project")
        title = _text(title, "title")
        owner = _identifier(owner, "owner")
        now = _now()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute(
                "SELECT * FROM agent_tasks WHERE task_id = ?", (task_id,)
            ).fetchone()
            if existing:
                if (existing["project"], existing["title"], existing["owner"]) != (
                    project, title, owner
                ):
                    raise ValueError("task_id already exists with different task details")
                return self._task(existing)
            conn.execute(
                """INSERT INTO agent_tasks
                   (task_id, project, title, owner, status, created_at, updated_at)
                   VALUES (?, ?, ?, ?, 'planned', ?, ?)""",
                (task_id, project, title, owner, now, now),
            )
            conn.execute(
                """INSERT INTO agent_task_events
                   (task_id, actor, event_type, from_status, to_status,
                    summary, evidence_json, created_at)
                   VALUES (?, ?, 'task_created', NULL, 'planned', ?, '[]', ?)""",
                (task_id, owner, "Task created", now),
            )
            row = conn.execute(
                "SELECT * FROM agent_tasks WHERE task_id = ?", (task_id,)
            ).fetchone()
            return self._task(row)

    def transition(
        self, *, task_id: str, to_status: str, actor: str, summary: str,
        evidence: list[str] | tuple[str, ...] | None = None,
    ) -> dict[str, Any]:
        task_id = _identifier(task_id, "task_id")
        actor = _identifier(actor, "actor")
        to_status = _text(to_status, "to_status", limit=64)
        summary = _text(summary, "summary")
        if to_status not in TASK_STATUSES:
            raise ValueError("unknown task status")
        refs = _evidence(evidence)
        if to_status == "passed" and not refs:
            raise ValueError("passed status requires at least one evidence reference")
        now = _now()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM agent_tasks WHERE task_id = ?", (task_id,)
            ).fetchone()
            if row is None:
                raise KeyError(task_id)
            old_status = row["status"]
            if to_status not in TRANSITIONS[old_status]:
                raise ValueError(f"invalid task transition: {old_status} -> {to_status}")
            conn.execute(
                "UPDATE agent_tasks SET status = ?, updated_at = ? WHERE task_id = ?",
                (to_status, now, task_id),
            )
            conn.execute(
                """INSERT INTO agent_task_events
                   (task_id, actor, event_type, from_status, to_status,
                    summary, evidence_json, created_at)
                   VALUES (?, ?, 'status_transition', ?, ?, ?, ?, ?)""",
                (task_id, actor, old_status, to_status, summary,
                 json.dumps(refs, separators=(",", ":")), now),
            )
            updated = conn.execute(
                "SELECT * FROM agent_tasks WHERE task_id = ?", (task_id,)
            ).fetchone()
            return self._task(updated)

    def record_agent_result(
        self, *, task_id: str, agent_id: str, summary: str,
        evidence: list[str] | tuple[str, ...] | None = None,
        outcome: str = "reported",
    ) -> dict[str, Any]:
        task_id = _identifier(task_id, "task_id")
        agent_id = _identifier(agent_id, "agent_id")
        summary = _text(summary, "summary")
        outcome = _text(outcome, "outcome", limit=64)
        refs = _evidence(evidence)
        now = _now()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute(
                "SELECT 1 FROM agent_tasks WHERE task_id = ?", (task_id,)
            ).fetchone() is None:
                raise KeyError(task_id)
            cursor = conn.execute(
                """INSERT INTO agent_task_events
                   (task_id, actor, event_type, from_status, to_status,
                    summary, evidence_json, created_at)
                   VALUES (?, ?, 'agent_result', NULL, NULL, ?, ?, ?)""",
                (task_id, agent_id, f"{outcome}: {summary}",
                 json.dumps(refs, separators=(",", ":")), now),
            )
            return {
                "event_id": cursor.lastrowid,
                "task_id": task_id,
                "agent_id": agent_id,
                "outcome": outcome,
                "evidence": refs,
                "created_at": now,
            }

    def list_tasks(self, *, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 200:
            raise ValueError("limit must be between 1 and 200")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValueError("offset must be a non-negative integer")
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM agent_tasks ORDER BY updated_at DESC, task_id LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
            return [self._task(row) for row in rows]

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        task_id = _identifier(task_id, "task_id")
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM agent_tasks WHERE task_id = ?", (task_id,)
            ).fetchone()
            return self._task(row) if row else None

    def list_events(self, task_id: str) -> list[dict[str, Any]]:
        task_id = _identifier(task_id, "task_id")
        with self._connect() as conn:
            rows = conn.execute(
                """SELECT event_id, task_id, actor, event_type, from_status,
                          to_status, summary, evidence_json, created_at
                   FROM agent_task_events WHERE task_id = ? ORDER BY event_id""",
                (task_id,),
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["evidence"] = json.loads(item.pop("evidence_json"))
            result.append(item)
        return result
