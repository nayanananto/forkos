"""Pointwise benchmark verification. Every decision is reconstructed from forecasts."""

import hashlib
import json

from forkos.director.pointwise import fields, inputs, score

from .gpu_trial import DIGEST, MODEL
from .live_report import require
from .model_comparison import load, ndjson, stats


def normalized_loss(request, measurement):
    # Recompute from the inequalities, independently of the controller.
    total = 0
    for constraint in request["limits"]:
        name, op, value = constraint.split()
        target = float(value)
        gap = measurement[name] - target if op == "<=" else target - measurement[name]
        total += max(0, gap) / max(1, target)
    return round(total, 6)


def audit_pair(requests, estimates):
    require(len(requests) == len(estimates) == 2, "Missing evaluation")
    evaluations = {}
    for req, estimate in zip(requests, estimates, strict=True):
        item = req["experiment"]
        name = item["action"]
        require(name not in evaluations and name != "hold", "Duplicate action")
        if "all_pass_pct" in estimate:
            score(estimate)
            net = estimate["all_pass_pct"] - estimate["new_violation_pct"]
            value = estimate["expected_value"]
            details = estimate
        else:
            from forkos.director.forecast import validate

            validate(req, estimate)
            before = normalized_loss(req, req["current"]["measured"])
            predicted = normalized_loss(req, estimate)
            net = round(before - predicted, 6)
            value = estimate[req["metric"]]
            details = {
                "forecast": estimate,
                "expected_value": value,
                "before_loss": before,
                "predicted_loss": predicted,
            }
        now = req["current"]["measured"][req["metric"]]
        effect = (
            "unchanged" if value == now else ("increase" if value > now else "decrease")
        )
        evaluations[name] = {
            "service": item["service"],
            **details,
            "score": net,
            "effect": effect,
        }
    a, b = evaluations
    sa, sb = evaluations[a]["score"], evaluations[b]["score"]
    pick = a if sa > max(sb, 0) else b if sb > max(sa, 0) else "hold"
    return {"action": pick, "assessments": evaluations}


def prediction(diag, review):
    name = review["action"]
    require(name != "hold", "Hold was applied")
    key = "primary" if name == diag["binding_control"] else "alternative"
    item = review["assessments"][name]
    metric = diag["metric"]
    effect = item["effect"]
    return (
        {"action": name, "hypothesis": key, "metric": metric, "direction": effect},
        {key: f"{item['service']} / {name} forecast for {metric}: {effect}."},
    )


def check_request(row, comparison, index, forecast=False):
    require(index in (0, 1), "Unexpected number of evaluations")
    expected = inputs(comparison)[index]
    require(
        row["context"] == expected and "candidates" not in expected,
        "Candidate leakage or wrong order",
    )
    properties = fields()
    if forecast:
        from forkos.director.forecast import fields as forecast_fields

        properties = forecast_fields(expected)
    require(
        row["schema"]
        == {
            "type": "object",
            "properties": properties,
            "required": list(properties),
            "additionalProperties": False,
        },
        "Evaluation schema mismatch",
    )


def completed(messages):
    rows = []
    requests = []
    forecasts = []
    for msg in messages:
        if msg["phase"] == "diagnosis":
            requests = []
            forecasts = []
        elif msg["output"] is not None:
            requests.append(msg["input"])
            forecasts.append(msg["output"])
            if len(forecasts) == 2:
                pair = audit_pair(requests, forecasts)
                rows.append((requests, pair))
    return rows


def verify_replays(requests, records, forecast=False):
    require(len(records) == 2 * len(requests), "Missing order probes")
    results = []
    for i, (pair, live) in enumerate(requests, 1):
        comparisons = {}
        for row, reverse in zip(
            records[2 * i - 2 : 2 * i],
            (False, True) if i % 2 else (True, False),
            strict=True,
        ):
            data = pair[::-1] if reverse else pair
            raw = json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode()
            actions = [item["experiment"]["action"] for item in data]
            require(
                row["case"] == i
                and row["reverse"] is reverse
                and row["actions"] == actions
                and row["input_sha256"] == hashlib.sha256(raw).hexdigest(),
                "Input or order mismatch",
            )
            estimates = [
                row["assessments"][name]["forecast"]
                if forecast
                else {k: row["assessments"][name][k] for k in fields()}
                for name in actions
            ]
            replay = audit_pair(data, estimates)
            require(
                row["assessments"] == replay["assessments"]
                and row["action"] == replay["action"],
                "Invalid replay winner",
            )
            comparisons[reverse] = replay
        ab, ba = comparisons[False], comparisons[True]
        results.append(
            {
                "case": i,
                "ab": ab["action"],
                "ba": ba["action"],
                "a": pair[0]["experiment"]["action"],
                "b": pair[1]["experiment"]["action"],
                "same": ab["action"] == ba["action"],
                "same_scores": all(
                    v["score"] == ba["assessments"][k]["score"]
                    for k, v in ab["assessments"].items()
                ),
                "same_estimates": ab["assessments"] == ba["assessments"],
                "matches_live": ab["action"] == ba["action"] == live["action"]
                if live
                else None,
                "estimates_ab": ab["assessments"],
                "estimates_ba": ba["assessments"],
            }
        )
    return {
        "total": len(results),
        "consistent": sum(r["same"] for r in results),
        "consistent_actions": sum(r["same"] and r["ab"] != "hold" for r in results),
        "consistent_holds": sum(r["same"] and r["ab"] == "hold" for r in results),
        "identical_scores": sum(r["same_scores"] for r in results),
        "identical_estimates": sum(r["same_estimates"] for r in results),
        "rows": results,
    }


def audit(root, conversations, prior):
    folder = root / "live-3"
    activations = load(folder / "device_after_probe.json")
    device = next(m for m in activations["models"] if m["digest"] == DIGEST)
    require(
        device["size_vram"] >= device["size"] * 0.95 > 0,
        "Insufficient replay GPU residency",
    )
    live = [pair for session in conversations.values() for pair in completed(session)]
    groups = {"live": live}
    if prior:
        groups["prior"] = [(inputs(ctx), None) for ctx in load(prior)]
    rows = ndjson(folder / "pointwise.jsonl")
    calls = ndjson(folder / "probe.ndjson")
    require(
        {r["source"] for r in rows} == {k for k, v in groups.items() if v},
        "Unexpected replay group",
    )
    require(
        len(calls) == 2 * len(rows)
        and all(
            c["status"] == "stop"
            and c["model"] == MODEL
            and c["phase"] == "ranking"
            and c["generated_tokens"] > 0
            for c in calls
        ),
        "Incomplete replay inference",
    )
    forecast = load(root / "experiment.json")["strategy"] == "pointwise_forecast"
    report = {
        key: verify_replays(items, [r for r in rows if r["source"] == key], forecast)
        for key, items in groups.items()
    }
    report["inference"] = stats(calls)
    return report
