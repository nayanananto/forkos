"""Test competing explanations using only this incident's measured evidence."""

from .model import object_schema
from .review import evidence, options, summarize

DIAGNOSE = (
    "Identify the service that best explains the violated limit using the measurements over time. "
    "Propose two different falsifiable causes. For each, name a control and describe a testable effect "
    "in one short sentence. Use the observations and control manual. Check earlier predictions against "
    "outcomes and revise contradicted claims. Avoid assuming a cause just because a setting changed. "
    "Use uncertain when evidence is insufficient."
)
TEST = (
    "Select one hypothesis and one available action to test it. Consider the size and direction of "
    "the measured gap, the previous experiments and all constraints. Predict whether a measured metric "
    "will increase or decrease relative to the last sample before the change. Make the observation "
    "a short factual statement. Use hold if no useful experiment remains."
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
    fields = sorted({k.split("=")[0] for k in choices if k != "hold"})
    controls = enum([*fields, "uncertain"])
    sentence = {"type": "string", "maxLength": 96}
    diagnosis = await model.complete(
        DIAGNOSE,
        prompt,
        object_schema(
            {
                "service": enum([*sorted(services), "uncertain"]),
                "primary": sentence,
                "binding_control": controls,
                "alternative": sentence,
                "alternative_control": controls,
            }
        ),
    )
    if (
        diagnosis["service"] not in services | {"uncertain"}
        or any(
            diagnosis[key] not in controls["enum"]
            for key in ("binding_control", "alternative_control")
        )
        or any(
            not isinstance(diagnosis[key], str)
            or not diagnosis[key].strip()
            or len(diagnosis[key]) > 160
            for key in ("primary", "alternative")
        )
        or diagnosis["primary"].strip().casefold()
        == diagnosis["alternative"].strip().casefold()
    ):
        raise ValueError("invalid hypotheses")
    metrics = [key[4:] for key in policy["limits"]]
    spec = {
        "hypothesis": enum(["primary", "alternative"]),
        "action": enum(choices),
        "metric": enum(metrics),
        "direction": enum(["increase", "decrease"]),
        "observation": sentence,
    }
    answer = await model.complete(
        TEST, {**prompt, "hypotheses": diagnosis}, object_schema(spec)
    )
    if any(answer[k] not in v["enum"] for k, v in spec.items() if "enum" in v):
        raise ValueError("invalid prediction")
    note = answer["observation"]
    if not isinstance(note, str) or not note.strip() or len(note) > 160:
        raise ValueError("invalid observation")
    action = answer["action"]
    config = choices[action]
    return {
        "decision": "hold" if action == "hold" else "try",
        "action": action,
        "config": config,
        "observation": note,
        "hypotheses": diagnosis,
        "prediction": {
            key: answer[key] for key in ("hypothesis", "metric", "direction")
        },
        "ranked": [] if action == "hold" else [{"action": action, "config": config}],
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
