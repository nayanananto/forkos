"""Unseen Linux workload with late escalation. The model never sees the runner."""

import asyncio
import json
import os
import sys
from pathlib import Path

from forkos.director.model import LocalModel
from forkos.director.policy import policy
from forkos.director.session import Director

SEEDS = (32, 182, 683)
WINDOWS = 44 if os.getenv("FORKOS_LONG_EXPORTS") == "1" else 26
MODEL = "qwen3:14b"
GOAL = policy(
    "api", {"min_fps": 28, "max_p95_ms": 125, "max_cpu_pct": 85, "max_pss_mib": 310}
)


class Observed(LocalModel):
    """Capture the actual model boundary without modifying either prompt."""

    async def complete(self, system, context, schema):
        self.log("model_input", system=system, context=context, schema=schema)
        result = await super().complete(system, context, schema)
        self.log("model_output", result=result)
        if os.getenv("FORKOS_CONTROLLED") == "1":
            print("REPLY", result, flush=True)
        return result


class FixedSession(Director):
    async def tick(self, row):
        await super().tick(row)
        sample = self.history[-1]
        if row["seq"] in (1, 5, 10, 15, 20, 26, 30, 35, 40):
            print(
                "SAMPLE",
                self.strategy,
                row["seq"],
                "PSS",
                row["metrics"]["pss_mib"],
                "failed",
                sample["failed"],
                flush=True,
            )
        if row["seq"] == WINDOWS:
            await self.stop()


async def run(repeat):
    seed = SEEDS[repeat - 1]
    assisted = "hypothesis" if os.getenv("FORKOS_HYPOTHESES") == "1" else "escalate"
    if os.getenv("FORKOS_CONTROLLED") == "1":
        assisted = "controlled"
    arms = [("adaptive", seed), (assisted, seed)]
    if repeat == 2:
        arms.reverse()
        arms.append((assisted, 0))
    root = Path("results")
    (root / "protocol.json").write_text(
        json.dumps(
            {"arms": arms, "goal": GOAL, "windows": WINDOWS, "model": MODEL}, indent=2
        )
    )
    for arm, stream in arms:
        label = arm if stream else "control"
        path = root / label
        path.mkdir()
        os.environ["FORKOS_EXPORT_TRACE"] = str(stream)
        os.environ["FORKOS_MODEL_TIMINGS"] = str(path / "inference.ndjson")
        model = Observed(MODEL)
        # Counterbalance presentation across pairs without disclosing trial IDs.
        model.reverse_candidates = repeat == 2
        lab = FixedSession(model, path)
        model.log = lab.record
        print("START", repeat, label, flush=True)
        lab.start(arm)
        # Initialize the common policy before the scheduled worker coroutine runs.
        lab.policy = GOAL
        lab.event(
            "policy",
            "Priority changed",
            "Apply validated limits.",
            policy=GOAL,
            load="normal",
        )
        await asyncio.wait_for(lab.task, timeout=220)
        if lab.stage != "offline" or len(lab.history) != WINDOWS:
            raise RuntimeError(f"Incomplete session {label}")
        tail = list(lab.history)[-5:]
        print(
            "END",
            repeat,
            label,
            "last5",
            sum(not m["failed"] for m in tail),
            "reviews",
            sum(e["title"] == "LLM intervention" for e in lab.events),
            "actions",
            [
                e["detail"]["changes"]
                for e in lab.events
                if e["source"] == "llm" and e["title"] == "Settings applied"
            ],
            "PSS",
            [s["metrics"]["pss_mib"] for s in tail],
            flush=True,
        )
        await asyncio.sleep(1)


if __name__ == "__main__":
    asyncio.run(run(int(sys.argv[1])))
