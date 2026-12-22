"""Reorder a cold experiment into a continuous job stream. Count the first job after every switch."""
import argparse
import asyncio
import json
import os
import sys
import time
from collections import Counter
from pathlib import Path

from .adaptive import Adaptive, Phase, controls, EncodingProposal
from .adaptive_audit import audit, check, misses
from .agent import MCPConnection
from .harness import ToolError
from .task_log import TaskLog


def contract(p):
    return tuple(sorted(p.model_dump(exclude={"checks"}).items()))


def interleave(schedule):
    """Serve the most frequent remaining request, avoiding adjacent repeats where possible."""
    counts = Counter()
    jobs = {}
    for p in schedule:
        key = contract(p)
        counts[key] += p.checks
        jobs[key] = p.model_copy(update={"checks": 1})
    last = None
    while counts:
        choices = [k for k in counts if k != last] or list(counts)
        last = max(choices, key=counts.get)
        counts[last] -= 1
        if not counts[last]:
            del counts[last]
        yield jobs[last]


def experience(folder, *, allow_empty=False):
    """Accept only verified, clean results. Keep the workload and machine identity with them."""
    audit(folder)
    state = json.loads((folder / "agent.json").read_text(encoding="utf8"))
    schedule = [Phase.model_validate(p) for p in json.loads((folder / "schedule.json").read_text())]
    profiles = {}
    for phase, p in zip(state["phases"], schedule):
        results = [r for r in state["segments"] if r["phase_id"] == phase["phase_id"]]
        if phase["verified"] and all(not r["failed"] for r in results):
            c = phase["config"]
            if not c["cpu"] or c["cpu"] > p.max_cpu:
                continue
            EncodingProposal(**c, reason="Revalidate a recorded profile")
            check(c["crf"] <= p.max_crf, "Profile outside CRF range")
            profiles[contract(p)] = controls(c)
    check(allow_empty or bool(profiles), "Need at least one verified capped profile to freeze")
    return state, list(interleave(schedule)), profiles


class Stream(Adaptive):
    def __init__(self, connection, journal, folder, history, stream, profiles, policy):
        super().__init__(connection, journal, history["model"], stream, folder)
        self.identity = (history["input_hash"], history["platform"])
        self.profiles = dict(profiles)
        self.frozen = next(iter(profiles.values()), None)
        check(policy != "fixed" or self.frozen is not None, "No verified profile to freeze")
        self.policy = policy
        self.state.update(parent=history["id"], policy=policy, jobs=[])

    async def encode_series(self):
        s = self.state
        if (s["input_hash"], s["platform"]) != self.identity:
            raise ToolError("Workload or platform changed. Collect fresh experience.")
        for i, p in enumerate(self.schedule, 1):
            self.phase, self.clip, self.seconds = i, p.index, 10
            self.rule, self.docs, self.rejected, self.observed, self.earlier = None, None, [], [], []
            s["goal"] = dict(self.goal(), **dict(contract(p)))
            s["goal"].pop("index")
            key = contract(p)
            self.stage = "job"
            start = time.monotonic()
            cfg = self.frozen if self.policy == "fixed" else self.profiles.get(key)
            source = self.policy if cfg else "cold"
            changed = bool(cfg and cfg != s["config"])
            if changed:
                await self.change(cfg, "Apply a verified profile before the next job.")
            decision = round(1000 * (time.monotonic() - start), 3)
            row = await self.sample()
            check(row["failed"] == misses(row["sample"], s["goal"]), "score mismatch")
            row.update(phase_id=i, goal=s["goal"])
            s["segments"].append(row)
            job = dict(number=i, changed=changed, source=source, index=p.index,
                       control_ms=decision, seconds=round(time.monotonic()-start, 3),
                       failed=row["failed"], config=row["config"])
            s["jobs"].append(job)
            self.log_event("delivered", **job)
            self.journal.save(s)
            if row["failed"] and self.policy != "fixed":
                self.profiles.pop(key, None)
                self.stage = "probe"
                if i < len(self.schedule) and await self.episode(measured=row):
                    if s["config"]["cpu"] and s["config"]["cpu"] <= p.max_cpu:
                        self.profiles[key] = s["config"]
        passed = sum(not j["failed"] for j in s["jobs"])
        total = len(s["jobs"])
        return "completed" if total == passed else "needs_review", f"{passed}/{total} jobs passed."


async def paired(folder, out, order):
    history, stream, profiles = experience(folder)
    out.mkdir(parents=True, exist_ok=False)
    results = {}
    for policy in order:
        path = out / policy
        path.mkdir()
        db = path / "session.sqlite3"
        async with MCPConnection.open(db, guest_local=True) as conn:
            run = Stream(conn, TaskLog(db), path, history, stream, profiles, policy)
            await run.start()
            await run.task
            s = run.state
            s["elapsed"] = round(time.monotonic() - run.t0, 2)
            (path / "agent.json").write_text(json.dumps(s), encoding="utf8")
            check(s["status"] in ("completed", "needs_review") and len(s["jobs"]) == len(stream),
                  "incomplete job stream")
            jobs = s["jobs"]
            passed = sum(not job["failed"] for job in jobs)
            changes = sum(job["changed"] for job in jobs[1:])
            print(policy, passed, "/", len(jobs), "changes", changes,
                  "max control ms", max(j["control_ms"] for j in jobs),
                  "extra probes", s["windows"]-len(jobs), "model calls", s["inferences"],
                  "wall", s["elapsed"], flush=True)
            results[policy] = s
    fixed, adaptive = results["fixed"]["segments"], results["adaptive"]["segments"]
    check(all(r["config"] == fixed[0]["config"] for r in fixed), "control changed")
    check(len({r["sample"]["scope"] for r in fixed+adaptive}) == 2*len(stream), "scope reuse")
    check(all(a["goal"] == b["goal"] and a["sample"]["index"] == b["sample"]["index"]
              for a, b in zip(fixed, adaptive)), "mismatched workloads")
    (out / "comparison.json").write_text(json.dumps({
        k: {x: s[x] for x in ("parent", "elapsed", "jobs", "segments", "windows", "inferences")}
        for k, s in results.items()}), encoding="utf8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("history", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--adaptive-first", action="store_true")
    args = parser.parse_args()
    if not sys.platform.startswith("linux"):
        parser.error("Run on the original Linux encoder host")
    os.environ.pop("OPENAI_API_KEY", None)
    order = ("adaptive", "fixed") if args.adaptive_first else ("fixed", "adaptive")
    asyncio.run(paired(args.history, args.out, order))
