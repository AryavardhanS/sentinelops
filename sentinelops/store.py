"""SQLite audit trail with atomic, one-time approval claims."""
import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .engine import event


class Conflict(RuntimeError):
    pass


class RunStore:
    def __init__(self, db):
        self.db = str(db)
        Path(self.db).parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS runs (
                id TEXT PRIMARY KEY, created_at TEXT NOT NULL, status TEXT NOT NULL,
                data TEXT NOT NULL)""")

    @contextmanager
    def connect(self):
        conn = sqlite3.connect(self.db, timeout=10)
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def save(self, run):
        with self.connect() as conn:
            conn.execute("INSERT INTO runs VALUES (?, ?, ?, ?)", (
                run["id"], run["created_at"], run["status"], json.dumps(run)))

    def get(self, run_id):
        with self.connect() as conn:
            row = conn.execute("SELECT data FROM runs WHERE id=?", (run_id,)).fetchone()
        if row is None:
            raise KeyError(run_id)
        return json.loads(row[0])

    def list(self, limit=50):
        with self.connect() as conn:
            rows = conn.execute("SELECT data FROM runs ORDER BY created_at DESC, rowid DESC LIMIT ?",
                                (limit,)).fetchall()
        return [json.loads(row[0]) for row in rows]

    def claim(self, run_id, action_id, approve, reviewer):
        """Only one request can transition awaiting_approval -> applying/rejected."""
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT data,status FROM runs WHERE id=?", (run_id,)).fetchone()
            if row is None:
                raise KeyError(run_id)
            run = json.loads(row[0])
            if row[1] != "awaiting_approval":
                raise Conflict("Run is no longer awaiting approval.")
            if not run.get("action") or run["action"]["id"] != action_id:
                raise Conflict("Approval must match the proposed action.")
            run["status"] = "applying" if approve else "rejected"
            event(run, "approval", "Sandbox action approved." if approve else "Sandbox action rejected.",
                  reviewer=reviewer, action_id=action_id)
            conn.execute("UPDATE runs SET data=?,status=? WHERE id=?",
                         (json.dumps(run), run["status"], run_id))
            return run

    def finish(self, run):
        with self.connect() as conn:
            updated = conn.execute("UPDATE runs SET data=?,status=? WHERE id=? AND status='applying'",
                                   (json.dumps(run), run["status"], run["id"]))
            if updated.rowcount != 1:
                raise Conflict("Run is no longer applying.")
