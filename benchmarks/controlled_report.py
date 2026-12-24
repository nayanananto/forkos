"""Check a completed controlled run against the worker and model transcripts."""

import hashlib

from forkos.director.review import options

from .gpu_trial import DIGEST, MODEL
from .hypothesis_audit import SELECTION, replay_prompt
from .live_report import require
from .model_comparison import load, ndjson, stats

ASSESS = "dc0915e125eede3132c2bac16543d2ad75281e257bed627551e5c9932a6592cf"


def ballot_input(samples):
    """Reconstruct the anonymous prompt from the last two worker records."""
    metrics = []
    for key, bound in samples[-1]["limits"].items():
        label = key[4:]
        side = "maximum" if key.startswith("max_") else "minimum"
        metrics.append(
            {
                "metric": label,
                side: bound,
                "readings": [s["metrics"][label] for s in samples],
            }
        )
    return {"measurements": metrics}


def check_probe(samples, expected, origin, probe, writes):
    epoch = probe["epoch"]
    rows = [s for s in samples if s["epoch"] == epoch]
    require(
        len(rows) == 6 and rows[0]["config"] == expected["config"],
        "Missing trial or warmup",
    )
    index = next(i for i, w in enumerate(writes) if w["epoch"] == epoch)
    before, during, after = writes[index - 1 : index + 2]
    require(
        before["config"] == after["config"] == origin
        and not after["trace_reset"]
        and during["trace_reset"]
        and during["config"] == expected["config"],
        "Wrong origin, trace or restore",
    )
    measured = rows[4:]
    require(
        probe
        == {
            **expected,
            "epoch": epoch,
            "seq": [s["seq"] for s in measured],
            "readings": ballot_input(measured),
        },
        "Altered measurement",
    )
    failed = sorted({k[4:] for s in measured for k in s["failed"]})
    return {
        **probe,
        "failed": failed,
        "eligible": not failed,
        "restore_epoch": after["epoch"],
    }


def select(ballots):
    deploy = [key for key, vote in ballots.items() if vote["decision"] == "deploy"]
    return deploy[0] if len(ballots) == 2 and len(deploy) == 1 else "hold"


def oracle(trials):
    # Set-valued only. No preference between two configurations that meet all limits.
    return [t["action"] for t in trials if t["eligible"]] or ["hold"]


def audit_trials(rows, calls, reverse):
    all_samples = [r["sample"] for r in rows if r["kind"] == "measurement"]
    writes = [
        r["event"]["detail"]["readback"]
        for r in rows
        if r["kind"] == "event" and "readback" in r["event"]["detail"]
    ]
    messages, trials, samples, incident = [], [], [], []
    stable, judging = False, False
    cores = chosen = prompt = nomination = origin = None
    nominated, ballots = [], {}
    for row in rows:
        kind = row["kind"]
        if kind == "measurement":
            s = row["sample"]
            if s["failed"] and stable:
                incident = []
                stable = False
            samples.append(s)
            incident.append(s)
        elif kind == "review":
            ctx = row["context"]
            require(
                ctx["policy"]["limits"] == samples[-1]["limits"]
                and ctx["docs"]["load"] == "normal",
                "Goal or workload leak",
            )
            prompt = replay_prompt(ctx, incident, samples, [], cores, [])
            choices = options(ctx["trials"], "normal")
            judging = False
        elif kind == "measured_review":
            require(len(trials) == 2 and not ballots, "Unexpected measured review")
            judging = True
        elif kind == "model_input":
            schema = row["schema"]
            if judging:
                test = trials[len(ballots)]
                expected = test["readings"]
                expected_hash = ASSESS
                keys = [m["metric"] for m in expected["measurements"]]
                fields = {
                    "violations": {
                        "type": "array",
                        "items": {"type": "string", "enum": keys},
                        "maxItems": len(keys),
                    },
                    "decision": {"type": "string", "enum": ["deploy", "reject"]},
                }
                require(
                    schema
                    == {
                        "type": "object",
                        "properties": fields,
                        "required": list(fields),
                        "additionalProperties": False,
                    },
                    "Different vote schema",
                )
            else:
                expected, expected_hash = prompt, SELECTION["diagnosis"]
                for key in ("binding_control", "alternative_control"):
                    require(
                        schema["properties"][key]["enum"]
                        == [a for a in choices if a != "hold"],
                        "Modified action menu",
                    )
            require(
                hashlib.sha256(row["system"].encode()).hexdigest() == expected_hash
                and row["context"] == expected,
                "Unexpected model inputs",
            )
            messages.append(
                {
                    "phase": "ranking" if judging else "diagnosis",
                    "input": row["context"],
                    "schema": schema,
                    "system": row["system"],
                    "output": None,
                }
            )
        elif kind == "model_output":
            require(
                messages and messages[-1]["output"] is None, "Unexpected model response"
            )
            reply = messages[-1]["output"] = row["result"]
            if judging:
                test["vote"] = ballots[test["action"]] = reply
            else:
                nomination = reply
        elif kind == "probe":
            if trials:
                require(
                    sum(s["epoch"] == trials[-1]["restore_epoch"] for s in samples)
                    >= 2,
                    "No gap between trials",
                )
            trial = check_probe(
                all_samples, nominated[len(trials)], origin, row["probe"], writes
            )
            require(trial["seq"][-1] == samples[-1]["seq"], "Stale probe")
            trials.append(trial)
        elif kind == "event":
            e = row["event"]
            title, d = e["title"], e["detail"]
            if title == "Linux connected":
                cores = d["inventory"]["cores"]
            elif title == "Verified":
                stable = True
            elif title == "Experiments nominated":
                p = d["proposal"]
                require(
                    nomination and nomination == p["nominations"], "Nominations changed"
                )
                names = [
                    nomination[k] for k in ("binding_control", "alternative_control")
                ]
                if reverse:
                    names.reverse()
                nominated = [{"action": k, "config": choices[k]} for k in names]
                origin = choices["hold"]
                require(
                    names[0] != names[1]
                    and p["ranked"] == nominated
                    and origin == samples[-1]["config"],
                    "Mismatched proposed settings",
                )
            elif title == "Measured review":
                require(
                    len(trials) == 2
                    and all(
                        s["epoch"] == trials[-1]["restore_epoch"] and s["failed"]
                        for s in samples[-2:]
                    ),
                    "Original problem not confirmed",
                )
            elif title == "Model returned" and judging:
                p = d["proposal"]
                chosen = select(ballots)
                require(
                    len(ballots) == 2
                    and p["ballots"] == ballots
                    and p["action"] == chosen,
                    "Vote overridden",
                )
            elif e["source"] == "llm" and "readback" in d:
                require(
                    chosen
                    and chosen != "hold"
                    and d["readback"]["config"] == choices[chosen]
                    and not d["readback"]["trace_reset"],
                    "Unexpected deployment",
                )
    require(len(messages) == len(calls), "Missing model call")
    for msg, call in zip(messages, calls):
        require(
            call["model"] == MODEL and call["phase"] == msg["phase"], "Unexpected model"
        )
        if msg["output"] is not None:
            require(
                call["status"] == "stop" and call["generated_tokens"] > 0,
                "No completion",
            )
    valid = oracle(trials) if len(trials) == 2 else []
    return messages, {
        "trials": trials,
        "chosen": chosen,
        "acceptable": valid,
        "matched": chosen in valid,
        "writes": len(writes),
    }


