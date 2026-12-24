"""Recompute fixed-exposure Linux trials from the raw records using Python 3.10+."""

import argparse
import csv
import json
import statistics as st
from pathlib import Path

from .gpu_trial import DIGEST, MODEL
from .live_report import measurements, require
from .model_comparison import load, ndjson, stats

# Check the exported schedule independently against the pre-run protocol.
ARMS = ("adaptive", "parallel", "adaptive_parallel")
TARGETS = [
    ["normal", "api", 140, 28, 80, 540],
    ["pipeline", "balanced", 92, 40, 84, 215],
    ["traffic", "video", 72, 22, 30, 195],
    ["cpu", "video", 44, 45, 66, 205],
]
LIMITS = ("min_fps", "max_p95_ms", "max_cpu_pct", "max_pss_mib")
PRESSURE = {"normal": 0, "traffic": 0, "pipeline": 2, "cpu": 2}
DEADLINE = 30
WINDOWS = 12


def settle(samples, start):
    """Time of second consecutive pass in the final run of at least three."""
    first = next(
        (
            i
            for i in range(1, len(samples))
            if not samples[i - 1]["failed"] and not samples[i]["failed"]
        ),
        None,
    )
    last_miss = max((i for i, s in enumerate(samples) if s["failed"]), default=-1)
    tail = len(samples) - last_miss - 1
    final = last_miss + 2 if tail >= 3 else None

    def elapsed(idx):
        return samples[idx]["time"] - start if idx is not None else None

    t = elapsed(final)
    passed = t is not None and t <= DEADLINE
    return {
        "first_s": elapsed(first),
        "settled_s": t if passed else None,
        "score_s": t if passed else DEADLINE,
        "success": passed,
        "settled_window": final + 1 if passed else None,
        "tail": tail,
        "passing": sum(not m["failed"] for m in samples),
    }


def read_phase(samples, events, target, arm, repeat):
    load_name, focus, *goals = target
    limits = {**dict(zip(LIMITS, goals)), "max_errors": 0}
    begin = next(e for e in events if e["title"] == "Priority changed")
    start = begin["time"]
    require(
        begin["detail"]["policy"] == {"priority": focus, "limits": limits}
        and begin["detail"]["load"] == load_name,
        "Mismatched target",
    )
    require(
        len(samples) == WINDOWS
        and all(
            s["limits"] == limits
            and s["load"] == load_name
            and s["time"] > start
            and (s["metrics"]["by_cpu"]["extra"] > 0) == bool(PRESSURE[load_name])
            for s in samples
        ),
        "Incomplete workload or pressure",
    )
    writes = [e for e in events if "readback" in e["detail"]]
    for j, e in enumerate(writes):
        rb = e["detail"]["readback"]
        require(
            rb["trace_reset"] == (j == 0)
            and rb["pressure_workers"] == PRESSURE[load_name]
            and rb["load"] == load_name,
            "Invalid pressure or trace reset",
        )
    require(bool(writes), "Missing profile")
    matched = []
    for s in samples:
        applied = next(e for e in reversed(writes) if e["time"] <= s["time"])
        ack = applied["detail"]["readback"]
        require(
            ack["epoch"] == s["epoch"]
            and ack["config"] == s["config"]
            and ack["encoder"] == s["pids"]["video"],
            "Live settings mismatch",
        )
        matched.append(applied)
    outcome = settle(samples, start)
    verified = [e for e in events if e["title"] == "Verified"]
    if outcome["success"]:
        require(verified, "No supervisor verification")
    perf = [s["metrics"] for s in samples]
    means = {
        k: round(st.median(p[k] for p in perf[-3:]), 2)
        for k in ("fps", "cpu_pct", "p95_ms", "pss_mib", "rps")
    }
    return {
        "round": repeat,
        "arm": arm,
        "load": load_name,
        **outcome,
        "overlap": sum(bool(s.get("parallel_review")) for s in samples),
        "reviews": sum(e["title"] == "LLM intervention" for e in events),
        "cancelled": sum(e["title"] == "Review cancelled" for e in events),
        "replies": sum(e["title"] == "Model returned" for e in events),
        "trials": sum(e["source"] == "llm" for e in writes),
        "rollbacks": sum(e["title"] == "Trial rejected" for e in events),
        "verified_by_llm": any(e["source"] == "llm" for e in verified),
        "final_actor": matched[-1]["source"] if outcome["success"] else None,
        "updates": len({e["id"] for e in matched}) - 1,
        "initial_config": writes[0]["detail"]["readback"]["config"],
        "caps": [
            e["detail"]["readback"]["config"]["pace"] for e in writes if e in matched
        ],
        "requests": sum(m["requests"] for m in perf),
        "errors": sum(m["errors"] for m in perf),
        "queries": sum(m["queries"] for m in perf),
        "last_three_median": means,
        "samples": [
            {
                "t": round(s["time"] - start, 4),
                "failed": s["failed"],
                "review": s["parallel_review"],
                "cap": s["config"]["pace"],
                "actor": e["source"],
                **{
                    k: s["metrics"][k]
                    for k in ("fps", "cpu_pct", "p95_ms", "pss_mib", "rps", "errors")
                },
            }
            for s, e in zip(samples, matched)
        ],
    }


