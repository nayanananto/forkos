"""Loopback API shared by the main app and the standalone director."""

from pathlib import Path
from urllib.parse import urlsplit

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from .model import LocalModel
from .session import Director

WEB = Path(__file__).resolve().parents[2] / "web"


class RequestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: str = Field(default="", max_length=320)


def mount(app, folder, distro=None, model="qwen2.5:3b"):
    lab = Director(LocalModel(model), folder, distro)
    app.state.director = lab

    @app.get("/control")
    async def control():
        return FileResponse(WEB / "control.html", headers={"Cache-Control": "no-store"})

    @app.get("/control.js")
    async def script():
        return FileResponse(WEB / "control.js", media_type="text/javascript")

    @app.get("/control.css")
    async def css():
        return FileResponse(WEB / "control.css", media_type="text/css")

    @app.get("/api/control")
    async def state():
        return lab.view()

    @app.get("/control/recorded")
    async def recorded():
        return FileResponse(
            WEB / "recorded.html", headers={"Cache-Control": "no-store"}
        )

    @app.get("/api/control/readiness")
    async def readiness():
        return await lab.model.availability()

    @app.get("/api/control/log")
    async def log():
        if not lab.run_id:
            raise HTTPException(404, "Start a session first.")
        return FileResponse(
            lab.path / (lab.run_id + ".jsonl"),
            filename="ForkOS-" + lab.run_id[:8] + ".jsonl",
        )

    @app.post("/api/control/{command}")
    async def action(command: str, body: RequestBody, request: Request):
        origin = request.headers.get("origin")
        if (
            origin and urlsplit(origin).netloc != request.headers.get("host")
        ) or request.headers.get("sec-fetch-site") == "cross-site":
            raise HTTPException(403, "Use the local dashboard.")
        try:
            if command == "start":
                lab.start(body.value or "hybrid")
            elif command == "stop":
                await lab.stop()
            elif command == "priority":
                await lab.instruct(body.value)
            elif command == "load":
                lab.inject(body.value)
            elif command == "review":
                lab.ask()
            else:
                raise HTTPException(404, "Unknown operation.")
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        return lab.view()

    return lab
