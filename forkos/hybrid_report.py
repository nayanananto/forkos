"""Aggregate downloaded GitHub Actions artifacts after verifying each matched group."""
import argparse
from collections import Counter
import csv
from pathlib import Path
from statistics import median

from .adaptive_audit import check
from .hybrid_audit import verify_group, read


def collect(folders):
    seen = set()
    recipes = {}
    output = []
    for path in folders:
        for file in sorted(path.rglob("design.json")):
            group = file.parent
            suite = group.name
            if suite not in {"switch", "recovery"}:
                continue
            d = read(file)
            seed = d["repeat"]
            check(d["seed"] == 42 + 101*seed, "seed mismatch")
            check((seed, suite) not in seen, "duplicate group")
            seen.add((seed, suite))
            order = ["classic", "assisted", "hybrid"]
            if "coordinated" in d["order"]:
                order.append("coordinated")
            check(recipes.setdefault("arms",tuple(order)) == tuple(order), "mixed policy versions")
            if seed % (2 * len(order)) >= len(order):
                order.reverse()
            offset = seed % len(order)
            check(order[offset:] + order[:offset] == d["order"], "arm order")
            check(d["replay"] == (suite == "switch"), "incorrect replay")
            check(recipes.setdefault(suite,d["phases"]) == d["phases"], "changed workload")
            for info in verify_group(group):
                warm = info["mode"] == "replay"
                arm = info["arm"]
                state = read(group / (arm+"-stream" if warm else arm) / "agent.json")
                segments = state["segments"]
                expected = [r for r in segments if r["goal"]["max_bytes"] == 1]
                normal = [r for r in segments if r not in expected]
                check(len(expected) == int(suite == "recovery"), "invalid negative control")
                recovered = []
                rolled_back = []
                if expected:
                    bad = expected[0]
                    idx = bad["phase_id"]-1
                    phase = state["phases"][idx]
                    check(not phase["verified"] and "bytes_above_max" in bad["failed"],
                          "impossible output accepted")
                    rolled_back = [idx > 0 and phase["config"] == state["phases"][idx-1]["config"]]
                    recovered = [state["phases"][idx+1]["verified"] and
                                 all(not r["failed"] for r in normal if r["phase_id"] > idx+1)]
                misses = Counter(k for r in normal for k in r["failed"])
                output.append(dict(repeat=seed, suite=suite, mode=info["mode"], arm=arm,
                    passed=info["passed"], jobs=info["total"], ordinary=len(normal),
                    ordinary_pass=sum(not r["failed"] for r in normal),
                    elapsed=info["seconds"], model_time=info["model_seconds"], calls=info["calls"],
                    tokens=info["tokens"], interventions=len(info["interventions"]),
                    triggers=" ".join(info["interventions"]), errors=info["errors"], timeouts=info["timeouts"],
                    rollbacks=info["rollbacks"], windows=info["measurements"],
                    failed_windows=info["failures"], negative=len(expected),
                    restored=sum(rolled_back), recovered=sum(recovered),
                    verified=int(state["status"] == "completed"),
                    violations=" ".join(f"{k}={v}" for k,v in misses.items())))
    check(output and {k for _,k in seen} == {"switch","recovery"}, "missing experiments")
    for n,_ in seen:
        check({(n,"switch"),(n,"recovery")} <= seen, "unmatched suites")
    return sorted(output,key=lambda r:(r['repeat'],r['suite'],r['mode'],r['arm']))


def render(rows):
    n = len(set(r["repeat"] for r in rows))
    lines = ["# ForkOS hybrid benchmark", "",
        f"{n} matched repetitions per policy. All policies share a runner within each repetition. Different repetitions can use different hardware.",
        "", "Each timing includes measurements, inference and verification. Setup and downloads are excluded. A job passes when FPS, size, SSIM, CPU and memory all meet their bounds.",
        "", "| Suite | Policy | Jobs passed | Excluding one-byte targets | Median time (s) | Model calls | Rollbacks | Planner errors |",
        "|---|---|---:|---:|---:|---:|---:|---:|"]
    arms = sorted({r["arm"] for r in rows})
    for mode,suite in [("cold","switch"),("replay","switch"),("cold","recovery")]:
        for arm in arms:
            select = [r for r in rows if (r["mode"],r["suite"],r["arm"]) == (mode,suite,arm)]
            def total(k):
                return sum(r[k] for r in select)
            lines.append(f"| {suite} {mode} | {arm} | {total('passed')}/{total('jobs')} | "
                         f"{total('ordinary_pass')}/{total('ordinary')} | {median(r['elapsed'] for r in select):.1f} | "
                         f"{total('calls')} | {total('rollbacks')} | {total('errors')} |")
    lines += ["", "## After the impossible request", ""]
    for arm in arms:
        s = [r for r in rows if r["arm"] == arm and r["suite"] == "recovery"]
        lines.append(f"- {arm} kept or restored the prior configuration in {sum(r['restored'] for r in s)}/{n} runs "
                     f"and verified the next phase with every score passing in {sum(r['recovered'] for r in s)}/{n}.")
    lines += ["", "The one-byte target is a negative control. Each policy must report its failure. "
              "Replay reuses only that policy's own verified history and counts the first job after a change. "
              "This measures reuse on familiar tasks. The staging workload measures synchronous I/O cost and does not prove disk saturation.",
              "", "The CSV retains failed runs, per-repeat inference time, token counts and trigger reasons. "
              "Jobs in the same repetition share state and should not be treated as independent trials."]
    return "\n".join(lines)+"\n"


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folders", type=Path, nargs="+")
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    rows = collect(args.folders)
    with args.out.with_suffix(".csv").open("w", newline="", encoding="utf8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    content = render(rows)
    args.out.with_suffix(".md").write_text(content, encoding="utf8")
    print(content)
