"""Start the local incident console."""

import argparse
import asyncio
import os
import re
from pathlib import Path

import uvicorn

from .agent import PROJECT
from .app import Settings, create_app


def configured_key(env_file):
    if env_file is None:
        value = os.getenv("OPENAI_API_KEY")
        if value:
            return value
    paths = [env_file] if env_file is not None else [
        PROJECT / ".env.local", PROJECT / ".env",
        PROJECT.parent.parent / "work" / ".env.local", PROJECT.parent.parent / "work" / ".env",
    ]
    assignment = re.compile(r"^\s*(?:export\s+)?OPENAI_API_KEY\s*=\s*(.*?)\s*$")
    for path in paths:
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8-sig")
        for line in text.splitlines():
            match = assignment.fullmatch(line)
            if match:
                value = match.group(1).partition("#")[0].strip().strip("'\x22")
                if value:
                    return value
        raw = text.strip()
        if re.fullmatch(r"sk-[a-zA-Z0-9_-]+", raw):
            return raw
    return None


def main():
    parser = argparse.ArgumentParser(description="Run ForkOS on loopback.")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--db", type=Path, default=PROJECT / ".forkos" / "sessions.sqlite3")
    parser.add_argument("--incident-log-dir", type=Path, help="Save finished incident reports in this folder.")
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("--model", default=os.getenv("FORKOS_MODEL", "gpt-5.4-mini"))
    parser.add_argument("--scripted-only", action="store_true")
    guest = parser.add_mutually_exclusive_group()
    guest.add_argument("--wsl-distro", help="Run demo workers inside an existing WSL2 distro with Python 3.")
    guest.add_argument("--guest-local", action="store_true", help="Run demo workers on the local Linux kernel.")
    parser.add_argument("--wiremock-jar", type=Path, help="Run the report source against a standalone WireMock JAR.")
    options = parser.parse_args()
    if options.wiremock_jar and not (options.wsl_distro or options.guest_local):
        parser.error("--wiremock-jar requires a Linux guest.")
    key = None if options.scripted_only else configured_key(options.env_file)
    if options.env_file is not None and not options.scripted_only and key is None:
        parser.error("The supplied env file has no OPENAI_API_KEY entry.")
    app = create_app(Settings(db=options.db, api_key=key, model=options.model,
                              wsl_distro=options.wsl_distro, guest_local=options.guest_local,
                              wiremock_jar=options.wiremock_jar, incident_log_dir=options.incident_log_dir))
    config = uvicorn.Config(app, host="127.0.0.1", port=options.port, access_log=False)
    asyncio.run(uvicorn.Server(config).serve())


if __name__ == "__main__":
    main()
