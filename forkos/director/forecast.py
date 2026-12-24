"""Pointwise counterfactual telemetry using the existing mixed-workload objective."""

import math

from benchmarks.mixed.control import score as violation

EVALUATE = (
    "Forecast the actual telemetry for the next measurement window if the proposed change alone "
    "is applied. Use the supplied readings, trends, control definitions and any previous experiments. "
    "Treat the proposed service label as unverified. Consider how the setting affects the workload "
    "and its competing goals. Return the predicted total for each metric in the same units as the "
    "measurements. Report your best estimate even if the result misses a limit. "
    "The limits are targets, not observations."
)


def goals(request):
    limits = {}
    for constraint in request["limits"]:
        key, op, number = constraint.split()
        if op not in (">=", "<=") or key not in request["current"]["measured"]:
            raise ValueError("unknown measurement or comparison")
        limits[("min_" if op == ">=" else "max_") + key] = float(number)
    return limits


def fields(request):
    return {key[4:]: {"type": "number", "minimum": 0} for key in goals(request)}


def validate(request, forecast):
    if (
        not isinstance(forecast, dict)
        or set(forecast) != set(fields(request))
        or any(
            type(v) not in (int, float) or not 0 <= v < math.inf
            for v in forecast.values()
        )
    ):
        raise ValueError("invalid workload forecast")


def decide(requests, estimates):
    if len(requests) != 2 or len(estimates) != 2:
        raise ValueError("incomplete forecast pair")
    shared = [{k: v for k, v in r.items() if k != "experiment"} for r in requests]
    if shared[0] != shared[1]:
        raise ValueError("inconsistent baseline")
    limits = goals(requests[0])
    now = requests[0]["current"]["measured"]
    before = violation(now, limits)
    metric = requests[0]["metric"]
    assessments = {}
    for req, forecast in zip(requests, estimates, strict=True):
        item = req["experiment"]
        name = item["action"]
        if name == "hold" or name in assessments:
            raise ValueError("invalid forecast candidate")
        validate(req, forecast)
        loss = violation(forecast, limits)
        value = forecast[metric]
        direction = (
            "increase"
            if value > now[metric]
            else "decrease"
            if value < now[metric]
            else "unchanged"
        )
        assessments[name] = {
            "service": item["service"],
            "forecast": forecast,
            "expected_value": value,
            "effect": direction,
            "before_loss": before,
            "predicted_loss": loss,
            "score": round(before - loss, 6),
        }
    best = max(a["score"] for a in assessments.values())
    winners = [k for k, a in assessments.items() if a["score"] == best and best > 0]
    return {
        "action": winners[0] if len(winners) == 1 else "hold",
        "assessments": assessments,
    }


async def evaluate(model, requests):
    if len(requests) != 2:
        raise ValueError("two forecasts required")
    estimates = []
    for req in requests:
        props = fields(req)
        schema = {
            "type": "object",
            "properties": props,
            "required": list(props),
            "additionalProperties": False,
        }
        forecast = await model.complete(EVALUATE, req, schema)
        validate(req, forecast)
        estimates.append(forecast)
    return decide(requests, estimates)
