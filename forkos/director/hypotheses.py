"""Test competing explanations using only this incident's measured evidence."""

from .model import object_schema
from .review import evidence, options, summarize
from .selection import choice, comparison, review_fields

DIAGNOSE = (
    "Form two competing, measurable hypotheses for a violated metric. Use the per-service measurements "
    "over time, the control reference and any previous prediction errors. Choose the affected metric. "
    "For each hypothesis identify a responsible service, a concrete single-setting experiment and "
    "the predicted direction of change in that metric from the last pre-change sample. "
    "Use binding_control for the first action and alternative_control for a different action. "
    "Treat contradicted predictions as evidence when revising the hypotheses."
)
TEST = (
    "Independently review two unranked experiments. Their order is arbitrary and their service labels "
    "are unverified. Determine the direction required to meet the limit. Identify the service most "
    "likely to explain the gap using its measured contribution and trend. Estimate each action's effect "
    "on the metric afresh. Compare the plausible size and direction of the effects to the gap. "
    "Treat previous tests as observations under changing demand. If an earlier trial failed, explore "
    "a different mechanism unless the measurements support another test of the same control. "
    "Choose the action most likely to meet all limits or hold if neither is useful."
)


def enum(values):
    return {"type": "string", "enum": list(values)}


def recent(samples):
    """Only expose the standard observation fields, ordered from oldest to newest."""
    return [summarize(row) for row in list(samples)[-5:-1]]


async def propose(model, policy, trials, previous, docs):
    choices = options(trials, docs["load"])
    for blocked in docs["screening"]:
        choices.pop(blocked["action"], None)
    prompt = evidence(policy, trials, previous, docs, choices)
    prompt["preceding_windows"] = docs["preceding_windows"]
    prompt["experiments"] = docs["experiments"]
    prompt["rejected_without_execution"] = docs["screening"]
    services = set()
    for series in prompt["now"]["measured"].values():
        if isinstance(series, dict):
            services.update(series)
    actions = [key for key in choices if key != "hold"]
    if len(actions) < 2:
        return {
            "decision": "hold",
            "config": choices["hold"],
            "action": "hold",
            "ranked": [],
            "observation": "Insufficient distinct experiments.",
        }
    service = enum([*sorted(services), "uncertain"])
    prediction = enum(["increase", "decrease"])
    fields = {
        "metric": enum(key[4:] for key in policy["limits"]),
        "service": service,
        "binding_control": enum(actions),
        "direction": prediction,
        "alternative_service": service,
        "alternative_control": enum(actions),
        "alternative_direction": prediction,
    }
    diagnosis = await model.complete(DIAGNOSE, prompt, object_schema(fields))
    if any(diagnosis[k] not in v["enum"] for k, v in fields.items()):
        raise ValueError("invalid hypothesis field")
    candidates = {
        "primary": (
            diagnosis["service"],
            diagnosis["binding_control"],
            diagnosis["direction"],
        ),
        "alternative": (
            diagnosis["alternative_service"],
            diagnosis["alternative_control"],
            diagnosis["alternative_direction"],
        ),
    }
    proposals = [item[1] for item in candidates.values()]
    if proposals[0] == proposals[1]:
        raise ValueError("duplicate experiments")
    metric = diagnosis["metric"]
    review = comparison(
        prompt, diagnosis, reverse=getattr(model, "reverse_candidates", False)
    )
    answer = await model.complete(TEST, review, object_schema(review_fields(review)))
    direction = choice(review, answer)
    action = answer["action"]
    if direction is None:
        return {
            "decision": "hold",
            "config": choices["hold"],
            "action": "hold",
            "ranked": [],
            "observation": "Neither experiment selected.",
            "review": answer,
            "diagnosis": diagnosis,
        }
    chosen = "primary" if action == proposals[0] else "alternative"
    claims = {}
    for key, (label, option, _) in candidates.items():
        first = option == review["candidates"][0]["action"]
        effect = answer["first_effect" if first else "second_effect"]
        claims[key] = f"{label} / {option} would {effect} {metric}."
    config = choices[action]
    return {
        "decision": "try",
        "action": action,
        "config": config,
        "observation": claims[chosen],
        "hypotheses": claims,
        "diagnosis": diagnosis,
        "review": answer,
        "prediction": {
            "hypothesis": chosen,
            "metric": metric,
            "direction": direction,
        },
        "ranked": [{"action": action, "config": config}],
    }


def begin(result, before, epoch):
    prediction = result["prediction"]
    return {
        "epoch": epoch,
        "claim": result["hypotheses"][prediction["hypothesis"]],
        "action": result["action"],
        "prediction": prediction,
        "before_seq": before["seq"],
        "before": before["metrics"][prediction["metric"]],
    }


def compare(test, readings):
    """Evaluate the signed prediction separately from meeting all targets."""
    metric = test["prediction"]["metric"]
    values = [r["metrics"][metric] for r in readings]
    delta = sum(values) / len(values) - test["before"]
    actual = "increase" if delta > 0 else "decrease" if delta < 0 else "unchanged"
    return {
        **test,
        "after_seq": [r["seq"] for r in readings],
        "after": values,
        "mean_change": round(delta, 4),
        "observed": actual,
        "direction_matched": actual == test["prediction"]["direction"],
        "misses": [r["failed"] for r in readings],
        "all_limits_met": all(not r["failed"] for r in readings),
    }
