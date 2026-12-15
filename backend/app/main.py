"""FastAPI 앱. 실행: `uvicorn app.main:app --reload --port 8000` (backend/ 에서)."""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .api import routes_intake, routes_pipeline, routes_runs
from .config_loader import config_path as default_config_path
from .orchestrator.engine import RunManager
from .orchestrator.intake import IntakeManager
from .storage.artifact_store import ArtifactStore, runs_dir

DEFAULT_ORIGINS = ["http://localhost:5173", "http://127.0.0.1:5173"]


def create_app(*, runs_root: Path | None = None, config_path: Path | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        root = runs_root or runs_dir()
        manager = RunManager(
            artifact_store=ArtifactStore(root),
            config_path=app.state.config_path,
        )
        manager.load_existing()
        app.state.run_manager = manager
        app.state.intake_manager = IntakeManager(root / "_intake", config_path=app.state.config_path)
        yield
        await manager.shutdown()

    app = FastAPI(title="DevAgent Orchestrator", version="0.1.0", lifespan=lifespan)
    app.state.config_path = config_path or default_config_path()
    origins = os.environ.get("CORS_ORIGINS")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins.split(",") if origins else DEFAULT_ORIGINS,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(routes_pipeline.router)
    app.include_router(routes_runs.router)
    app.include_router(routes_intake.router)

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    return app


app = create_app()
