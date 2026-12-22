"""Replay and check a finished adaptive trial using saved readings only."""
import argparse
import json
import math
from collections import Counter
from pathlib import Path


def check(ok, message):
    if not ok:
        raise ValueError(message)


def misses(m, g):
    # Independent of the runtime evaluator. Missing or non-finite readings fail closed.
    checks = [
        ("fps", m["fps"] >= g["min_fps"]),
        ("cpu", 0 <= m["cpu"] <= g["max_cpu"]),
        ("memory", 0 < m["peak_mib"] <= g["max_mib"]),
        ("quality", g["min_ssim"] <= m["ssim"] <= 1),
        ("bytes_below_min", m["bytes"] >= g["min_bytes"]),
        ("bytes_above_max", m["bytes"] <= g["max_bytes"]),
    ]
    check(all(math.isfinite(m[k]) for k in ("bytes", "fps", "cpu", "peak_mib", "ssim")), "invalid sample")
    return [k for k, ok in checks if not ok]


def audit(folder):
    s = json.loads((folder / "agent.json").read_text(encoding="utf8"))
    schedule = json.loads((folder / "schedule.json").read_text(encoding="utf8"))
    trace = [json.loads(line) for line in (folder / "trace.jsonl").read_text(encoding="utf8").splitlines()]
    check(not s["active"] and s["status"] in ("completed", "needs_review"), "unfinished")
    check(len(schedule) == len(s["phases"]) > 0, "phase count")
    check(len(s["segments"]) == sum(x["checks"] for x in schedule), "score count")
    check([e["t"] for e in trace] == sorted(e["t"] for e in trace), "timestamps")
    rows = [e for e in trace if e["kind"] == "reading"]
    check([r["sequence"] for r in rows] == list(range(1, s["windows"]+1)), "reading sequence")
    check(len({r["scope"] for r in rows}) == len(rows), "reused scope")
    models = [e for e in trace if e["kind"] == "model"]
    check(len(models) == s["inferences"] and all(m["model"] == s["model"] for m in models), "model")
    check(sum(m["tokens"] for m in models) == s["tokens"], "token count")
    check(len([e for e in trace if e["kind"] == "transition"]) == len(schedule), "transitions")
    check(all(1 <= e["phase"] <= len(schedule) for e in trace), "unexpected phase")
    check([e["phase"] for e in trace] == sorted(e["phase"] for e in trace), "phase order")
    check([r["sequence"] for r in rows if r["stage"] == "score"] ==
          [r["sequence"] for r in s["segments"]], "missing or reordered scores")
    check(s["calls"] <= 8, "budget")
    good = sum(not r["failed"] for r in rows)
    phases = []
    configs = []
    for i, (recipe, p) in enumerate(zip(schedule, s["phases"]), 1):
        g = {k: v for k, v in recipe.items() if k not in ("index", "checks")}
        g.update(max_mib=1024, fresh_windows=2)
        events = [e for e in trace if e["phase"] == i]
        readings = [e for e in events if e["kind"] == "reading"]
        scores = [e for e in readings if e["stage"] == "score"]
        raw = [r for r in s["segments"] if r["phase_id"] == i]
        check(events[0]["kind"] == "transition" and events[0]["goal"] == p["goal"] == g, "goal")
        check(events[0]["index"] == recipe["index"] and p["phase_id"] == i, "phase identity")
        check(len(scores) == len(raw) == recipe["checks"], "missing phase scores")
        check(readings[0]["stage"] == "entry" and events[-len(scores):] == scores, "score selection")
        check(all(r["stage"] == "probe" for r in readings[1:-len(scores)]), "unknown stage")
        settled = events[-len(scores)-1]
        check(settled["kind"] == "settled" and all(settled[k] == v for k, v in p.items()), "settlement")
        if p["verified"]:
            last = readings[:-len(scores)][-2:]
            check(len(last) == 2 and all(not r["failed"] and r["config"] == p["config"] for r in last),
                  "missing consecutive verification")
        for r in readings:
            check(misses(r, g) == r["failed"], "incorrect result")
        for r, saved in zip(scores, raw):
            m = saved["sample"]
            c = saved["config"]
            idx = recipe["index"]
            stress = recipe.get("stress", "none")
            check(m.get("stress", "none") == stress and
                  m.get("resident_bytes", 0) == (600 << 20 if stress == "resident" else 0) and
                  m.get("staged_bytes", 0) == (32 << 20 if stress == "io" else 0), "pressure mismatch")
            check(saved["goal"] == g and c == r["config"] == p["config"], "config drift")
            check(saved["failed"] == r["failed"] and all(r[k] == m[k] for k in
                  ("scope", "bytes", "ssim", "fps", "cpu", "peak_mib")), "trace mismatch")
            check((m["frames"], m["clip_seconds"], m["index"], m["offset"], m["busy"]) ==
                  (250, 10, idx, idx % 5 * 60, 3 <= idx <= 6), "workload mismatch")
            limits = m["limits"]
            check((limits["quota"], limits["weight"], limits["high"]) ==
                  (c["cpu"] * m["cores"], c["weight"], 1024 if c["cpu"] else 0), "scope mismatch")
        proposed = [e for e in events if e["kind"] == "proposal"]
        check(len(proposed) <= 3, "phase budget")
        seen = [events[0]["config"]]
        for e in proposed:
            check(e["config"] not in seen, "duplicate trial")
            seen.append(e["config"])
        configs.append(p["config"])
        phases.append(dict(phase=i, verified=p["verified"], seconds=p["elapsed"], source=p["source"],
                           config=p["config"], entry=readings[0]["failed"], trials=len(proposed),
                           passed=sum(not r["failed"] for r in scores), n=len(scores),
                           bytes=sorted({r["bytes"] for r in scores}), min_ssim=min(r["ssim"] for r in scores),
                           min_fps=min(r["fps"] for r in scores), max_cpu=max(r["cpu"] for r in scores),
                           max_mib=max(r["peak_mib"] for r in scores)))
    passed = sum(p["passed"] for p in phases)
    total = len(s["segments"])
    complete = passed == total and all(p["verified"] for p in phases)
    check((s["status"] == "completed") == complete, "incorrect completion")
    # Conditional ceiling, valid only for byte-stable output on identical frames.
    groups = {r["index"] % 5 for r in schedule}
    ceiling = 0
    for group in groups:
        batch = [r for r in schedule if r["index"] % 5 == group]
        ceiling += max(sum(r["checks"] for r in batch if r["min_bytes"] <= x <= r["max_bytes"])
                       for x in (r["min_bytes"] for r in batch))
    return dict(status=s["status"], model=s["model"], passed=passed, total=total, all_passed=good,
                measured=len(rows), fixed_size_ceiling=ceiling, phases=phases,
                switches=sum(a != b for a, b in zip(configs, configs[1:])),
                proposals=dict(Counter(e["source"] for e in trace if e["kind"] == "proposal")),
                rollbacks=sum(e["kind"] == "applied" and e["reason"].startswith("Roll back ") for e in trace),
                model_calls=len(models), model_seconds=round(sum(e["seconds"] for e in models), 2),
                tokens=s["tokens"], elapsed=s["elapsed"])


def display(path, a):
    print(path, a["status"], a["model"], a["passed"], "/", a["total"], "all", a["all_passed"], "/",
          a["measured"], "fixed ceiling", a["fixed_size_ceiling"], "switches", a["switches"])
    print("calls, tokens, model seconds, wall", a["model_calls"], a["tokens"], a["model_seconds"], a["elapsed"])
    print("trials", a["proposals"], "rollbacks", a["rollbacks"])
    for p in a["phases"]:
        c = p["config"]
        print(p["phase"], p["source"], p["seconds"], *(c[k] for k in ("preset", "threads", "crf", "cpu", "weight")),
              p["passed"], "/", p["n"], p["bytes"], p["min_ssim"], p["min_fps"], p["max_cpu"], p["max_mib"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", type=Path, nargs="+")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    for path in args.runs:
        report = audit(path)
        if args.json:
            print(json.dumps(report))
        else:
            display(path, report)
