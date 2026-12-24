"""Build a fresh, symmetric comparison from the current session only."""


def control(action):
    return action.partition("=")[0]


def comparison(evidence, diagnosis, reverse=False):
    """Retain both proposed actions. Omit their original roles and forecasts."""
    metric = diagnosis["metric"]
    candidates = [
        {"service": diagnosis["service"], "action": diagnosis["binding_control"]},
        {
            "service": diagnosis["alternative_service"],
            "action": diagnosis["alternative_control"],
        },
    ]
    if reverse:
        candidates.reverse()

    # Show raw observations, including unsuccessful numerical-controller changes.
    # Adjacent observations can be confounded by demand, so infer no causal effect.
    history = [*evidence["observations"], evidence["now"]]
    for item in candidates:
        key = control(item["action"])
        item["observed_settings"] = [
            {"setting": row["settings"][key], "measured": row["measured"][metric]}
            for row in history
            if metric in row["measured"]
        ]
        item["previous_tests"] = [
            {
                k: test[k]
                for k in (
                    "action",
                    "before",
                    "after",
                    "direction_matched",
                    "all_limits_met",
                )
            }
            | {
                "metric": test["prediction"]["metric"],
                "expected": test["prediction"]["direction"],
            }
            for test in evidence["experiments"]
            if control(test["action"]) == key
        ]
    return {
        "limits": evidence["constraints"],
        "outside_limits": evidence["outside_limits"],
        "metric": metric,
        "manual": evidence["manual"],
        "current": evidence["now"],
        "earlier_readings": [r["measured"] for r in evidence["preceding_windows"]],
        "completed_tests": [
            {k: v for k, v in trial.items() if k not in ("claim", "prediction")}
            | {
                "metric": trial["prediction"]["metric"],
                "expected": trial["prediction"]["direction"],
            }
            for trial in evidence["experiments"]
        ],
        "candidates": candidates,
    }


def review_fields(context):
    services = set()
    for value in context["current"]["measured"].values():
        if isinstance(value, dict):
            services.update(value)
    actions = [item["action"] for item in context["candidates"]]

    def enum(values):
        return {"type": "string", "enum": values}

    return {
        "required_direction": enum(["increase", "decrease", "unchanged"]),
        "driver": enum([*sorted(services), "uncertain"]),
        "first_effect": enum(["increase", "decrease"]),
        "second_effect": enum(["increase", "decrease"]),
        "action": enum([*actions, "hold"]),
    }


def choice(context, response):
    """Use the reviewer's actual selection and signed forecast, including mistakes."""
    spec = review_fields(context)
    if set(response) != set(spec) or any(
        response[k] not in v["enum"] for k, v in spec.items()
    ):
        raise ValueError("invalid independent review")
    if response["action"] == "hold":
        return None
    return response[
        "first_effect"
        if context["candidates"][0]["action"] == response["action"]
        else "second_effect"
    ]
