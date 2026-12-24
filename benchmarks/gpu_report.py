"""Audit a downloaded Kaggle trial, including GPU residency and timing records."""

import argparse
import csv
import math
from pathlib import Path

from .gpu_trial import DIGEST, MODEL, REV, write
from .live_report import report, require
from .model_comparison import load, med, ndjson, read_runner, stats


def decision_timing(folder, trace):
    """Break down the 140 FPS episode using supervisor timestamps."""
    pair = load(folder / "paired.json")
    result = {}
    for run in pair:
        events = [
            r["event"]
            for r in ndjson(folder / (run["session"] + ".jsonl"))
            if r["kind"] == "event"
        ]
        start = next(e for e in events if e["title"] == "Priority changed")
        episode = [e for e in events if e["revision"] == start["revision"]]
        end = next(e for e in episode if e["title"] == "Verified")
        updates = [
            e for e in episode if "readback" in e["detail"] and e["id"] < end["id"]
        ]
        require(len(updates) >= 3, "Fewer than two feedback corrections")
        shared = updates[2]["time"] - start["time"]
        info = {
            "through_second_correction_s": round(shared, 3),
            "input_caps_fps": [
                e["detail"]["readback"]["config"]["pace"] for e in updates
            ],
            "remaining_s": round(end["time"] - updates[2]["time"], 3),
            "final_verification_s": round(end["time"] - updates[-1]["time"], 3),
        }
        if run["strategy"] == "hybrid":
            review = next(e for e in episode if e["title"] == "LLM intervention")
            replies = [
                e
                for e in episode
                if e["title"] == "Model returned" and e["id"] < end["id"]
            ]
            if replies:
                info["review_s"] = round(replies[-1]["time"] - review["time"], 3)
            else:
                require(
                    any(e["title"] == "Review cancelled" for e in episode),
                    "Missing review outcome",
                )
                info["review_s"] = None
            if run.get("parallel"):
                finish = next(
                    e
                    for e in episode
                    if e["title"] in ("Model returned", "Review cancelled")
                )
                concurrent = [
                    e
                    for e in updates
                    if review["id"] < e["id"] < finish["id"]
                    and e["source"] == "traditional"
                ]
                info.update(
                    parallel=True,
                    feedback_updates_during_review=len(concurrent),
                    review_start_s=round(review["time"] - start["time"], 3),
                    review_end_s=round(finish["time"] - start["time"], 3),
                    cancelled=finish["title"] == "Review cancelled",
                )
                require(concurrent, "Review did not overlap a correction")
                calls = [call for call in trace if call["goal_fps"] == 140]
                intervals = [
                    (call["finished"] - call["wall_s"], call["finished"])
                    for call in calls
                ]
                info["feedback_updates_during_inference"] = sum(
                    any(begin <= update["time"] <= stop for begin, stop in intervals)
                    for update in concurrent
                )
                if end["source"] == "llm":
                    require(
                        any(
                            call["phase"] == "ranking"
                            and call["status"] == "stop"
                            and review["time"] <= call["finished"] <= finish["time"]
                            for call in calls
                        ),
                        "No ranking call during the review",
                    )
        result[run["strategy"]] = info
    return result


def compare(root, dest):
    evidence = report(root)
    experiment = (
        load(root / "experiment.json") if (root / "experiment.json").exists() else None
    )
    if experiment is not None:
        require(
            experiment.get("strategy") == "parallel", "Unknown GPU execution strategy"
        )
    revision = experiment["revision"] if experiment is not None else REV
    require(
        evidence == load(root / "summary.json"),
        "Downloaded summary differs from observed workloads",
    )
    activation = load(root / "activation.json")
    require(
        activation["digest"] == DIGEST and activation["model"] == MODEL,
        "Unmatched model",
    )
    checks = [root / "initial-device.json"]
    runs = []
    calls = []
    for n in range(1, 4):
        folder = root / f"live-{n}"
        checks.extend(
            [folder / "device_after_canary.json", folder / "device_after_pair.json"]
        )
        run, trace = read_runner(folder, size="14b")
        require(
            run["code"] == revision
            and run["canary"]["model"] == MODEL
            and bool(run["paired"]["hybrid"].get("parallel")) == bool(experiment),
            "Unmatched code or model",
        )
        require(
            all(
                row["goal_fps"] in (100, 140, 150, 600) or row["phase"] == "intent"
                for row in trace
            ),
            "Unmatched call",
        )
        cancelled = [c for c in trace if c["status"] == "cancelled"]
        if cancelled:
            logs = [ndjson(f) for f in folder.rglob("*.jsonl")]
            stops = [
                r["event"]["time"]
                for log in logs
                for r in log
                if r.get("event", {}).get("title") == "Review cancelled"
            ]
            require(
                experiment
                and len(cancelled) <= len(stops)
                and all(
                    any(abs(call["finished"] - stamp) < 2 for stamp in stops)
                    for call in cancelled
                ),
                "Unexpected inference cancellation",
            )
        require(
            all(
                row["status"] == "stop"
                and row["generation_s"] > 0
                and math.isclose(
                    row["generated_tokens"] / row["generation_s"], row["tokens_per_s"]
                )
                for row in trace
                if row["status"] != "cancelled"
            ),
            "Incomplete timing",
        )
        run["decisions"] = decision_timing(folder, trace)
        runs.append(run)
        calls.extend(trace)
    resident = []
    for path in checks:
        model = next(x for x in load(path)["models"] if x["digest"] == DIGEST)
        resident.append(model["size_vram"] / model["size"])
    require(min(resident) >= 0.95, "Incomplete model on GPU")
    with (root / "device.csv").open() as stream:
        device = list(csv.DictReader(stream, skipinitialspace=True))
    during = [
        x
        for x in device
        if any(
            c["finished"] - c["wall_s"] <= float(x["epoch"]) <= c["finished"]
            for c in calls
        )
    ]
    peak = max(int(x["util_pct"]) for x in during)
    require(peak > 0, "No GPU activity during inference")
    hybrid = [r["paired"]["hybrid"] for r in runs]
    result = {
        "review_140_s": med([r["decisions"]["hybrid"] for r in runs], "review_s"),
        **({"experiment": experiment} if experiment else {}),
        "activation_s": activation["first_activation_s"],
        "gpu_checks": len(checks),
        "minimum_vram_fraction": min(resident),
        "samples_during_model_calls": len(during),
        "peak_gpu_utilization_pct": peak,
        "all": stats(calls),
        "phases": {
            k: stats([x for x in calls if x["phase"] == k])
            for k in ("intent", "diagnosis", "ranking")
        },
        "pair_calls": stats([x for x in calls if x["goal_fps"] == 140]),
        "verified_by_llm": {
            str(fps): sum(r["canary"][name]["verified_by"] == "llm" for r in runs)
            for fps, name in [(150, "manual"), (100, "automatic")]
        }
        | {"140": sum(x["verified_by"] == "llm" for x in hybrid)},
        "manual_150_s": med(runs, "manual_150_s"),
        "passed_after": sum(x["follow_up"]["passed"] for x in hybrid),
        "medians": evidence["medians"],
        "runs": runs,
    }
    dest.mkdir(parents=True, exist_ok=True)
    write(dest / "gpu.json", result)
    with (dest / "gpu-calls.csv").open("w", encoding="utf8", newline="") as f:
        cols = ["runner", "call", "goal_fps"]
        writer = csv.DictWriter(
            f, fieldnames=cols + [k for k in calls[0] if k not in cols]
        )
        writer.writeheader()
        writer.writerows(calls)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    results = compare(args.source, args.destination)
    print({k: v for k, v in results.items() if k != "runs"})
