"""Offline audit of the predeclared paired workload and the model boundary."""

import argparse
import csv
import hashlib
import itertools
import json
from pathlib import Path
from statistics import median

from .gpu_trial import DIGEST, MODEL
from .live_report import measurements, require
from .model_comparison import load, ndjson, stats

# Hashes of the two plan prompts from before this experiment (bf97992).
SYSTEM = {
    "diagnosis": "7d7e1000b7e35143f48e8e159ca763ec56513eb4de1b8b8e6b6548ecb60d5323",
    "ranking": "b30eb5ce2f94d5ef9aaec32baacc7b4ba5ba8e3cd3f3486b65cb8f376dca666b",
}
GOALS = {
    "min_fps": 28,
    "max_p95_ms": 125,
    "max_cpu_pct": 85,
    "max_pss_mib": 310,
    "max_errors": 0,
}
BODY_BYTES = 40000 * 42 + 21
DEFAULT_WINDOWS = 26
SEEDS = (32, 182, 683)


def audit_prompts(
    rows, calls, hypotheses=False, structured=False, selection=False, pointwise=False
):
    hashes = SYSTEM
    if pointwise == "pointwise_forecast":
        from .hypothesis_audit import FORECAST as hashes
    elif pointwise:
        from .hypothesis_audit import POINTWISE as hashes
    elif selection:
        from .hypothesis_audit import SELECTION as hashes
    elif structured:
        from .hypothesis_audit import STRUCTURED as hashes
    elif hypotheses:
        from .hypothesis_audit import SYSTEM as hashes

    messages = []
    last = None
    for r in rows:
        if r["kind"] == "review":
            last = r["context"]
        elif r["kind"] == "model_input":
            ctx = r["context"]
            phase = (
                "diagnosis"
                if "binding_control" in r["schema"]["properties"]
                else "ranking"
            )
            require(
                hashlib.sha256(r["system"].encode()).hexdigest() == hashes[phase],
                "System prompt changed",
            )
            require(
                last
                and last["docs"]["load"] == "normal"
                and last["policy"]["limits"] == GOALS,
                "Model context mismatch",
            )
            if selection and phase == "ranking":
                require(
                    set(ctx)
                    == {
                        "limits",
                        "outside_limits",
                        "metric",
                        "manual",
                        "current",
                        "earlier_readings",
                        "completed_tests",
                        "experiment" if pointwise else "candidates",
                    },
                    "Unexpected review inputs",
                )
                current = ctx["current"]
            elif phase == "diagnosis" or hypotheses:
                require(
                    ctx["load"] == "normal" and ctx["goal"] == GOALS,
                    "Unexpected scenario metadata",
                )
                require(
                    set(ctx)
                    <= {
                        *(
                            {"preceding_windows", "experiments", "hypotheses"}
                            if hypotheses
                            else set()
                        ),
                        "goal",
                        "load",
                        "manual",
                        "experience",
                        "observations",
                        "now",
                        "constraints",
                        "outside_limits",
                        "available_actions",
                        "rejected_without_execution",
                    },
                    "Unexpected context",
                )
                require(
                    set(ctx["manual"])
                    <= {
                        "threads",
                        "preset",
                        "pool",
                        "cache",
                        "nice",
                        "input_ceiling_fps",
                        "cores",
                        "resolution",
                        "p95_ms",
                        "sql_ms",
                        "pss_mib",
                        "fps",
                        "readrate_help",
                    },
                    "Unexpected documentation",
                )
                current = ctx["now"]
            else:
                require(
                    set(ctx)
                    == {
                        "your_diagnosis",
                        "reference",
                        "current",
                        "required",
                        "violations",
                        "rejected_without_execution",
                        "available_actions",
                    },
                    "Unexpected ranking context",
                )
                current = ctx["current"]
            trial = last["trials"][-1]
            require(
                current["settings"]
                == {
                    ("input_ceiling_fps" if k == "pace" else k): v
                    for k, v in trial["config"].items()
                },
                "Changed model settings",
            )
            require(
                all(trial["metrics"][k] == v for k, v in current["measured"].items()),
                "Changed observation",
            )
            require(
                any(
                    t.get("sample", {}).get("metrics") == trial["metrics"]
                    and t["time"] <= r["time"]
                    for t in rows
                ),
                "Missing live observation",
            )
            messages.append(
                {
                    "phase": phase,
                    "system": r["system"],
                    "input": ctx,
                    "schema": r["schema"],
                    "output": None,
                }
            )
        elif r["kind"] == "model_output":
            require(
                messages and messages[-1]["output"] is None, "Unmatched model output"
            )
            messages[-1]["output"] = r["result"]
    require(
        len(calls) == len(messages), "Mismatch between messages and inference records"
    )
    for m, c in zip(messages, calls):
        require(
            c["phase"] == m["phase"] and c["model"] == MODEL,
            "Unexpected model or phase",
        )
        if m["output"] is not None:
            require(
                c["status"] == "stop" and c["generated_tokens"] > 0,
                "Missing inference evidence",
            )
    return messages


