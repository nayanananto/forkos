"""Independently summarize the extracted live-N Actions artifacts, with no model or server."""

import argparse
import json
import statistics
from itertools import pairwise
from pathlib import Path


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def measurements(records):
    """Derive every violation again from observed quantities and the active policy."""
    samples = [r["sample"] for r in records if r["kind"] == "measurement"]
    require(len(samples) > 0, "No measurements")
    require(samples[0]["seq"] == 1, "Missing initial measurement")
    for before, after in pairwise(samples):
        delta = after["seq"] - before["seq"]
        # The director discards the single in-flight window when its revision changes.
        require(
            delta == 1 or (delta == 2 and after["revision"] > before["revision"]),
            "Unexplained sequence gap",
        )
        require(
            after["revision"] >= before["revision"] and after["time"] >= before["time"],
            "Out of order",
        )
    for key in ("api", "postgres"):
        require(len({s["pids"][key] for s in samples}) == 1, "Service restarted")
    for m in samples:
        x = m["metrics"]
        require(m["duration"] > 0 and x["requests"] > 0, "Empty sample")
        bad = set()
        for key, threshold in m["limits"].items():
            value = x[key[4:]]
            if (key.startswith("max_") and value > threshold) or (
                key.startswith("min_") and value < threshold
            ):
                bad.add(key)
        require(bad == set(m["failed"]), "Wrong target classification")
    events = [r["event"] for r in records if r["kind"] == "event"]
    require(events[-1]["title"] == "Session stopped", "Incomplete shutdown")
    for e in events:
        if e["title"] == "Verified":
            h = [
                s
                for s in samples
                if s["revision"] == e["revision"] and s["time"] <= e["time"]
            ][-2:]
            require(
                len(h) == 2
                and all(
                    not s["failed"] and s["config"] == e["detail"]["config"] for s in h
                ),
                "Unverified success",
            )
        if e["title"] == "Settings applied" and e["source"] == "llm":
            prior = [
                x["detail"]
                for x in events
                if x["revision"] == e["revision"]
                and x["id"] < e["id"]
                and x["title"] == "Model returned"
            ]
            require(bool(prior), "No model response")
            reply = prior[-1]
            ranked = reply["proposal"].get("ranked", [reply["proposal"]])
            actual = e["detail"]["readback"]["config"]
            if reply.get("parallel"):
                snapshot = next(
                    r["context"]["trials"][-1]
                    for r in reversed(records)
                    if r["kind"] == "review"
                    and r["revision"] == e["revision"]
                    and r["time"] <= e["time"]
                )
                base = reply["origin"]
                require(base == snapshot["config"], "Incorrect review snapshot")
                recent = [
                    s
                    for s in samples
                    if s["revision"] == e["revision"] and s["time"] <= e["time"]
                ][-2:]
                require(
                    len(recent) == 2
                    and all(s["failed"] for s in recent)
                    and recent[0]["config"] == recent[1]["config"]
                    and set(recent[1]["failed"]) == set(snapshot["failed"]),
                    "Stale model application",
                )
                live = recent[-1]["config"]
                change = {k: v for k, v in actual.items() if live[k] != v}
                require(
                    len(change) == 1
                    and any(
                        {k: v for k, v in item["config"].items() if v != base[k]}
                        == change
                        for item in ranked
                    ),
                    "Applied a different field or value than the proposal",
                )
            else:
                require(
                    actual in [item["config"] for item in ranked],
                    "No matching model proposal",
                )
    return samples, events


def record(path):
    return measurements(
        [json.loads(line) for line in path.read_text(encoding="utf8").splitlines()]
    )


def service_summary(samples, events):
    return {
        "samples": len(samples),
        "requests": sum(x["metrics"]["requests"] for x in samples),
        "errors": sum(x["metrics"]["errors"] for x in samples),
        "answered": sum(e["title"] == "Model returned" for e in events),
        "screened": sum(e["title"] == "Proposal screened out" for e in events),
        "tried": sum(
            e["title"] == "Settings applied" and e["source"] == "llm" for e in events
        ),
        "rolled_back": sum(e["title"] == "Trial rejected" for e in events),
        "llm_verified": sum(
            e["title"] == "Verified" and e["source"] == "llm" for e in events
        ),
    }


