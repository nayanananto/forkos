"""Model-facing evidence and auditable screening of independent proposals."""

from .controls import GZIP_LOADS, SPACE, legal

LABEL = {"pace": "input_ceiling_fps"}
LABELS = {k: LABEL.get(k, k) for k in SPACE}


def options(trials, load):
    current = trials[-1]["config"]
    choices = {"hold": current}
    for k, values in SPACE.items():
        if k == "compression" and load not in GZIP_LOADS:
            continue
        for v in values:
            cfg = {**current, k: v}
            if not any(t["config"] == cfg for t in trials):
                choices[f"{LABELS[k]}={v}"] = cfg
    return choices


def evidence(policy, trials, previous, docs, choices):
    """Preserve units and control semantics. Prior episodes have their own goals."""

    def summarize(t):
        metrics = t.get("metrics", {})
        return {
            "settings": {LABELS[k]: v for k, v in t["config"].items()},
            "measured": {
                k: round(metrics[k], 2) if isinstance(metrics[k], float) else metrics[k]
                for k in (
                    "fps",
                    "p95_ms",
                    "cpu_pct",
                    "pss_mib",
                    "errors",
                    "sql_ms",
                    "rps",
                    *(
                        (
                            "service_pss_mib",
                            "by_cpu",
                            "requests",
                            "queries",
                            "hits",
                            "entries",
                            "response_bytes",
                        )
                        if "service_pss_mib" in metrics
                        else ()
                    ),
                )
                if k in metrics
            },
        }

    load = docs.get("load", "normal")
    current = trials[-1]
    controls = [k for k in SPACE if k != "compression" or load in GZIP_LOADS]
    # Filter the local MCP reference by attached controls and relevant metrics.
    keys = controls + ["cores", "resolution"]
    if "max_p95_ms" in current.get("failed", []):
        keys.extend(["p95_ms", "sql_ms"])
    if "max_pss_mib" in current.get("failed", []):
        keys.append("pss_mib")
    if load in GZIP_LOADS:
        keys.append("load_help")
    if "min_fps" in current.get("failed", []):
        keys.extend(["fps", "readrate_help"])

    def history(t):
        entry = summarize(t)
        entry["measured"] = {
            k: v
            for k, v in entry["measured"].items()
            if k in ("fps", "p95_ms", "cpu_pct", "pss_mib", "errors")
        }
        return entry

    relevant = [t for t in previous if t.get("load") == load]
    return {
        "goal": policy["limits"],
        "load": load,
        "manual": {LABELS.get(k, k): docs[k] for k in keys if k in docs},
        "experience": [
            {**history(t), "met_own_goal": not t.get("failed", [])}
            for t in relevant[-1:]
        ],
        "observations": [history(t) for t in trials[-3:-1]],
        "now": summarize(current),
        "constraints": [
            f"{key[4:]} {op} {n}"
            for key, n in policy["limits"].items()
            for op in [">=" if key.startswith("min_") else "<="]
        ],
        "outside_limits": current.get("failed", []),
        "available_actions": list(choices),
    }


def screen(proposals, trials, policy, load, rejected=(), *, origin=None):
    """Check in model order. Never invent a replacement action or reorder the list."""
    checks = []
    selected = None
    current = trials[-1]["config"]
    for index, p in enumerate(proposals):
        cfg = p["config"]
        if not legal(cfg):
            raise ValueError("invalid setting")
        base = origin if origin is not None else current
        changed = [k for k in base if cfg[k] != base[k]]
        reason = None
        if len(changed) != 1 or ("compression" in changed and load not in GZIP_LOADS):
            reason = "Only one active setting can change per trial."
        else:
            key = changed[0]
            value = cfg[key]
            # Apply the model's single field on top of the live snapshot.
            # Feedback may have reached or passed its proposed level already.
            levels = SPACE[key]
            progress = levels.index(current[key]) - levels.index(base[key])
            remaining = levels.index(value) - levels.index(current[key])
            if progress and progress * remaining <= 0:
                reason = (
                    "This setting is already reached or conflicts with newer feedback."
                )
            cfg = {**current, key: value}
        if reason is None and (
            cfg in rejected or any(t["config"] == cfg for t in trials)
        ):
            reason = "This configuration has already been measured."
        elif reason is None and cfg["pace"] < policy["limits"]["min_fps"]:
            reason = f"The video input would be capped at {cfg['pace']} fps, below the requested {policy['limits']['min_fps']} fps."
        if not reason:
            selected = cfg
        checks.append(
            {"rank": index + 1, "action": p.get("action", "trial"), "blocked": reason}
        )
        if selected:
            break
    return selected, checks