def settled(samples):
    return len(samples) >= 5 and all(not s["failed"] for s in samples[-5:])


def sustained_miss(samples):
    return any(
        a["failed"] and b["failed"] and a["epoch"] == b["epoch"]
        for a, b in itertools.pairwise(samples)
    )


def arm_report(
    root,
    label,
    limit,
    assisted="escalate",
    structured=False,
    reverse=None,
    pointwise=False,
):
    folder = root / label
    (file,) = folder.glob("*.jsonl")
    rows = ndjson(file)
    samples, events = measurements(rows)
    arm = "adaptive" if label == "adaptive" else assisted
    require(events[0]["detail"]["strategy"] == arm, "Unexpected controller")
    require(
        len(samples) == limit
        and all(s["load"] == "normal" and s["limits"] == GOALS for s in samples),
        "Changed exposure or goal",
    )
    writes = [e for e in events if "readback" in e["detail"]]
    epochs = {e["detail"]["readback"]["epoch"]: e for e in writes}
    require(len(writes) == len(epochs), "Duplicate worker acknowledgement")
    for s in samples:
        ack = epochs[s["epoch"]]["detail"]["readback"]
        require(
            s["config"] == ack["config"] and s["pids"]["video"] == ack["encoder"],
            "Unmatched readback",
        )
        m = s["metrics"]
        require(
            m["response_bytes"] % BODY_BYTES == 0
            and 0 <= m["entries"] <= s["config"]["cache"],
            "Unexpected payload or cache size",
        )
    require(
        sum(s["metrics"]["response_bytes"] for s in samples) > 0, "No complete exports"
    )
    timing = folder / "inference.ndjson"
    calls = ndjson(timing) if timing.exists() else []
    extra = {}
    if arm == "controlled":
        from .controlled_report import audit_trials

        messages, extra = audit_trials(rows, calls, reverse)
    else:
        messages = audit_prompts(
            rows, calls, arm == "hypothesis", structured, reverse is not None, pointwise
        )
    if arm == "hypothesis":
        from .hypothesis_audit import audit_learning

        extra["experiments"] = audit_learning(rows, structured, reverse, pointwise)
        if pointwise:
            from .point_report import completed

            extra["decisions"] = [selection for _, selection in completed(messages)]
        elif reverse is not None:
            from .hypothesis_audit import decisions

            extra["decisions"] = decisions(messages)
    reviews = [e for e in events if e["title"] == "LLM intervention"]
    actions = [e for e in writes if e["source"] == "llm"]
    if arm == "adaptive":
        require(
            not calls and not reviews and not any(e["source"] == "llm" for e in events),
            "Inference during baseline",
        )
    if actions:
        require(reviews and calls, "No model evidence")
    for action in actions:
        changes = action["detail"]["changes"]
        require(len(changes) == 1, "Multi-field intervention")
        key, delta = next(iter(changes.items()))
        option = ("input_ceiling_fps" if key == "pace" else key) + "=" + str(delta[1])
        if pointwise or arm == "controlled":
            proposal = next(
                e["detail"]["proposal"]
                for e in reversed(events)
                if e["title"] == "Model returned" and e["id"] < action["id"]
            )
            require(
                proposal["action"] == option, "Linux applied a different experiment"
            )
            continue
        previous = next(
            r
            for r in reversed(rows)
            if r["time"] <= action["time"] and r["kind"] == "model_output"
        )
        require(
            option
            in [previous["result"].get(k) for k in ("action", "second", "third")],
            "Not proposed by model",
        )
    corrections = [e for e in writes if e["note"].startswith("Adaptive correction")]
    pre = [e for e in corrections if not reviews or e["id"] < reviews[0]["id"]]
    attempts = []
    for e in pre:
        h = [
            s
            for s in samples
            if s["epoch"] == e["detail"]["readback"]["epoch"]
            and (not reviews or s["time"] <= reviews[0]["time"])
        ]
        attempts.append(sustained_miss(h))
    ok = settled(samples)
    active = epochs[samples[-1]["epoch"]]
    own = bool(
        actions
        and active in actions
        and ok
        and all(s["epoch"] == samples[-1]["epoch"] for s in samples[-5:])
    )
    if own:
        require(
            any(
                e["title"] == "Verified"
                and e["source"] == "llm"
                and e["id"] > active["id"]
                for e in events
            ),
            "Missing verification",
        )
    start = events[0]["time"]
    final = [s["metrics"] for s in samples[-5:]]
    return (
        {
            **extra,
            "controller": label,
            "success": ok,
            "missed_twice": sustained_miss(samples),
            "adaptive_before_review": attempts,
            "corrections": len(corrections),
            "reviews": len(reviews),
            "proposals": [
                e["detail"]["proposal"].get("action")
                for e in events
                if e["title"] == "Model returned"
            ],
            "applied": [e["detail"]["changes"] for e in actions],
            "model_final": own,
            "rollbacks": sum(e["title"] == "Trial rejected" for e in events),
            "initial": samples[0]["config"],
            "final": samples[-1]["config"],
            "review_pss": next(
                (
                    r["context"]["trials"][-1]["metrics"]["pss_mib"]
                    for r in rows
                    if r["kind"] == "review"
                ),
                None,
            ),
            "peak_pss": max(s["metrics"]["pss_mib"] for s in samples),
            "final_medians": {
                k: median(m[k] for m in final)
                for k in (
                    "fps",
                    "p95_ms",
                    "pss_mib",
                    "cpu_pct",
                    "rps",
                    "hits",
                    "queries",
                    "entries",
                )
            },
            "final_passes": sum(not s["failed"] for s in samples[-5:]),
            "total_errors": samples[-1]["totals"]["errors"],
            "reports": sum(s["metrics"]["response_bytes"] for s in samples)
            // BODY_BYTES,
            "calls": stats(calls),
            "events": [
                {
                    "t": round(e["time"] - start, 3),
                    "title": e["title"],
                    "source": e["source"],
                    "note": e["note"],
                    "change": e["detail"].get("changes", {}),
                }
                for e in events
                if e["title"]
                in (
                    "Settings applied",
                    "Profile applied",
                    "LLM intervention",
                    "Model returned",
                    "Proposal screened out",
                    "No trial needed",
                    "Verified",
                    "Limits unresolved",
                    "Trial rejected",
                    "Review cancelled",
                    "Model unavailable",
                    "Experiments nominated",
                    "Trial started",
                    "Trial measured",
                    "Measured review",
                    "Trials skipped",
                    "Review skipped",
                )
            ],
            "samples": [
                {
                    "t": round(s["time"] - start, 3),
                    "window": s["seq"],
                    "failed": s["failed"],
                    "source": epochs[s["epoch"]]["source"],
                    "config": s["config"],
                    "metrics": s["metrics"],
                }
                for s in samples
            ],
        },
        messages,
        calls,
    )


