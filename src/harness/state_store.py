import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List


class SQLiteStateStore:
    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._conn() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS sessions (
                    session_id TEXT PRIMARY KEY,
                    user_message TEXT NOT NULL,
                    skill_version TEXT NOT NULL,
                    status TEXT NOT NULL,
                    total_steps INTEGER NOT NULL DEFAULT 0,
                    total_cost_usd REAL NOT NULL DEFAULT 0.0,
                    final_answer TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS session_steps (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    step_num INTEGER NOT NULL,
                    agent_name TEXT NOT NULL,
                    action_type TEXT NOT NULL,
                    detail_json TEXT NOT NULL,
                    cost_usd REAL NOT NULL DEFAULT 0.0,
                    latency_ms REAL NOT NULL DEFAULT 0.0,
                    created_at TEXT NOT NULL
                )
            """)
            # 存檔點：每個 Worker 的完整對話、用量與狀態，用來從斷點續跑
            conn.execute("""
                CREATE TABLE IF NOT EXISTS checkpoints (
                    session_id TEXT NOT NULL,
                    worker_index INTEGER NOT NULL,
                    agent_name TEXT NOT NULL,
                    skill_name TEXT NOT NULL,
                    status TEXT NOT NULL,
                    state_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (session_id, worker_index)
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    agent_name TEXT NOT NULL,
                    tool_name TEXT NOT NULL,
                    arguments_json TEXT NOT NULL,
                    risk_level TEXT NOT NULL,
                    decision TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
            """)

    def upsert_session(
        self,
        session_id: str,
        user_message: str,
        skill_version: str,
        status: str,
        total_steps: int = 0,
        total_cost_usd: float = 0.0,
        final_answer: str | None = None,
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO sessions (
                    session_id, user_message, skill_version, status,
                    total_steps, total_cost_usd, final_answer, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    status=excluded.status,
                    total_steps=excluded.total_steps,
                    total_cost_usd=excluded.total_cost_usd,
                    final_answer=excluded.final_answer,
                    updated_at=excluded.updated_at
                """,
                (
                    session_id, user_message, skill_version, status,
                    total_steps, total_cost_usd, final_answer, now, now,
                ),
            )

    def append_step(
        self,
        session_id: str,
        step_num: int,
        agent_name: str,
        action_type: str,
        detail: Dict[str, Any],
        cost_usd: float = 0.0,
        latency_ms: float = 0.0,
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO session_steps (
                    session_id, step_num, agent_name, action_type,
                    detail_json, cost_usd, latency_ms, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id, step_num, agent_name, action_type,
                    json.dumps(detail, ensure_ascii=False), cost_usd, latency_ms, now,
                ),
            )

    def append_audit(
        self,
        session_id: str,
        agent_name: str,
        tool_name: str,
        arguments: Dict[str, Any],
        risk_level: str,
        decision: str,
        reason: str,
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO audit_logs (
                    session_id, agent_name, tool_name, arguments_json,
                    risk_level, decision, reason, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id, agent_name, tool_name,
                    json.dumps(arguments, ensure_ascii=False),
                    risk_level, decision, reason, now,
                ),
            )

    def save_checkpoint(self, session_id: str, worker_index: int, state: Dict[str, Any]) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO checkpoints (session_id, worker_index, agent_name, skill_name, status, state_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id, worker_index) DO UPDATE SET
                    status=excluded.status, state_json=excluded.state_json, updated_at=excluded.updated_at
                """,
                (session_id, worker_index, state["agent_name"], state["skill_name"], state["status"],
                 json.dumps(state, ensure_ascii=False), now),
            )

    def load_checkpoints(self, session_id: str) -> List[Dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT state_json FROM checkpoints WHERE session_id = ? ORDER BY worker_index", (session_id,)
            ).fetchall()
        return [json.loads(r["state_json"]) for r in rows]

    def get_session(self, session_id: str) -> Dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
        return dict(row) if row else None

    def get_session_history(self, session_id: str) -> Dict[str, Any] | None:
        with self._conn() as conn:
            s_row = conn.execute("SELECT * FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
            if not s_row:
                return None
            steps = conn.execute("SELECT * FROM session_steps WHERE session_id = ? ORDER BY id ASC", (session_id,)).fetchall()
            audits = conn.execute("SELECT * FROM audit_logs WHERE session_id = ? ORDER BY id ASC", (session_id,)).fetchall()
        return {
            "session": dict(s_row),
            "steps": [{**dict(r), "detail": json.loads(r["detail_json"])} for r in steps],
            "audit_logs": [{**dict(r), "arguments": json.loads(r["arguments_json"])} for r in audits],
        }

    def list_recent_sessions(self, limit: int = 20) -> List[Dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute("SELECT * FROM sessions ORDER BY updated_at DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    def list_audit_logs(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute("SELECT * FROM audit_logs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [{**dict(r), "arguments": json.loads(r["arguments_json"])} for r in rows]
