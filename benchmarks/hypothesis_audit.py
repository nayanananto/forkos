"""Offline replay of the hypothesis protocol. Never imported by the live worker."""

import hashlib
import itertools
import json
from statistics import mean

from forkos.director.review import evidence, options, summarize

from .live_report import require

# Fixed before reviewing any outcomes. Reference text is from the earlier extended run.
SYSTEM = {
    "diagnosis": "29e5566bea9593ee3de3fae102192f8bdfe1e4035786aacd057d8db887cde0b1",
    "ranking": "6b1a4abc9b146c4b7692c8fd4126097d5a41fb22d53ccebfe704126a6c41f2c4",
}
STRUCTURED = {
    "diagnosis": "88a2ce50a23a401b8752433761e9424025524340be67b7098a4cb6f4f6748bd9",
    "ranking": "2d6b48055d2c00a6eebe7ce52666df0527a47ad0b871fbd07570ecfd7551cba1",
}
SELECTION = {
    "diagnosis": "88a2ce50a23a401b8752433761e9424025524340be67b7098a4cb6f4f6748bd9",
    "ranking": "39dc61704cf3ec5473f4c41c60b7a2095b44f3769280277cb3c305d667e0d678",
}
POINTWISE = {
    **SELECTION,
    "ranking": "bbfdd5546bcb11e4352392ede6c518d714495d90df5e42ab3eff5b3ed6ff8020",
}
FORECAST = {
    **SELECTION,
    "ranking": "183b9c72931fc27d827409953a35b29bc3c2daab4412923418724de43f101ed8",
}
REFERENCE = "3990241e89ac164684d59d502e2cfa851f236eb29b7d6c59090eb5141b3c4ff5"


def replay_prompt(context, incident, samples, experiments, cores, screened):
    docs = context["docs"]
    static = {
        k: v
        for k, v in docs.items()
        if k
        not in (
            "cores",
            "screening",
            "readrate_help",
            "load_help",
            "preceding_windows",
            "experiments",
        )
    }
    require(
        hashlib.sha256(json.dumps(static, sort_keys=True).encode()).hexdigest()
        == REFERENCE
        and docs["cores"] == cores,
        "Reference changed",
    )
    require(docs["screening"] == screened, "Unexpected screening hints")
    trials = context["trials"]
    for trial in trials + context["previous"]:
        require(
            any(
                all(t[k] == trial[k] for k in ("config", "metrics", "failed"))
                for t in samples
            ),
            "Unobserved experience",
        )
    require(
        incident
        and trials[-1]["metrics"] == incident[-1]["metrics"]
        and trials[-1]["config"] == incident[-1]["config"],
        "Stale context",
    )
    choices = options(trials, "normal")
    for blocked in screened:
        choices.pop(blocked["action"], None)
    expected = evidence(context["policy"], trials, context["previous"], docs, choices)
    expected.update(
        preceding_windows=[summarize(s) for s in incident[-5:-1]],
        experiments=list(experiments[-2:]),
        rejected_without_execution=list(screened),
    )
    require(
        expected["preceding_windows"] == docs["preceding_windows"]
        and expected["experiments"] == docs["experiments"],
        "Trial history mismatch",
    )
    return expected


def verify_test(test, before, after, action, diagnosis, epoch):
    require(
        len(after) == 2 and all(s["epoch"] == epoch for s in after), "Missing readbacks"
    )
    prediction = {k: action[k] for k in ("hypothesis", "metric", "direction")}
    metric = action["metric"]
    start = before["metrics"][metric]
    values = [s["metrics"][metric] for s in after]
    delta = mean(values) - start
    actual = "increase" if delta > 0 else "decrease" if delta < 0 else "unchanged"
    require(
        test
        == {
            "epoch": epoch,
            "claim": diagnosis[action["hypothesis"]],
            "action": action["action"],
            "prediction": prediction,
            "before_seq": before["seq"],
            "before": start,
            "after_seq": [s["seq"] for s in after],
            "after": values,
            "mean_change": round(delta, 4),
            "observed": actual,
            "direction_matched": actual == action["direction"],
            "misses": [s["failed"] for s in after],
            "all_limits_met": all(not s["failed"] for s in after),
        },
        "Experiment differs from model prediction or measured result",
    )


def selected_prediction(diagnosis, action):
    selected = action["action"]
    require(
        selected in (diagnosis["binding_control"], diagnosis["alternative_control"])
        and diagnosis["binding_control"] != diagnosis["alternative_control"],
        "Action does not distinguish candidates",
    )
    first = selected == diagnosis["binding_control"]
    which = "primary" if first else "alternative"
    service = diagnosis["service" if first else "alternative_service"]
    direction = diagnosis["direction" if first else "alternative_direction"]
    metric = diagnosis["metric"]
    return (
        {
            "action": selected,
            "hypothesis": which,
            "metric": metric,
            "direction": direction,
        },
        {which: f"{service} / {selected} would {direction} {metric}."},
    )


def reviewed_prediction(diagnosis, reply, comparison):
    """Independently match the chosen option to its forecast in presentation order."""
    name = reply["action"]
    arms = [x["action"] for x in comparison["candidates"]]
    require(name in arms and len(set(arms)) == 2, "Unexpected reviewer action")
    expected = reply["first_effect" if arms.index(name) == 0 else "second_effect"]
    first = name == diagnosis["binding_control"]
    key = "primary" if first else "alternative"
    service = diagnosis["service" if first else "alternative_service"]
    metric = diagnosis["metric"]
    return (
        {"action": name, "hypothesis": key, "metric": metric, "direction": expected},
        {key: f"{service} / {name} would {expected} {metric}."},
    )