def rescue(baseline, assisted):
    return (
        not baseline["success"]
        and baseline["missed_twice"]
        and assisted["missed_twice"]
        and assisted["adaptive_before_review"] == [True, True]
        and assisted["model_final"]
    )


def intervention(root):
    """Only the capacity varies in the post-test session."""
    file = root / "live-3/intervention.jsonl"
    records = ndjson(file)
    expected = [256] * 13 + [16] * 8 + [256] * 13
    require(len(records) == len(expected), "Incomplete post-test check")
    reference = records[0]["sample"]
    result = []
    for i, (r, cap) in enumerate(zip(records, expected), 1):
        s, ack = r["sample"], r["ack"]
        require(
            s["config"] == ack["config"] == {**reference["config"], "cache": cap}
            and s["seq"] == i
            and s["epoch"] == ack["epoch"]
            and s["pids"] == reference["pids"]
            and s["load"] == "normal",
            "Different processes or controls during check",
        )
        m = s["metrics"]
        require(
            m["response_bytes"] > 0
            and m["response_bytes"] % BODY_BYTES == 0
            and m["entries"] <= cap,
            "Missing report payload",
        )
        ok = all(
            m[k[4:]] >= v if k.startswith("min_") else m[k[4:]] <= v
            for k, v in GOALS.items()
        )
        result.append(
            {
                "window": i,
                "capacity": cap,
                "pass": ok,
                **{
                    k: m[k]
                    for k in (
                        "entries",
                        "pss_mib",
                        "fps",
                        "p95_ms",
                        "cpu_pct",
                        "errors",
                        "queries",
                        "hits",
                    )
                },
            }
        )
    tail = []
    for group in (result[:13], result[13:21], result[21:]):
        recent = group[-5:]
        tail.append(
            {
                "capacity": group[0]["capacity"],
                "passes": sum(x["pass"] for x in recent),
                **{
                    k: median(x[k] for x in recent)
                    for k in ("pss_mib", "p95_ms", "cpu_pct", "fps", "queries")
                },
            }
        )
    return {"stages": tail, "windows": result}


