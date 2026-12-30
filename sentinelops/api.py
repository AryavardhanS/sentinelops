"""Local dashboard and JSON API. No public or real-production integration."""
import os
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from .engine import Engine
from .lab import HttpLab, SQLiteLab, LabError
from .planners import DemoPlanner, OllamaPlanner
from .scenarios import SCENARIOS
from .store import Conflict, RunStore


class InvestigateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scenario: str
    planner: Literal["demo", "ollama"] = "demo"


class ReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action_id: str
    approved: bool
    reviewer: str = Field(min_length=1, max_length=80)


def make_planner(mode):
    if mode == "ollama":
        return OllamaPlanner(
            base_url=os.getenv("OLLAMA_URL", "http://127.0.0.1:11434"),
            model=os.getenv("OLLAMA_MODEL", "olmo2:7b"),
            timeout=float(os.getenv("OLLAMA_TIMEOUT", "120")),
        )
    return DemoPlanner()


def create_app(data_dir=None, lab=None, planner_factory=make_planner):
    directory = Path(data_dir or os.getenv("SENTINELOPS_DATA", "data"))
    directory.mkdir(parents=True, exist_ok=True)
    if lab is None:
        lab_url = os.getenv("LAB_URL")
        lab = HttpLab(lab_url) if lab_url else SQLiteLab(directory / "lab.sqlite")
    store = RunStore(directory / "runs.sqlite")
    app = FastAPI(title="SentinelOps", version="0.1.0", docs_url=None, redoc_url=None,
                  description="Local-first synthetic incident investigation lab")
    app.state.lab, app.state.store = lab, store
    static = Path(__file__).parent / "static"
    app.mount("/assets", StaticFiles(directory=static), name="assets")

    @app.middleware("http")
    async def local_origin(request: Request, call_next):
        # Prevent a remote webpage from triggering local browser writes.
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            origin = request.headers.get("origin")
            expected = f"{request.url.scheme}://{request.headers.get('host')}"
            if origin and origin != expected:
                from fastapi.responses import JSONResponse
                return JSONResponse({"detail": "Cross-origin writes are not allowed."}, status_code=403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'"
        )
        return response

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(static / "index.html")

    @app.get("/api/health")
    def health():
        return {"status": "ok", "sandbox_only": True,
                "model": os.getenv("OLLAMA_MODEL", "olmo2:7b")}

    @app.get("/api/scenarios")
    def scenarios():
        return [{"id": k, "label": v.label} for k, v in SCENARIOS.items()]

    @app.get("/api/runs")
    def runs():
        return store.list()

    @app.post("/api/runs", status_code=201)
    def investigate(body: InvestigateRequest):
        if body.scenario not in SCENARIOS:
            raise HTTPException(400, "Unknown simulation scenario")
        try:
            case_id = lab.create(body.scenario)
            engine = Engine(lab, planner_factory(body.planner))
            run = engine.investigate(case_id)
            # Scenario label is added only AFTER the agent has completed.
            run["scenario"] = body.scenario
            store.save(run)
            return run
        except LabError as exc:
            raise HTTPException(502, str(exc)) from exc

    @app.get("/api/runs/{run_id}")
    def get_run(run_id: str):
        try:
            return store.get(run_id)
        except KeyError as exc:
            raise HTTPException(404, "Run not found") from exc

    @app.post("/api/runs/{run_id}/review")
    def review(run_id: str, body: ReviewRequest):
        try:
            run = store.claim(run_id, body.action_id, body.approved, body.reviewer)
            if body.approved:
                # Never call the LLM for execution. The approval is specific to one action.
                run = Engine(lab, DemoPlanner()).remediate_and_verify(run)
                store.finish(run)
            return run
        except KeyError as exc:
            raise HTTPException(404, "Run not found") from exc
        except Conflict as exc:
            raise HTTPException(409, str(exc)) from exc
    return app
