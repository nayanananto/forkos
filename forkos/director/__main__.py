import argparse
import os
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .routes import mount


def create_dashboard(path, distro=None, model="qwen2.5:3b"):
    @asynccontextmanager
    async def lifespan(app):
        try:
            yield
        finally:
            await app.state.director.stop(wait=True)

    app = FastAPI(lifespan=lifespan)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
    mount(app, path, distro, model)

    @app.get("/")
    async def index():
        return RedirectResponse("/control")

    return app


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8770)
    parser.add_argument("--wsl-distro", default="Ubuntu" if os.name == "nt" else None)
    parser.add_argument("--model", default="qwen2.5:3b")
    parser.add_argument("--logs", type=Path, default=Path(".forkos/director"))
    opts = parser.parse_args()
    uvicorn.run(
        create_dashboard(opts.logs, opts.wsl_distro, opts.model),
        host="127.0.0.1",
        port=opts.port,
        access_log=False,
    )