def read_session(folder, arm, repeat):
    path = folder / arm
    (trace,) = path.glob("*.jsonl")
    rows = ndjson(trace)
    samples, events = measurements(rows)
    require(events[0]["detail"]["strategy"] == arm, "Unexpected controller")
    require(len(samples) == 3 + WINDOWS * len(TARGETS), "Session length mismatch")
    begin = [e for e in events if e["title"] == "Priority changed"]
    require(len(begin) == len(TARGETS), "Unexpected schedule")
    timing = path / "inference.ndjson"
    calls = ndjson(timing) if timing.exists() else []
    if arm == "adaptive":
        require(
            not calls and not any(e["source"] == "llm" for e in events),
            "Baseline used inference",
        )
    else:
        require(
            calls
            and all(
                c["model"] == MODEL and c["phase"] in ("diagnosis", "ranking")
                for c in calls
            ),
            "Wrong model or no review",
        )
        require(any(s.get("parallel_review") for s in samples), "No overlap")
        for call in calls:
            if call["status"] == "cancelled":
                require(
                    any(
                        e["title"] == "Review cancelled"
                        and abs(e["time"] - call["finished"]) < 2
                        for e in events
                    ),
                    "Unexplained cancellation",
                )
        for e in events:
            if e["title"] == "Model returned":
                start = max(
                    a["time"]
                    for a in events
                    if a["title"] == "LLM intervention"
                    and a["revision"] == e["revision"]
                    and a["id"] < e["id"]
                )
                require(
                    any(
                        start <= c["finished"] <= e["time"] and c["status"] == "stop"
                        for c in calls
                    ),
                    "No inference supporting response",
                )
    data = []
    counters = samples[2]["totals"]
    for b, target in zip(begin, TARGETS):
        rev = b["revision"]
        data.append(
            read_phase(
                [s for s in samples if s["revision"] == rev],
                [e for e in events if e["revision"] == rev],
                target,
                arm,
                repeat,
            )
        )
        current = next(s["totals"] for s in reversed(samples) if s["revision"] == rev)
        data[-1]["sent_total"] = current["requests"] - counters["requests"]
        data[-1]["error_total"] = current["errors"] - counters["errors"]
        require(data[-1]["error_total"] >= data[-1]["errors"], "Error count mismatch")
        counters = current
    return data, calls, samples[-1]["totals"]


def summary(rows):
    return {
        "episodes": len(rows),
        "mean_score_s": round(st.mean(r["score_s"] for r in rows), 4),
        "median_score_s": round(st.median(r["score_s"] for r in rows), 4),
        "settled": sum(r["success"] for r in rows),
        "passing_windows": sum(r["passing"] for r in rows),
        "total_windows": len(rows) * WINDOWS,
        "final_model_settings": sum(r["final_actor"] == "llm" for r in rows),
        **{
            k: sum(r[k] for r in rows)
            for k in (
                "requests",
                "errors",
                "queries",
                "sent_total",
                "error_total",
                "reviews",
                "cancelled",
                "replies",
                "trials",
                "rollbacks",
                "updates",
            )
        },
    }


def paired(base, other):
    require(
        [(r["round"], r["load"]) for r in base]
        == [(r["round"], r["load"]) for r in other],
        "Unpaired data",
    )

    # At two-second sampling resolution, the same pass index counts as a tie.
    def index(r):
        return r["settled_window"] if r["success"] else WINDOWS + 1

    diffs = [index(a) - index(b) for a, b in zip(base, other)]
    return {
        "adaptive_earlier": sum(x < 0 for x in diffs),
        "other_earlier": sum(x > 0 for x in diffs),
        "same_window_or_both_failed": sum(not x for x in diffs),
        "both_failed": sum(
            not a["success"] and not b["success"] for a, b in zip(base, other)
        ),
    }


