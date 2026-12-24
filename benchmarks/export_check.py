"""One-factor check after all blind sessions. This process never loads a model."""

import asyncio
import json
import os
from pathlib import Path

from forkos.director.policy import initial, policy
from forkos.director.session import local_tools


def save(path, ack, row):
    with path.open("a") as f:
        print(json.dumps({"ack": ack, "sample": row}), file=f)


async def check():
    os.environ["FORKOS_EXPORT_TRACE"] = "683"
    path = Path("results/intervention.jsonl")
    config = initial(policy("api"), "normal")
    config.update(threads=2, preset="ultrafast")
    async with local_tools(None) as call:
        for capacity, n in [(256, 13), (16, 8), (256, 13)]:
            cfg = {**config, "cache": capacity}
            ack = await call("apply_limits", config=cfg, load="normal")
            for i in range(n):
                row = await call("sample_services")
                assert row["config"] == cfg and row["epoch"] == ack["epoch"]
                await asyncio.to_thread(save, path, ack, row)
                if i in (0, n - 1):
                    print(
                        "CHECK",
                        capacity,
                        i + 1,
                        row["metrics"]["pss_mib"],
                        row["metrics"]["p95_ms"],
                        flush=True,
                    )


if __name__ == "__main__":
    asyncio.run(check())
