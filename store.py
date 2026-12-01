"""SQLite-backed Persistent Session Memory, Human-in-the-Loop State, and Structured JSONL Audit Logger."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from typing import Any


class PersistentStateStore:
    """Manages conversation threads by session_id, HITL approval queues, and JSONL execution logs."""

    def __init__(self, db_path: Path, jsonl_log_path: Path) -> None:
        self.db_path = db_path
        self.jsonl_log_path = jsonl_log_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.jsonl_log_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    session_id TEXT PRIMARY KEY,
                    context_json TEXT NOT NULL,
                    history_json TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'ACTIVE',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS hitl_approvals (
                    approval_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    request_id TEXT NOT NULL,
                    action_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'PENDING',
                    reviewer TEXT,
                    notes TEXT,
                    created_at TEXT NOT NULL,
                    resolved_at TEXT
                );

                CREATE TABLE IF NOT EXISTS execution_logs (
                    request_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    selected_route TEXT NOT NULL,
                    status TEXT NOT NULL,
                    record_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )

    def get_session(self, session_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM sessions WHERE session_id = ?", (session_id,)
            ).fetchone()
            if not row:
                return {
                    "session_id": session_id,
                    "context": {},
                    "history": [],
                    "status": "NEW",
                    "updated_at": None,
                }
            return {
                "session_id": row["session_id"],
                "context": json.loads(row["context_json"]),
                "history": json.loads(row["history_json"]),
                "status": row["status"],
                "updated_at": row["updated_at"],
            }

    def save_session(
        self,
        session_id: str,
        context: dict[str, Any],
        turn_entry: dict[str, Any],
        status: str = "ACTIVE",
    ) -> dict[str, Any]:
        current = self.get_session(session_id)
        merged_context = {**current["context"], **context}
        history = list(current["history"])
        history.append(turn_entry)
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO sessions (session_id, context_json, history_json, status, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    context_json = excluded.context_json,
                    history_json = excluded.history_json,
                    status = excluded.status,
                    updated_at = excluded.updated_at
                """,
                (
                    session_id,
                    json.dumps(merged_context, ensure_ascii=False),
                    json.dumps(history, ensure_ascii=False),
                    status,
                    now,
                ),
            )
        return {
            "session_id": session_id,
            "context": merged_context,
            "history": history,
            "status": status,
            "updated_at": now,
        }

    def create_hitl_approval(
        self,
        approval_id: str,
        session_id: str,
        request_id: str,
        action_type: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO hitl_approvals
                (approval_id, session_id, request_id, action_type, payload_json, status, created_at)
                VALUES (?, ?, ?, ?, ?, 'PENDING', ?)
                """,
                (
                    approval_id,
                    session_id,
                    request_id,
                    action_type,
                    json.dumps(payload, ensure_ascii=False),
                    now,
                ),
            )
        return {
            "approval_id": approval_id,
            "session_id": session_id,
            "status": "PENDING",
            "payload": payload,
        }

    def get_hitl_approval(self, approval_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM hitl_approvals WHERE approval_id = ?", (approval_id,)
            ).fetchone()
            if not row:
                return None
            return {
                "approval_id": row["approval_id"],
                "session_id": row["session_id"],
                "request_id": row["request_id"],
                "action_type": row["action_type"],
                "payload": json.loads(row["payload_json"]),
                "status": row["status"],
                "reviewer": row["reviewer"],
                "notes": row["notes"],
                "created_at": row["created_at"],
                "resolved_at": row["resolved_at"],
            }

    def resolve_hitl_approval(
        self, approval_id: str, approved: bool, reviewer: str, notes: str
    ) -> dict[str, Any] | None:
        new_status = "APPROVED" if approved else "REJECTED"
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE hitl_approvals
                SET status = ?, reviewer = ?, notes = ?, resolved_at = ?
                WHERE approval_id = ?
                """,
                (new_status, reviewer, notes, now, approval_id),
            )
        return self.get_hitl_approval(approval_id)

    def record_execution_log(self, record: dict[str, Any]) -> None:
        """Persist structured execution trace to both logs/executions.jsonl and SQLite."""
        now = datetime.now(timezone.utc).isoformat()
        enriched = {"logged_at_utc": now, **record}
        serialized = json.dumps(enriched, ensure_ascii=False)
        with self.jsonl_log_path.open("a", encoding="utf-8") as fh:
            fh.write(serialized + "\n")

        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO execution_logs
                (request_id, session_id, selected_route, status, record_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    record["request_id"],
                    record["session_id"],
                    record["selected_route"],
                    record["status"],
                    serialized,
                    now,
                ),
            )

    def get_execution_log(self, request_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT record_json FROM execution_logs WHERE request_id = ?",
                (request_id,),
            ).fetchone()
            return json.loads(row["record_json"]) if row else None

    def list_recent_logs(self, limit: int = 25) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT record_json FROM execution_logs ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [json.loads(r["record_json"]) for r in rows]