def analyze(root):
    manifest = load(root / "experiment.json")
    require(manifest["strategy"] == "contention", "Wrong experiment")
    act = load(root / "activation.json")
    require(act["digest"] == DIGEST and act["model"] == MODEL, "Wrong model digest")
    devices = [root / "initial-device.json"]
    rows = []
    calls = []
    totals = []
    for n in (1, 2, 3):
        folder = root / f"live-{n}"
        devices.append(folder / "device_after.json")
        require(
            (folder / "revision.txt").read_text().strip() == manifest["revision"],
            "Source mismatch",
        )
        spec = load(folder / "protocol.json")
        order = list(ARMS[n - 1 :] + ARMS[: n - 1])
        require(
            spec
            == {
                "arms": order,
                "phases": TARGETS,
                "repeat": n,
                "model": MODEL,
                "warmup": 3,
                "windows": WINDOWS,
            },
            "Protocol mismatch",
        )
        first = []
        for arm in order:
            path = next((folder / arm).glob("*.jsonl"))
            first.append(ndjson(path)[0]["time"])
            data, trace, counters = read_session(folder, arm, n)
            rows.extend(data)
            calls.extend({**c, "arm": arm, "round": n} for c in trace)
            totals.append(counters)
        require(first[0] < first[1] < first[2], "Incorrect rotation")
    for target in TARGETS:
        group = [r for r in rows if r["load"] == target[0]]
        require(
            all(r["initial_config"] == group[0]["initial_config"] for r in group),
            "Different initial settings",
        )
    for file in devices:
        device = next(m for m in load(file)["models"] if m["digest"] == DIGEST)
        require(
            device["size_vram"] >= 0.95 * device["size"] > 0, "Incomplete GPU residency"
        )
    with (root / "device.csv").open() as f:
        gpu = [
            x
            for x in csv.DictReader(f, skipinitialspace=True)
            if any(
                c["finished"] - c["wall_s"] <= float(x["epoch"]) <= c["finished"]
                for c in calls
            )
        ]
    require(gpu and max(int(x["util_pct"]) for x in gpu) > 0, "Missing GPU activity")

    hard = {
        a: [r for r in rows if r["arm"] == a and r["load"] != "normal"] for a in ARMS
    }
    result = {
        "experiment": manifest,
        "targets": TARGETS,
        "primary": {a: summary(hard[a]) for a in ARMS},
        "by_load": {
            k[0]: {
                a: summary([r for r in rows if r["arm"] == a and r["load"] == k[0]])
                for a in ARMS
            }
            for k in TARGETS
        },
        "paired_vs_adaptive": {a: paired(hard["adaptive"], hard[a]) for a in ARMS[1:]},
        "all_window_requests": sum(r["requests"] for r in rows),
        "all_window_errors": sum(r["errors"] for r in rows),
        "total_errors_through_last_samples": sum(t["errors"] for t in totals),
        "activation_s": act["first_activation_s"],
        "gpu_samples_during_calls": len(gpu),
        "inference": {a: stats([c for c in calls if c["arm"] == a]) for a in ARMS},
        "inference_outcomes": {
            outcome: sum(c["status"] == outcome for c in calls)
            for outcome in sorted({c["status"] for c in calls})
        },
        "records": rows,
    }
    return result, calls


def export(root, dest):
    data, calls = analyze(root)
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "summary.json").write_text(
        json.dumps(data, indent=2) + "\n", encoding="utf8"
    )
    records = [
        {
            k: (round(v, 4) if isinstance(v, float) else v)
            for k, v in r.items()
            if k not in ("samples", "last_three_median", "initial_config")
        }
        for r in data["records"]
    ]
    for name, table in [("trials", records), ("inference", calls)]:
        with (dest / (name + ".csv")).open("w", encoding="utf8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(table[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(table)
    template = (Path(__file__).resolve().parents[1] / "web/contention.html").read_text(
        encoding="utf8"
    )
    payload = json.dumps(data, separators=(",", ":"), allow_nan=False).replace(
        "<", r"\u003c"
    )
    (dest / "ForkOS-Contention.html").write_text(
        template.replace("/*RESULTS*/", payload), encoding="utf8"
    )
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("dest", type=Path)
    args = parser.parse_args()
    data = export(args.root, args.dest)
    print(
        json.dumps(
            {k: v for k, v in data.items() if k not in ("records", "by_load")}, indent=2
        )
    )