def analyze(root):
    manifest = load(root / "experiment.json")
    act = load(root / "activation.json")
    require(
        manifest["strategy"]
        in (
            "blind_exports",
            "extended_exports",
            "hypotheses",
            "structured_hypotheses",
            "independent_selection",
            "pointwise",
            "pointwise_forecast",
            "controlled",
        )
        and act["model"] == MODEL
        and act["digest"] == DIGEST,
        "Different experiment",
    )
    pointwise = (
        manifest["strategy"]
        if manifest["strategy"] in ("pointwise", "pointwise_forecast")
        else None
    )
    selection = pointwise or manifest["strategy"] == "independent_selection"
    structured = selection or manifest["strategy"] == "structured_hypotheses"
    controlled = manifest["strategy"] == "controlled"
    hypotheses = controlled or structured or manifest["strategy"] == "hypotheses"
    assisted = (
        "controlled" if controlled else "hypothesis" if hypotheses else "escalate"
    )
    extended = manifest["strategy"] == "extended_exports" or hypotheses
    if hypotheses:
        require(
            not (root / "live-3/intervention.jsonl").exists(), "Unexpected post-test"
        )
    limit = 44 if extended else DEFAULT_WINDOWS
    devices = [root / "initial-device.json"]
    if extended:
        devices.append(root / "warmed-device.json")
    pairs = []
    conversations = {}
    calls = []
    control = None
    for n, seed in enumerate(SEEDS, 1):
        folder = root / f"live-{n}"
        require(
            (folder / "revision.txt").read_text().strip() == manifest["revision"],
            "Different source",
        )
        devices.append(folder / "device_after.json")
        protocol = load(folder / "protocol.json")
        order = [["adaptive", seed], [assisted, seed]]
        if n == 2:
            order.reverse()
            order.append([assisted, 0])
        require(
            protocol
            == {
                "arms": order,
                "windows": limit,
                "goal": {"priority": "api", "limits": GOALS},
                "model": MODEL,
            },
            "Protocol mismatch",
        )
        pair = {"round": n, "seed": seed}
        last = 0
        for strategy, stream in order:
            label = strategy if stream else "control"
            t = ndjson(next((folder / label).glob("*.jsonl")))[0]["time"]
            require(t > last, "Incorrect arm order")
            last = t
            info, prompts, measured = arm_report(
                folder,
                label,
                limit,
                assisted,
                structured,
                (n == 2) if selection or controlled else None,
                pointwise,
            )
            conversations[f"{n}-{label}"] = prompts
            calls.extend({**x, "round": n, "arm": label} for x in measured)
            if stream:
                pair["adaptive" if label == "adaptive" else "escalate"] = info
            else:
                control = info
        a, b = pair["adaptive"], pair["escalate"]
        require(a["initial"] == b["initial"], "Unmatched starting configurations")
        pair["rescued"] = rescue(a, b)
        pairs.append(pair)
    for path in devices:
        item = next(m for m in load(path)["models"] if m["digest"] == DIGEST)
        require(
            item["size_vram"] >= item["size"] * 0.95 > 0, "Insufficient GPU residency"
        )
    with (root / "device.csv").open() as f:
        busy = [
            r
            for r in csv.DictReader(f, skipinitialspace=True)
            if any(
                c["finished"] - c["wall_s"] <= float(r["epoch"]) <= c["finished"]
                for c in calls
            )
        ]
    return (
        {
            "manifest": manifest,
            "windows": limit,
            "post_test": intervention(root) if extended and not hypotheses else None,
            "model": MODEL,
            "goals": GOALS,
            "activation_s": act["first_activation_s"],
            "gpu_samples_during_calls": len(busy),
            "max_gpu_use_pct": max((int(r["util_pct"]) for r in busy), default=0),
            "rescues": sum(p["rescued"] for p in pairs),
            "baseline_successes": sum(p["adaptive"]["success"] for p in pairs),
            "assisted_successes": sum(p["escalate"]["success"] for p in pairs),
            "negative_control": control,
            "inference": stats(calls),
            "pairs": pairs,
        },
        conversations,
        calls,
    )


