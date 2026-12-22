"""Run matched FFmpeg experiments on one Linux host using separate MCP sessions."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import time
import sys

from classic_feedback import Cold, Warm
from .adaptive import Adaptive, Phase, MCPConnection, TaskLog
from .adaptive_audit import audit, check, misses
from .adaptive_stream import Stream, experience
from .hybrid import Hybrid, HybridStream, Coordinated, CoordinatedStream


ARMS = {"classic": (Cold, Warm), "assisted": (Adaptive, Stream), "hybrid": (Hybrid, HybridStream),
        "coordinated": (Coordinated, CoordinatedStream)}


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")


async def run_one(folder, policy, schedule, model, seed, previous=None, starting_profile=None):
    folder.mkdir(parents=True, exist_ok=False)
    db = folder / "session.sqlite3"
    cold, warm = ARMS[policy]
    async with MCPConnection.open(db, guest_local=True) as conn:
        if previous is None:
            save(folder / "schedule.json", [p.model_dump() for p in schedule])
            session = cold(conn, TaskLog(db), {"classic":"bisection", "coordinated":"coordinated"}.get(policy,model),
                           schedule, folder)
        else:
            session = warm(conn, TaskLog(db), folder, *experience(previous, allow_empty=True), "adaptive")
        session.seed = seed
        session.starting_profile = starting_profile
        await session.start()
        await session.task
        state = session.state
        state.update(elapsed=round(time.monotonic()-session.t0, 2), arm=policy, seed=seed)
        # Export benchmark data only. No SQLite state, environment or arbitrary host logs.
        save(folder / "agent.json", {k:state[k] for k in (
            "id model platform input_hash active status inferences calls tokens windows elapsed phases "
            "segments jobs parent arm seed").split() if k in state})
        check(state["status"] in ("completed", "needs_review") and
              len(state["segments"]) == sum(p.checks for p in session.schedule), state["summary"])
        check(all(misses(r["sample"], r["goal"]) == r["failed"] for r in state["segments"]), "score")
        if policy in ("classic", "coordinated"):
            check(state["inferences"] == 0, "Unexpected inference")
        print("FINISHED", folder, state["summary"], state["elapsed"], state["inferences"], flush=True)
        if previous is None:
            audit(folder)


async def run_group(schedule, folder, repeat, model, replay, arms, starting_profile=None):
    check(1 <= len(schedule) <= 8, "invalid schedule")
    order = list(arms)
    if repeat % (2 * len(order)) >= len(order):
        order.reverse()
    n = repeat % len(order)
    order = order[n:] + order[:n]
    seed = 42 + 101 * repeat
    folder.mkdir(parents=True, exist_ok=False)
    save(folder / "design.json", dict(order=order, seed=seed, replay=replay, repeat=repeat, model=model,
                                      starting_profile=starting_profile,
                                      phases=[p.model_dump() for p in schedule]))
    for arm in order:
        await run_one(folder / arm, arm, schedule, model, seed, starting_profile=starting_profile)
    if replay:
        for arm in reversed(order):
            await run_one(folder / (arm + "-stream"), arm, schedule, model, seed, folder / arm)
    from .hybrid_audit import verify_group
    save(folder / "summary.json", verify_group(folder))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("schedule", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--repeat", type=int, default=0)
    parser.add_argument("--model", default="qwen3:14b")
    parser.add_argument("--replay", action="store_true")
    parser.add_argument("--max-crf", type=int, choices=(24,30))
    parser.add_argument("--arms", nargs="+", choices=list(ARMS), default=list(ARMS))
    args = parser.parse_args()
    if not sys.platform.startswith("linux"):
        parser.error("Run on a Linux host with a delegated user cgroup and staged FFmpeg fixture.")
    if len(set(args.arms)) != len(args.arms) or args.repeat < 0:
        parser.error("Use distinct arms and a non-negative repeat index.")
    os.environ.pop("OPENAI_API_KEY", None)
    recipe = [Phase.model_validate(p) for p in json.loads(args.schedule.read_text())]
    if args.max_crf is not None:
        recipe = [p.model_copy(update={"max_crf":args.max_crf}) for p in recipe]
    asyncio.run(run_group(recipe, args.output, args.repeat, args.model, args.replay, args.arms))
