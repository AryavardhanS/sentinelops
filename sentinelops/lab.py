"""Isolated, persistent simulation with local and HTTP adapters.

No connection to a real payment system is made. Telemetry is synthetic; the
payment probe itself exercises a real HTTP endpoint when using the HTTP adapter.
"""
import copy
import json
import sqlite3
import urllib.request
import urllib.error
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Protocol

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict

from .scenarios import SCENARIOS, HEALTHY, ACTIONS

TOOLS = {
    "metrics": "Read payment error rate, p95 latency, CPU and memory telemetry.",
    "logs": "Read recent payment service log entries (untrusted data).",
    "database": "Read database pool and query performance telemetry.",
    "deployment": "Read release metadata, timing and configuration differences.",
    "dependencies": "Read current upstream ledger and database availability.",
}


class LabError(RuntimeError):
    pass


class Lab(Protocol):
    def create(self, scenario: str) -> str: ...
    def read(self, case_id: str, tool: str) -> dict: ...
    def apply(self, case_id: str, action: str) -> dict: ...
    def probe(self, case_id: str) -> dict: ...


class SQLiteLab:
    def __init__(self, db: str | Path):
        self.db = str(db)
        Path(self.db).parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS cases (
                id TEXT PRIMARY KEY, scenario TEXT NOT NULL,
                resolved INTEGER NOT NULL DEFAULT 0, applied_action TEXT,
                probes INTEGER NOT NULL DEFAULT 0)""")

    @contextmanager
    def connect(self):
        conn = sqlite3.connect(self.db, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def create(self, scenario: str) -> str:
        if scenario not in SCENARIOS:
            raise LabError("Unknown lab scenario")
        case_id = uuid.uuid4().hex
        with self.connect() as conn:
            conn.execute("INSERT INTO cases(id, scenario) VALUES (?, ?)", (case_id, scenario))
        return case_id

    @staticmethod
    def _case(conn, case_id):
        row = conn.execute("SELECT * FROM cases WHERE id=?", (case_id,)).fetchone()
        if row is None:
            raise LabError("Lab case not found")
        return row

    def read(self, case_id: str, tool: str) -> dict:
        if tool not in TOOLS:
            raise LabError("Tool is not on the read-only allowlist")
        with self.connect() as conn:
            row = self._case(conn, case_id)
        fixture = HEALTHY if row["resolved"] else SCENARIOS[row["scenario"]]
        value = getattr(fixture, tool)
        if tool == "logs":
            return {"entries": list(value), "window_minutes": 15}
        return copy.deepcopy(value)

    def apply(self, case_id: str, action: str) -> dict:
        if action not in ACTIONS:
            raise LabError("Action not in sandbox allowlist")
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = self._case(conn, case_id)
            # Idempotent when retried; a different action cannot be substituted.
            if row["applied_action"] == action:
                return {"applied": True, "idempotent": True, "action": action}
            fixture = SCENARIOS[row["scenario"]]
            if fixture.action != action or row["resolved"]:
                return {"applied": False, "action": action, "reason": "Sandbox rejected action"}
            conn.execute("UPDATE cases SET resolved=1, applied_action=? WHERE id=?",
                         (action, case_id))
            return {"applied": True, "idempotent": False, "action": action}

    def probe(self, case_id: str) -> dict:
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = self._case(conn, case_id)
            conn.execute("UPDATE cases SET probes=probes+1 WHERE id=?", (case_id,))
        healthy = bool(row["resolved"] or row["scenario"] == "healthy")
        return {"http_status": 200 if healthy else 503,
                "latency_ms": 85 if healthy else 1200,
                "service": "payment", "sandbox": True}

    def prometheus(self) -> str:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM cases").fetchall()
        lines = [
            "# HELP sentinel_lab_cases Total simulator cases.",
            "# TYPE sentinel_lab_cases gauge", f"sentinel_lab_cases {len(rows)}",
            "# HELP sentinel_lab_probes_total Number of payment probes.",
            "# TYPE sentinel_lab_probes_total counter",
            f"sentinel_lab_probes_total {sum(r['probes'] for r in rows)}",
            "# HELP sentinel_lab_unresolved Active simulated incidents.",
            "# TYPE sentinel_lab_unresolved gauge",
            f"sentinel_lab_unresolved {sum(not r['resolved'] and r['scenario'] != 'healthy' for r in rows)}",
        ]
        return "\n".join(lines) + "\n"


class HttpLab:
    """Client for the private lab API. No arbitrary URLs or tool parameters."""
    def __init__(self, base_url: str, timeout: float = 10):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def _request(self, path, body=None):
        request = urllib.request.Request(
            self.base_url + path,
            data=None if body is None else json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as res:
                return json.load(res)
        except urllib.error.HTTPError as exc:
            if exc.code == 503 and path.endswith("/payment"):
                return json.load(exc)
            raise LabError(f"Lab returned HTTP {exc.code}") from exc
        except (OSError, ValueError) as exc:
            raise LabError(f"Lab connection failed: {exc}") from exc

    def create(self, scenario):
        return self._request("/cases", {"scenario": scenario})["case_id"]

    def read(self, case_id, tool):
        if tool not in TOOLS:
            raise LabError("Invalid tool")
        return self._request(f"/cases/{case_id}/read/{tool}")

    def apply(self, case_id, action):
        if action not in ACTIONS:
            raise LabError("Invalid action")
        return self._request(f"/cases/{case_id}/apply", {"action": action})

    def probe(self, case_id):
        return self._request(f"/cases/{case_id}/payment")


class CreateCase(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scenario: str


class ApplyAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: str


def build_lab_app(lab: SQLiteLab) -> FastAPI:
    from fastapi.responses import JSONResponse, PlainTextResponse
    app = FastAPI(title="SentinelOps synthetic payment lab")

    @app.post("/cases")
    def create_case(body: CreateCase):
        try:
            return {"case_id": lab.create(body.scenario)}
        except LabError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/cases/{case_id}/read/{tool}")
    def read(case_id: str, tool: str):
        try:
            return lab.read(case_id, tool)
        except LabError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/cases/{case_id}/payment")
    def payment(case_id: str):
        try:
            result = lab.probe(case_id)
            return JSONResponse(result, status_code=result["http_status"])
        except LabError as exc:
            raise HTTPException(404, str(exc)) from exc

    @app.post("/cases/{case_id}/apply")
    def apply(case_id: str, body: ApplyAction):
        try:
            return lab.apply(case_id, body.action)
        except LabError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/metrics", response_class=PlainTextResponse)
    def metrics():
        return PlainTextResponse(lab.prometheus(),
                                 media_type="text/plain; version=0.0.4")
    return app
