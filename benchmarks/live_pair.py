"""Paired, real-service benchmark. Start with an idle standalone dashboard on localhost."""

import json
import sys
import time
from pathlib import Path
from statistics import median

from .live_canary import PARALLEL, ROOT, act, client, stable, state

GOAL = "Prioritize the API and maintain 140 FPS"
FOLLOW_UP = 5


def wait(predicate, timeout=700):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        s = state()
        if s["stage"] == "error":
            raise RuntimeError(str(s["events"][-2:]))
        if predicate(s):
            return s
        time.sleep(0.4)
    raise TimeoutError("The session never reached the requested state.")


def analyze(records, revision, strategy):
    subset = [r for r in records if r["revision"] == revision]
    events = [r["event"] for r in subset if r["kind"] == "event"]
    samples = [r["sample"] for r in subset if r["kind"] == "measurement"]
    start = next(e for e in events if e["title"] == "Priority changed")
    end = next(e for e in events if e["title"] in ("Verified", "Limits unresolved"))
    later = [s for s in samples if s["time"] > end["time"]][:FOLLOW_UP]
    before = [s for s in samples if s["time"] <= end["time"]]
    assert len(later) == FOLLOW_UP
    assert all(s["metrics"]["requests"] for s in samples)
    policy = start["detail"]["policy"]
    assert policy["priority"] == "api" and policy["limits"]["min_fps"] == 140
    assert policy["limits"]["max_p95_ms"] == 28
    assert all(s["limits"] == policy["limits"] for s in samples)
    effects = [
        e for e in events if "readback" in e["detail"] and e["time"] <= end["time"]
    ]
    if end["title"] == "Verified":
        assert len(before) >= 2 and all(
            not s["failed"] and s["config"] == end["detail"]["config"]
            for s in before[-2:]
        )
    assert all(len({s["pids"][k] for s in samples}) == 1 for k in ("api", "postgres"))
    model = [e for e in events if e["title"] == "Model returned"]
    if strategy == "traditional":
        assert not any(e["source"] == "llm" for e in events)
    if strategy == "hybrid":
        assert any(
            e["title"] == "LLM intervention" and e["detail"]["automatic"]
            for e in events
        )
        assert model or (
            PARALLEL and any(e["title"] == "Review cancelled" for e in events)
        )
        if PARALLEL:
            assert any(s.get("parallel_review") for s in samples)
            assert any(
                e["title"] == "LLM intervention" and e["detail"].get("parallel")
                for e in events
            )
    return {
        "strategy": strategy,
        "parallel": strategy == "hybrid" and PARALLEL,
        "policy": policy,
        "start": effects[0]["detail"]["readback"]["config"],
        "status": end["title"],
        "verified_by": end["source"] if end["title"] == "Verified" else None,
        "seconds": round(end["time"] - start["time"], 2),
        "updates_after_initial": len(effects) - 1,
        "fields_changed": sum(len(e["detail"]["changes"]) for e in effects[1:]),
        "review_seconds": [e["detail"]["seconds"] for e in model],
        "model_choices": [
            [c["action"] for c in e["detail"]["proposal"]["ranked"]] for e in model
        ],
        "rejected_live": sum(e["title"] == "Trial rejected" for e in events),
        "screened": sum(e["title"] == "Proposal screened out" for e in events),
        "during_tuning": {
            "samples": len(before),
            "misses": sum(bool(s["failed"]) for s in before),
        },
        "follow_up": {
            "windows": len(later),
            "passed": sum(not s["failed"] for s in later),
            "median": {
                k: round(median(s["metrics"][k] for s in later), 2)
                for k in ("fps", "p95_ms", "cpu_pct", "pss_mib")
            },
        },
        "http_requests": sum(s["metrics"]["requests"] for s in samples),
        "http_errors": sum(s["metrics"]["errors"] for s in samples),
    }


def run(strategy):
    if state()["stage"] != "offline":
        raise RuntimeError("Run this benchmark with an idle server.")
    opened = act("start", "parallel" if PARALLEL and strategy == "hybrid" else strategy)
    try:
        wait(stable)
        response = act("priority", GOAL)
        rev = response["revision"]

        def settled(s):
            return [
                e
                for e in s["events"]
                if e["revision"] == rev
                and e["title"] in ("Verified", "Limits unresolved")
            ]

        first = wait(settled)
        timestamp = settled(first)[0]["time"]
        wait(
            lambda s: (
                sum(
                    h["revision"] == rev and h["time"] > timestamp for h in s["history"]
                )
                >= FOLLOW_UP
            ),
            60,
        )
    finally:
        act("stop")
        wait(lambda s: s["stage"] == "offline", 90)
    data = client.get(ROOT + "/log").raise_for_status().text
    row = analyze([json.loads(line) for line in data.splitlines()], rev, strategy)
    row["session"] = opened["session"]
    return row


def main():
    order = ["traditional", "hybrid"]
    if "--reverse" in sys.argv:
        order.reverse()
    rows = []
    for strategy in order:
        row = run(strategy)
        rows.append(row)
        print(json.dumps(row), flush=True)
        Path("results").mkdir(exist_ok=True)
        Path("results/paired.json").write_text(json.dumps(rows, indent=2))
    assert (
        rows[0]["start"] == rows[1]["start"] and rows[0]["policy"] == rows[1]["policy"]
    )
    assert all(
        r["status"] == "Verified"
        and r["follow_up"]["passed"] >= 4
        and not r["http_errors"]
        for r in rows
    ), rows


if __name__ == "__main__":
    main()
