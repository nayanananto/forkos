"""Score one proposal per stateless call. No candidate ordering or task-specific rules."""

import math

EVALUATE = (
    "Evaluate the single proposed change as a reversible experiment. Treat its service label as "
    "unverified. Estimate the total metric value after this change from the live measurements, "
    "control reference and earlier tests. Compare the plausible effect with the gap to the target. "
    "Account for changes in demand and any contrary evidence. Consider every limit. "
    "Give whole percentages from 0 to 100 for the chance both upcoming windows meet all limits, "
    "the risk of breaking a currently satisfied limit, and confidence in your estimates. "
    "Use the metric's original units for the expected value."
)


def fields():
    return {
        "expected_value": {"type": "number", "minimum": 0},
        **{
            key: {"type": "integer", "minimum": 0, "maximum": 100}
            for key in ("all_pass_pct", "new_violation_pct", "confidence_pct")
        },
    }


def inputs(review):
    """Keep one candidate per request. Never expose its position or competing prediction."""
    common = {k: v for k, v in review.items() if k != "candidates"}
    return [{**common, "experiment": c} for c in review["candidates"]]


def score(estimate):
    if not isinstance(estimate, dict) or set(estimate) != set(fields()):
        raise ValueError("unexpected estimate")
    for name, value in estimate.items():
        if name == "expected_value":
            if type(value) not in (float, int) or not 0 <= value < math.inf:
                raise ValueError("invalid metric forecast")
        elif type(value) is not int or not 0 <= value <= 100:
            raise ValueError("invalid percentage")
    return estimate["all_pass_pct"] - estimate["new_violation_pct"]


def decide(requests, estimates):
    """The two actions have identical rules. Hold on ties or no positive margin."""
    if len(requests) != 2 or len(estimates) != 2:
        raise ValueError("two complete evaluations required")
    assessments = {}
    for req, estimate in zip(requests, estimates, strict=True):
        item = req["experiment"]
        name = item["action"]
        if name in assessments or name == "hold":
            raise ValueError("duplicate or invalid nomination")
        value = score(estimate)
        start = req["current"]["measured"][req["metric"]]
        forecast = estimate["expected_value"]
        effect = (
            "increase"
            if forecast > start
            else "decrease"
            if forecast < start
            else "unchanged"
        )
        assessments[name] = {
            "service": item["service"],
            **estimate,
            "score": value,
            "effect": effect,
        }
    best = max(s["score"] for s in assessments.values())
    winners = [k for k, v in assessments.items() if v["score"] == best and best > 0]
    return {
        "action": winners[0] if len(winners) == 1 else "hold",
        "assessments": assessments,
    }


async def evaluate(model, requests):
    if len(requests) != 2:
        raise ValueError("incomplete pair")
    results = []
    for request in requests:
        schema = {
            "type": "object",
            "properties": fields(),
            "required": list(fields()),
            "additionalProperties": False,
        }
        result = await model.complete(EVALUATE, request, schema)
        score(result)
        results.append(result)
    return decide(requests, results)
