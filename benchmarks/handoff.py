"""Paired follow-up. Can the planner escape an empty one-dimensional CRF search?"""
import asyncio
from pathlib import Path

from forkos.adaptive import Phase
from forkos.hybrid_bench import run_group, save
from forkos.encode_worker import trial
from forkos.adaptive_audit import misses, check

# An observed speed-oriented profile from the wide-domain synthetic switch test.
START = dict(preset="superfast", crf=28, cpu=54, threads=3, weight=100)
PHASE = Phase(index=0, checks=2, min_fps=22, min_ssim=.9959, min_bytes=1900000,
              max_bytes=3200000, max_cpu=60, max_crf=30)


async def main():
    for i in range(3):
        await run_group([PHASE], Path("results")/f"handoff-{i}", i, "qwen3:14b",
                        False, ["coordinated", "hybrid"], START)
    # Only after every trial: check whether these requirements were feasible here.
    reference = dict(preset="medium", crf=24, cpu=60, threads=2, weight=100)
    rows = []
    for _ in range(2):
        m = trial(0, reference, 10)
        m["cpu"] = m.pop("cpu_pct")
        m.pop("passed")
        m["failed"] = misses(m, dict(PHASE.model_dump(),max_mib=1024))
        rows.append(m)
    save(Path("results/witness.json"),rows)
    check(all(not m["failed"] for m in rows), "The independent feasibility check did not pass")


if __name__ == "__main__":
    asyncio.run(main())