def audit_replays(root, result):
    folder = root / "live-3"
    rows = ndjson(folder / "measured.jsonl")
    calls = (
        ndjson(folder / "probe.ndjson") if (folder / "probe.ndjson").exists() else []
    )
    worker = next(
        m
        for m in load(folder / "device_after_probe.json")["models"]
        if m["digest"] == DIGEST
    )
    require(worker["size_vram"] >= worker["size"] * 0.95 > 0, "Replay GPU residency")
    require(
        len(calls) == 3 * len(rows)
        and all(
            c["model"] == MODEL and c["status"] == "stop" and c["generated_tokens"] > 0
            for c in calls
        ),
        "Missing replay evidence",
    )
    expected = []
    for pair in result["pairs"]:
        n = pair["round"]
        if len(pair["escalate"]["trials"]) == 2:
            expected.extend(
                (n, rev) for rev in ((True, False) if n == 2 else (False, True))
            )
    require(
        [(r["session"], r["reverse"]) for r in rows] == expected, "Unmatched replay"
    )
    for r in rows:
        live = result["pairs"][r["session"] - 1]["escalate"]
        actions = [t["action"] for t in live["trials"]]
        if r["reverse"]:
            actions.reverse()
        require(
            r["case"] == 1 and actions == r["order"] == list(r["ballots"]),
            "Unexpected order",
        )
        paired = {"X": actions[0], "Y": actions[1], "hold": "hold"}[r["paired_choice"]]
        require(
            r["independent"] == select(r["ballots"]) and r["paired"] == paired,
            "Changed replay vote",
        )
        for k in ("independent", "paired"):
            r[k + "_matched"] = r[k] in live["acceptable"]
    votes = [
        trial
        for p in result["pairs"]
        for trial in p["escalate"]["trials"]
        if trial.get("vote")
    ]
    return {
        "live_votes": {
            "count": len(votes),
            "exact_violations": sum(
                set(t["vote"]["violations"]) == set(t["failed"]) for t in votes
            ),
            "rejected_feasible": sum(
                t["eligible"] and t["vote"]["decision"] == "reject" for t in votes
            ),
            "approved_infeasible": sum(
                not t["eligible"] and t["vote"]["decision"] == "deploy" for t in votes
            ),
        },
        "replays": rows,
        "calls": stats(calls),
        "completed": len(rows) // 2,
        "live_matches": sum(p["escalate"]["matched"] for p in result["pairs"]),
        **{
            k: {
                "matches": sum(r[k + "_matched"] for r in rows),
                "stable_pairs": sum(
                    first[k] == second[k]
                    for first, second in zip(rows[::2], rows[1::2])
                ),
            }
            for k in ("independent", "paired")
        },
    }
