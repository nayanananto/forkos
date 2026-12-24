"""Build an offline comparison from validated parallel GPU session logs."""

import argparse
import json
from pathlib import Path

from .gpu_report import compare
from .model_comparison import load, ndjson


def track(folder, rec):
    events = [
        r["event"]
        for r in ndjson(folder / (rec["session"] + ".jsonl"))
        if r["kind"] == "event"
    ]
    begin = next(e for e in events if e["title"] == "Priority changed")
    relevant = [e for e in events if e["revision"] == begin["revision"]]
    end = next(e for e in relevant if e["title"] == "Verified")

    def offset(e):
        return round(e["time"] - begin["time"], 4)

    changes = [
        {
            "t": offset(e),
            "source": e["source"],
            "cap": e["detail"]["readback"]["config"]["pace"],
        }
        for e in relevant
        if e["id"] < end["id"] and "readback" in e["detail"]
    ]
    review = next((e for e in relevant if e["title"] == "LLM intervention"), None)
    reply = next(
        (e for e in relevant if e["title"] in ("Model returned", "Review cancelled")),
        None,
    )
    metrics = end["detail"]["metrics"]
    return {
        "steps": changes,
        "end": offset(end),
        "owner": end["source"],
        "fps": metrics["fps"],
        "p95": metrics["p95_ms"],
        "updates": rec["updates_after_initial"],
        "passed": rec["follow_up"]["passed"],
        "review": [offset(review), offset(reply)] if review and reply else None,
    }


def export(source, dest):
    report = compare(source, dest)
    result = []
    for run in report["runs"]:
        folder = source / run["runner"]
        pair = load(folder / "paired.json")
        if not run["paired"]["hybrid"].get("parallel"):
            raise ValueError("Parallel trial required")
        result.append(
            {
                "first": pair[0]["strategy"],
                **{r["strategy"]: track(folder, r) for r in pair},
            }
        )
    template = (
        Path(__file__).resolve().parents[1] / "web/parallel_report.html"
    ).read_text(encoding="utf8")
    (dest / "ForkOS-Parallel.html").write_text(
        template.replace("/*TRIALS*/", json.dumps(result, separators=(",", ":"))),
        encoding="utf8",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    export(args.source, args.destination)