def export(root, dest, order_check=None, frozen_reviews=None):
    result, prompts, calls = analyze(root)
    if result["manifest"]["strategy"] == "controlled":
        from .controlled_report import audit_replays

        result["controlled"] = audit_replays(root, result)
    if result["manifest"]["strategy"] in ("pointwise", "pointwise_forecast"):
        from .point_report import audit as audit_pointwise

        result["pointwise"] = audit_pointwise(root, prompts, frozen_reviews)
    if order_check:
        from .order_report import audit

        require(
            result["manifest"]["strategy"] == "independent_selection",
            "Expected selection decisions",
        )
        result["order_check"] = audit(order_check, prompts)
    dest.mkdir(parents=True, exist_ok=True)
    for name, obj in (("summary", result), ("prompts", prompts)):
        (dest / (name + ".json")).write_text(
            json.dumps(obj, indent=2, allow_nan=False) + "\n", encoding="utf8"
        )
    if calls:
        with (dest / "calls.csv").open("w", encoding="utf8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(calls[0]), lineterminator="\n")
            w.writeheader()
            w.writerows(calls)
    template = (
        Path(__file__).resolve().parents[1] / "web/blind_exports.html"
    ).read_text(encoding="utf8")
    content = json.dumps(
        [result, prompts], separators=(",", ":"), allow_nan=False
    ).replace("<", r"\u003c")
    (dest / "ForkOS-Blind.html").write_text(
        template.replace("/*DATA*/", content), encoding="utf8"
    )
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--order-check", type=Path)
    parser.add_argument("--frozen-reviews", type=Path)
    args = parser.parse_args()
    result = export(
        args.source, args.destination, args.order_check, args.frozen_reviews
    )
    print(
        {
            k: v
            for k, v in result.items()
            if k not in ("pairs", "negative_control", "post_test")
        }
    )
    for pair in result["pairs"]:
        for name in ("adaptive", "escalate"):
            print(
                pair["round"],
                name,
                {
                    k: v
                    for k, v in pair[name].items()
                    if k
                    not in (
                        "controller",
                        "events",
                        "samples",
                        "initial",
                        "final",
                        "calls",
                    )
                },
            )
    print(
        "Negative control",
        result["negative_control"]["success"],
        result["negative_control"]["reviews"],
    )
