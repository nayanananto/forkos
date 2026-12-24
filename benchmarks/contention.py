"""Matched, fixed-window Linux sessions. The phase schedule never enters model context."""

import asyncio
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path

from forkos.director.model import LocalModel
from forkos.director.policy import policy
from forkos.director.session import Director, local_tools

ARMS = ("adaptive", "parallel", "adaptive_parallel")
# Load, focus, min FPS, max p95 ms, max CPU %, max PSS MiB.
PHASES = (
    ("normal", "api", 140, 28, 80, 540),
    ("pipeline", "balanced", 92, 40, 84, 215),
    ("traffic", "video", 72, 22, 30, 195),
    ("cpu", "video", 44, 45, 66, 205),
)
WINDOWS = 12
WARMUP = 3
MODEL = "qwen3:14b"


def target(step):
    mode, focus, fps, latency, cpu, mem = PHASES[step]
    return mode, policy(
        focus,
        {"min_fps": fps, "max_p95_ms": latency, "max_cpu_pct": cpu, "max_pss_mib": mem},
    )


class Scenario(Director):
    """Use the normal production loop, injecting atomic goal/load changes between samples."""

    def __init__(self, path):
        self.phase = -1
        self.index = 0
        self.reset_trace = False

        @asynccontextmanager
        async def tools(distro):
            async with local_tools(distro) as call:

                async def instrument(name, **kwargs):
                    if name == "apply_limits" and self.reset_trace:
                        kwargs["reset_trace"] = True
                        self.reset_trace = False
                    return await call(name, **kwargs)

                yield instrument

        super().__init__(LocalModel(MODEL), path, factory=tools)

    async def tick(self, row):
        await super().tick(row)
        self.index += 1
        if self.index < (WARMUP if self.phase < 0 else WINDOWS):
            return
        if self.phase >= 0:
            h = list(self.history)[-WINDOWS:]
            events = [e for e in self.events if e["revision"] == self.active]
            t = next(e["time"] for e in events if e["title"] == "Priority changed")
            success = next((e for e in events if e["title"] == "Verified"), None)
            print(
                "PHASE",
                self.strategy,
                self.mode,
                "first_s",
                round(success["time"] - t, 3) if success else None,
                "actor",
                success["source"] if success else None,
                "met",
                sum(not m["failed"] for m in h),
                "tail",
                sum(not m["failed"] for m in h[-3:]),
                "errors",
                row["totals"]["errors"],
                flush=True,
            )
        self.phase += 1
        self.index = 0
        if self.phase == len(PHASES):
            await self.stop()
            return
        mode, p = target(self.phase)
        self.change(p, mode)
        self.reset_trace = True
        self.event(
            "policy",
            "Priority changed",
            "Apply workload and validated targets.",
            policy=p,
            load=mode,
            parser="fixed experiment",
        )


async def run(repeat):
    root = Path("results")
    order = ARMS[repeat - 1 :] + ARMS[: repeat - 1]
    (root / "protocol.json").write_text(
        json.dumps(
            {
                "arms": order,
                "phases": PHASES,
                "windows": WINDOWS,
                "warmup": WARMUP,
                "repeat": repeat,
                "model": MODEL,
            },
            indent=2,
        )
    )
    for arm in order:
        folder = root / arm
        folder.mkdir()
        os.environ["FORKOS_MODEL_TIMINGS"] = str(folder / "inference.ndjson")
        lab = Scenario(folder)
        print("START", repeat, arm, flush=True)
        lab.start(arm)
        await asyncio.wait_for(lab.task, timeout=285)
        if lab.stage != "offline" or lab.phase != len(PHASES):
            raise RuntimeError(f"Incomplete {arm} session")
        print("STOP", repeat, arm, flush=True)
        await asyncio.sleep(1)


if __name__ == "__main__":
    import sys

    asyncio.run(run(int(sys.argv[1])))