def summarize(folder):
    def load(name):
        return json.loads((folder / name).read_text(encoding="utf8"))

    pair = load("paired.json")
    checks = {c["step"]: c for c in load("checks.json")}
    (main,) = (folder / "main").glob("*.jsonl")
    samples, events = record(main)
    details = service_summary(samples, events)
    require(
        details["answered"]
        + sum(
            e["title"] == "Review cancelled" and e["detail"].get("parallel", False)
            for e in events
        )
        >= 3
        and details["errors"] == 0,
        "Missing review or API error",
    )
    for title in (
        "balanced",
        "API priority",
        "traffic",
        "cpu",
        "combined",
        "video",
        "gzip",
        "stretch outcome",
        "dual target verified",
        "recovered",
    ):
        check = checks[title]
        sample = next(s for s in samples if s["seq"] == check["seq"])
        require(
            sample == check["sample"]
            and not sample["failed"]
            and check["health"] == "stable",
            "Inconsistent checkpoint",
        )
    impossible = checks["unresolved"]["revision"]
    require(
        not any(
            e["title"] == "Verified" and e["revision"] == impossible for e in events
        ),
        "Unreachable target accepted",
    )
    require(
        checks["unresolved"]["health"] == "limited"
        and checks["unresolved"]["priority"]["limits"]["min_fps"] == 600,
        "Missing infeasible case",
    )
    details["recovery_seconds"] = checks["recovered"]["seconds"]
    details["model"] = next(
        e["detail"]["model"] for e in events if e["title"] == "LLM intervention"
    )
    for label, step in (
        ("manual", "stretch outcome"),
        ("automatic", "dual target verified"),
    ):
        check = checks[step]
        metrics = check["sample"]["metrics"]
        episode = [e for e in events if e["revision"] == check["revision"]]
        require(
            any(
                e["title"] == "LLM intervention"
                and e["detail"]["automatic"] == (label == "automatic")
                for e in episode
            ),
            "Review type mismatch",
        )
        details[label] = {
            "fps": metrics["fps"],
            "p95_ms": metrics["p95_ms"],
            "verified_by": next(
                e["source"] for e in episode if e["title"] == "Verified"
            ),
        }
    require(
        len(pair) == 2 and {x["strategy"] for x in pair} == {"hybrid", "traditional"},
        "Missing pair",
    )
    require(
        pair[0]["policy"] == pair[1]["policy"] and pair[0]["start"] == pair[1]["start"],
        "Mismatched conditions",
    )
    require(
        pair[0]["policy"]["limits"]["min_fps"] == 140
        and pair[0]["policy"]["limits"]["max_p95_ms"] == 28,
        "Unexpected target",
    )
    evaluated = {}
    for x in pair:
        require(
            len(x["session"]) == 32
            and all(c in "0123456789abcdef" for c in x["session"]),
            "Invalid session id",
        )
        samples, events = record(folder / (x["session"] + ".jsonl"))
        start = next(e for e in events if e["title"] == "Priority changed")
        subset = [e for e in events if e["revision"] == start["revision"]]
        end = next(e for e in subset if e["title"] == "Verified")
        changes = [
            e for e in subset if "readback" in e["detail"] and e["id"] < end["id"]
        ]
        require(
            start["detail"]["policy"] == x["policy"]
            and changes[0]["detail"]["readback"]["config"] == x["start"],
            "Initial state mismatch",
        )
        require(end["source"] == x["verified_by"], "Attribution mismatch")
        require(
            len(changes) - 1 == x["updates_after_initial"]
            and sum(len(e["detail"]["changes"]) for e in changes[1:])
            == x["fields_changed"],
            "Configuration tally mismatch",
        )
        require(
            round(end["time"] - start["time"], 2) == x["seconds"], "Duration mismatch"
        )
        for old, new in pairwise(changes):
            before_cfg, after_cfg = (
                e["detail"]["readback"]["config"] for e in (old, new)
            )
            require(
                {
                    k: [v, after_cfg[k]]
                    for k, v in before_cfg.items()
                    if v != after_cfg[k]
                }
                == new["detail"]["changes"],
                "Mismatched readback",
            )
        episode_samples = [s for s in samples if s["revision"] == start["revision"]]
        require(
            all(s["limits"] == x["policy"]["limits"] for s in episode_samples),
            "Different active limits",
        )
        require(
            x["status"] == "Verified"
            and len(changes) - 1
            <= 4 + sum(e["title"] == "Trial rejected" for e in subset),
            "Wrong result or too many trials",
        )
        follow = [m for m in episode_samples if m["time"] > end["time"]][:5]
        require(len(follow) == 5, "Short follow-up")
        measured_follow = {
            "windows": len(follow),
            "passed": sum(not m["failed"] for m in follow),
            "median": {
                k: round(statistics.median(m["metrics"][k] for m in follow), 2)
                for k in ("fps", "p95_ms", "cpu_pct", "pss_mib")
            },
        }
        require(
            measured_follow == x["follow_up"] and measured_follow["passed"] >= 4,
            "Follow-up mismatch",
        )
        replies = [e["detail"] for e in subset if e["title"] == "Model returned"]
        require(
            [m["seconds"] for m in replies] == x["review_seconds"]
            and [[c["action"] for c in m["proposal"]["ranked"]] for m in replies]
            == x["model_choices"],
            "Inconsistent review evidence",
        )
        require(
            any(
                e["title"] == "LLM intervention" and e["detail"]["automatic"]
                for e in subset
            )
            == (x["strategy"] == "hybrid"),
            "Unexpected handoff",
        )
        if x["strategy"] == "traditional":
            require(
                all(e["source"] != "llm" for e in subset), "Hybrid action on baseline"
            )
        measured = service_summary(
            [s for s in samples if s["revision"] == start["revision"]], subset
        )
        require(
            measured["requests"] == x["http_requests"]
            and measured["errors"] == x["http_errors"] == 0,
            "Request count mismatch",
        )
        parallel = any(
            e["title"] == "LLM intervention" and e["detail"].get("parallel")
            for e in subset
        )
        require(parallel == x.get("parallel", False), "Execution mode mismatch")
        if parallel:
            review = next(e for e in subset if e["title"] == "LLM intervention")
            stop = next(
                e
                for e in subset
                if e["title"] in ("Review cancelled", "Model returned")
            )
            require(
                any(
                    review["id"] < e["id"] < stop["id"] and e["source"] == "traditional"
                    for e in changes
                )
                and any(row.get("parallel_review") for row in episode_samples),
                "No concurrent feedback",
            )
        require(
            (
                measured["answered"] > 0
                or (parallel and any(e["title"] == "Review cancelled" for e in subset))
            )
            == (x["strategy"] == "hybrid"),
            "Unexpected tuning policy",
        )
        evaluated[x["strategy"]] = {
            **measured,
            **({"parallel": True} if parallel else {}),
            "seconds": x["seconds"],
            "updates": len(changes) - 1,
            "settings": x["fields_changed"],
            "verified_by": end["source"],
            "follow_up": x["follow_up"],
            "review_seconds": x["review_seconds"],
            "choices": x["model_choices"],
        }
    return {
        "runner": folder.name,
        "code": (folder / "revision.txt").read_text().strip(),
        "canary": details,
        "paired": evaluated,
    }


def report(root):
    result = [summarize(d) for d in sorted(root.glob("live-*")) if d.is_dir()]
    require(
        {r["runner"] for r in result} == {"live-1", "live-2", "live-3"}
        and len({r["code"] for r in result}) == 1
        and len({r["canary"]["model"] for r in result}) == 1,
        "Expected three matched runners",
    )
    medians = {
        mode: {
            key: statistics.median(r["paired"][mode][key] for r in result)
            for key in ["seconds", "updates", "settings"]
        }
        for mode in ("traditional", "hybrid")
    }
    return {"runs": result, "medians": medians}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifacts", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = report(args.artifacts)
    if args.output:
        args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf8")
    print(json.dumps(result["medians"]))
    for r in result["runs"]:
        x = r["canary"]
        y = r["paired"]["hybrid"]
        print(
            r["runner"],
            x["model"],
            "main",
            x["manual"],
            x["automatic"],
            "pair",
            y["verified_by"],
            y["choices"],
            y["follow_up"]["passed"],
        )
