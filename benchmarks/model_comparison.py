"""Compare downloaded {3b,14b}-live-{1,2,3} artifacts without invoking Ollama."""

import argparse
import csv
import json
from pathlib import Path
from statistics import median

from .live_report import summarize


def load(path):
    return json.loads(path.read_text(encoding="utf8"))


def ndjson(path):
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf8").splitlines()
        if line
    ]


def read_runner(folder, size=None):
    size = size or folder.name.split("-")[0]
    model = {"3b": "qwen2.5:3b", "14b": "qwen3:14b"}[size]
    warm = load(folder / "warmup.json")
    calls = ndjson(folder / "inference.ndjson")
    if not calls or any(c["model"] != model for c in calls):
        raise ValueError(f"Missing inference data or wrong model in {folder}")
    manual = []
    parts = []
    for path in folder.rglob("*.jsonl"):
        rows = ndjson(path)
        events = [r["event"] for r in rows if r["kind"] == "event"]
        for e in events:
            if e["title"] == "LLM intervention":
                goal = next(
                    x["detail"]["policy"]["limits"]["min_fps"]
                    for x in events
                    if x["revision"] == e["revision"]
                    and x["title"] == "Priority changed"
                )
                parts.append((e["time"], goal))
                if goal == 150:
                    episode = [r for r in events if r["revision"] == e["revision"]]
                    manual.append(
                        next(r["time"] for r in episode if r["title"] == "Verified")
                        - next(
                            r["time"]
                            for r in episode
                            if r["title"] == "Priority changed"
                        )
                    )
    for i, c in enumerate(calls, 1):
        goal = max((p for p in parts if p[0] <= c["finished"]), default=(0, None))[1]
        c.update(
            runner=folder.name,
            call=i,
            goal_fps=goal if c["phase"] != "intent" else None,
        )
        if c["status"] == "stop" and (
            c["prompt_s"] is None or c["tokens_per_s"] is None or c["load_s"] is None
        ):
            raise ValueError("Missing Ollama counters")
    info = summarize(folder)
    (manual_s,) = manual
    info["manual_150_s"] = round(manual_s, 2)
    info.update(
        warmup_s=warm.get("total_duration", 0) / 1e9
        if "total_duration" in warm
        else None,
        initial_load_s=warm.get("load_duration", 0) / 1e9
        if "load_duration" in warm
        else None,
    )
    return info, calls


def med(rows, k):
    data = [row[k] for row in rows if row[k] is not None]
    return round(median(data), 5) if data else None


def stats(calls):
    done = [x for x in calls if x["status"] == "stop"]
    return {
        "calls": len(calls),
        "completed": len(done),
        **{
            k: med(done, k)
            for k in (
                "load_s",
                "prompt_s",
                "prompt_tokens",
                "generation_s",
                "generated_tokens",
                "tokens_per_s",
                "wall_s",
            )
        },
    }


def build(src, dest, cold):
    dest.mkdir(parents=True, exist_ok=True)
    all_calls = []
    data = {}
    for size in ("3b", "14b"):
        activation = [
            load(cold / f"{size}-cold-{i}" / "activation.json") for i in range(1, 4)
        ]
        runs = []
        calls = []
        for n in range(1, 4):
            run, c = read_runner(src / f"{size}-live-{n}")
            model = load(src / f"{size}-live-{n}" / "models.json")["models"][0]
            if (
                model["digest"] != activation[n - 1]["digest"]
                or model["name"] != c[0]["model"]
            ):
                raise ValueError("Different warmup and live model")
            runs.append(run)
            calls.extend(c)
        all_calls.extend(calls)
        pair = [run["paired"]["hybrid"] for run in runs]
        base = [run["paired"]["traditional"] for run in runs]
        data[size] = {
            "first_activation_median_s": med(activation, "first_activation_s"),
            "first_activations_s": [a["first_activation_s"] for a in activation],
            "warmup_s": med(runs, "warmup_s"),
            "all": stats(calls),
            "manual_150_s": med(runs, "manual_150_s"),
            "max_wall_s": max(x["wall_s"] for x in calls),
            "phases": {
                phase: stats([x for x in calls if x["phase"] == phase])
                for phase in ("intent", "diagnosis", "ranking")
            },
            "pair_calls": stats([x for x in calls if x["goal_fps"] == 140]),
            "verified_by_llm": {
                str(fps): sum(r["canary"][name]["verified_by"] == "llm" for r in runs)
                for fps, name in [(150, "manual"), (100, "automatic")]
            }
            | {"140": sum(x["verified_by"] == "llm" for x in pair)},
            "hybrid_seconds": med(pair, "seconds"),
            "traditional_seconds": med(base, "seconds"),
            "updates": med(pair, "updates"),
            "passed_after": sum(x["follow_up"]["passed"] for x in pair),
            "runs": runs,
        }
    if len({x["code"] for v in data.values() for x in v["runs"]}) != 1:
        raise ValueError("Mismatched code revisions")
    with (dest / "calls.csv").open("w", newline="", encoding="utf8") as stream:
        writer = csv.DictWriter(
            stream,
            fieldnames=["runner", "call", "goal_fps"]
            + [k for k in all_calls[0] if k not in ("runner", "call", "goal_fps")],
        )
        writer.writeheader()
        writer.writerows(all_calls)
    (dest / "comparison.json").write_text(
        json.dumps(data, indent=2) + "\n", encoding="utf8"
    )
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("cold", type=Path)
    args = parser.parse_args()
    for tag, item in build(args.source, args.destination, args.cold).items():
        print(tag, {k: v for k, v in item.items() if k != "runs"})
