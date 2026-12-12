"""Loopback dashboard and incident orchestration."""

import asyncio
import logging
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .agent import MCPConnection, PROJECT, investigate
from .replay import CASES

log = logging.getLogger(__name__)


@dataclass
class Settings:
    db: Path
    api_key: str | None = field(default=None, repr=False)
    model: str = "gpt-5.4-mini"
    scripted_delay: float = 0.36
    live_interval: float = 0.85
    wsl_distro: str | None = None
    guest_local: bool = False
    wiremock_jar: Path | None = None
    incident_log_dir: Path | None = None


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case: Literal["blind", "sync", "incident", "ambiguous"]
    mode: Literal["live", "demo"]
    seed: int | None = Field(default=None, ge=0, lt=2**32)


class ApplyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    recovery_id: str = Field(min_length=1, max_length=60)


class InjectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["changes", "missing", "unattributed", "report_missing_field", "report_wrong_type", "report_stale", "report_blind"]
    target: Literal["docs", "projects", "mixed"] = "mixed"
    intensity: int = Field(default=6, ge=3, le=12, strict=True)
    mode: Literal["live", "demo"]


async def scheduler(connection, interval):
    while True:
        try:
            reply = await connection.call("tick_live")
            if not reply.get("ok"):
                log.error("The live scheduler did not advance.")
        except Exception:
            log.exception("The live scheduler could not read the local runtime.")
        await asyncio.sleep(interval)


def create_app(settings):
    @asynccontextmanager
    async def lifespan(app):
        async with MCPConnection.open(settings.db.resolve(), settings.wsl_distro, settings.guest_local,
                                      settings.wiremock_jar, settings.incident_log_dir) as connection:
            app.state.connection = connection
            app.state.tasks = set()
            app.state.start_lock = asyncio.Lock()
            previous = (await connection.call("get_live")).get("view", {})
            if previous.get("active_status") in {"queued", "investigating"}:
                await connection.call("set_run_status", run_id=previous["active_run_id"], status="needs_review",
                                      detail="The console restarted during this investigation. Review the saved evidence.")
            clock = asyncio.create_task(scheduler(connection, settings.live_interval))
            try:
                yield
            finally:
                tasks = (*app.state.tasks, clock)
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)

    app = FastAPI(title="ForkOS", lifespan=lifespan)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])
    web = PROJECT / "web"

    async def host(name, **arguments):
        result = await app.state.connection.call(name, **arguments)
        if not result.get("ok"):
            message = result.get("error", "The virtual runtime refused the request.")
            raise HTTPException(404 if message == "Run not found." else 409, message)
        return result

    @app.get("/")
    async def index():
        return FileResponse(web / "index.html")

    @app.get("/style.css")
    async def stylesheet():
        return FileResponse(web / "style.css", media_type="text/css")

    @app.get("/app.js")
    async def javascript():
        return FileResponse(web / "app.js", media_type="text/javascript")

    @app.get("/api/config")
    async def config():
        return {"llm_available": bool(settings.api_key), "model": settings.model,
                "default_mode": "live" if settings.api_key else "demo", "cases": CASES}

    @app.get("/api/runs")
    async def runs():
        return {"runs": (await host("recent_runs"))["runs"]}

    async def launch(mode, start_tool, arguments, streaming=False):
        if mode == "live" and not settings.api_key:
            raise HTTPException(409, "Set OPENAI_API_KEY locally to enable Live LLM.")
        async with app.state.start_lock:
            if app.state.tasks:
                raise HTTPException(409, "An investigation is already running in this console.")
            model = settings.model if mode == "live" else "Scripted reference"
            result = await host(start_tool, **arguments, mode=mode, model=model)
            view = result["view"]
            task = asyncio.create_task(investigate(
                app.state.connection, view["id"], mode, settings.api_key, settings.model,
                settings.scripted_delay, streaming, view["control"].get("kind") == "file_input",
                blind="blind" in view,
            ))
            app.state.tasks.add(task)
            task.add_done_callback(app.state.tasks.discard)
            return view

    @app.get("/api/live")
    async def live_state():
        return (await host("get_live"))["view"]

    @app.post("/api/live/inject", status_code=201)
    async def inject(request: InjectRequest):
        return await launch(request.mode, "inject_live",
                            {"kind": request.kind, "target": request.target, "intensity": request.intensity}, True)

    @app.post("/api/runs", status_code=201)
    async def start(request: RunRequest):
        return await launch(request.mode, "start_run", {"case": request.case, "seed": request.seed})

    @app.get("/api/runs/{run_id}")
    async def get_run(run_id: str):
        return (await host("get_run", run_id=run_id))["view"]

    @app.post("/api/runs/{run_id}/apply")
    async def apply(run_id: str, request: ApplyRequest):
        return (await host("approve_recovery", run_id=run_id, recovery_id=request.recovery_id))["view"]

    @app.get("/api/runs/{run_id}/export")
    async def export(run_id: str):
        view = (await host("get_run", run_id=run_id))["view"]
        return JSONResponse(view, headers={"Content-Disposition": f'attachment; filename="forkos-{view["id"]}.json"'})

    return app