def decisions(messages):
    results = []
    for prev, current in itertools.pairwise(messages):
        if current["phase"] != "ranking" or not current["output"]:
            continue
        ctx = current["input"]
        reply = current["output"]
        candidates = ctx["candidates"]
        name = reply["action"]
        prior = ctx["completed_tests"]
        require(prev["phase"] == "diagnosis" and prev["output"], "Missing nomination")
        index = next(
            (i for i, x in enumerate(candidates, 1) if x["action"] == name), None
        )
        require(index or name == "hold", "Action absent from menu")
        results.append(
            {
                "options": [x["action"] for x in candidates],
                "selected": name,
                "position": index,
                "original_position": (
                    1 if name == prev["output"]["binding_control"] else 2
                )
                if index
                else None,
                "driver": reply["driver"],
                "required_direction": reply["required_direction"],
                "forecast": reply["first_effect" if index == 1 else "second_effect"]
                if index
                else None,
                "retry": bool(prior),
                "changed_control": (
                    name.split("=")[0] != prior[-1]["action"].split("=")[0]
                )
                if prior and index
                else None,
            }
        )
    return results


def audit_learning(rows, structured=False, reverse=None, pointwise=False):
    samples, incident, experiments, completed, screened = [], [], [], [], []
    stable = False
    active = None
    prompt = None
    diagnosis = None
    action = None
    cores = None
    review = None
    estimates = []
    for row in rows:
        kind = row["kind"]
        if kind == "measurement":
            s = row["sample"]
            if s["failed"] and stable:
                incident, experiments = [], []
                stable = False
            samples.append(s)
            incident.append(s)
        elif kind == "event":
            e = row["event"]
            title = e["title"]
            d = e["detail"]
            if title == "Linux connected":
                cores = d["inventory"]["cores"]
            elif title == "LLM intervention":
                screened = []
            elif title == "Proposal screened out":
                screened.append({"action": d["action"], "reason": d["blocked"]})
            elif title == "Model returned" and pointwise:
                require(
                    action
                    and d["proposal"]["review"] == action
                    and d["proposal"]["action"] == action["action"]
                    and d["proposal"]["diagnosis"] == diagnosis,
                    "Live selection does not match model estimates",
                )
            elif title == "Settings applied" and e["source"] == "llm":
                require(active is None and action and diagnosis, "Missing prediction")
                if pointwise:
                    from .point_report import prediction

                    reply, claims = prediction(diagnosis, action)
                elif reverse is not None:
                    reply, claims = reviewed_prediction(diagnosis, action, review)
                elif structured:
                    reply, claims = selected_prediction(diagnosis, action)
                else:
                    reply, claims = action, diagnosis
                active = (samples[-1], reply, claims, d["readback"]["epoch"])
            elif title == "Verified":
                require(active is None, "Trial accepted without evaluation")
                stable = True
            elif title == "Trial rejected":
                require(active is None, "Trial rejected without evaluation")
        elif kind == "review":
            prompt = replay_prompt(
                row["context"], incident, samples, experiments, cores, screened
            )
            diagnosis = action = None
            estimates = []
        elif kind == "model_input":
            props = row["schema"]["properties"]
            first = "binding_control" in props
            expected = prompt if first else {**prompt, "hypotheses": diagnosis}
            if reverse is not None and not first:
                from forkos.director.selection import comparison, review_fields

                require(diagnosis is not None, "Missing first-stage model output")
                expected = review = comparison(prompt, diagnosis, reverse)
                if pointwise:
                    from .point_report import check_request

                    check_request(
                        row, review, len(estimates), pointwise == "pointwise_forecast"
                    )
                    continue
                require(
                    row["schema"]["properties"] == review_fields(review),
                    "Invalid selection schema",
                )
                actions = [
                    diagnosis["binding_control"],
                    diagnosis["alternative_control"],
                ]
                if reverse:
                    actions.reverse()
                require(
                    [item["action"] for item in review["candidates"]] == actions
                    and props["action"]["enum"] == [*actions, "hold"],
                    "Changed review order or actions",
                )
                require(
                    row["context"] == expected,
                    "Selection differs from measured evidence",
                )
                continue
            require(row["context"] == expected, "Unexpected model input")
            if structured and first:
                available = [c for c in prompt["available_actions"] if c != "hold"]
                require(
                    props["binding_control"]["enum"]
                    == props["alternative_control"]["enum"]
                    == available,
                    "Missing untried actions",
                )
                require(
                    props["metric"]["enum"] == [k[4:] for k in prompt["goal"]],
                    "Unexpected metric restriction",
                )
            elif structured:
                require(
                    diagnosis
                    and props["action"]["enum"]
                    == [
                        diagnosis["binding_control"],
                        diagnosis["alternative_control"],
                        "hold",
                    ],
                    "Model choices changed between calls",
                )
            elif not first:
                require(
                    diagnosis
                    and props["action"]["enum"] == prompt["available_actions"],
                    "Action set restricted",
                )
        elif kind == "model_output":
            if diagnosis is None:
                diagnosis = row["result"]
            elif pointwise:
                from .point_report import audit_pair, inputs

                estimates.append(row["result"])
                if len(estimates) == 2:
                    action = audit_pair(inputs(review), estimates)
            else:
                action = row["result"]
        elif kind == "experiment":
            require(active is not None, "Unmatched experiment")
            test = row["experiment"]
            before, choice, claims, epoch = active
            verify_test(test, before, samples[-2:], choice, claims, epoch)
            experiments.append(test)
            completed.append(test)
            active = None
    return completed
