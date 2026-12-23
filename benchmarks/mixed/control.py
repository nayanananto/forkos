"""Controllers see the same telemetry. No controller imports the workload generator."""
import math
from .spec import SPACE


def misses(m, limits):
    return [k for k,v in limits.items()
            if (m[k[4:]] < v if k.startswith("min_") else m[k[4:]] > v)]


def score(m, limits):
    return round(sum(abs(m[k[4:]] - limits[k])/max(limits[k],1)
                     for k in misses(m,limits)),6)


def traditional(rows, limits):
    """Closed loop using measured deficits and available headroom."""
    best = min(rows, key=lambda r:r["loss"])
    m, c = best["metrics"], best["config"]
    latency = m["p95_ms"] > limits["max_p95_ms"] or m["errors"]
    cpu = m["cpu_pct"] > limits["max_cpu_pct"]
    memory = m["pss_mib"] > limits["max_pss_mib"]
    large = m["kib_frame"] > limits["max_kib_frame"]
    slow = m["fps"] < limits["min_fps"]
    x = c.copy()
    if latency:
        x["cache"] = min(256, max(64,c["cache"]*4))
        if m["pool_wait_ms"] > .2*limits["max_p95_ms"] and not cpu:
            x["pool"] = min(8, c["pool"]*2)
        x["nice"] = 5
    if cpu or memory:
        # Reserve CPU for other measured processes and include a small margin.
        video = max(1,m["by_cpu"]["video"])
        budget = video + limits["max_cpu_pct"] - m["cpu_pct"]
        target = max(1,min(c["threads"]-1,math.floor(c["threads"]*budget/video)))
        x["threads"] = max(t for t in SPACE["threads"] if t <= target)
        if memory:
            x["pool"] = max(1,c["pool"]//2)
    elif slow and not latency:
        x["threads"] = min(4,c["threads"]+1)
    presets = SPACE["preset"]
    p = presets.index(c["preset"])
    if large:
        p -= 1
    elif slow or memory or (cpu and m["fps"] < limits["min_fps"]*c["threads"]/x["threads"]):
        p += 1
    x["preset"] = presets[min(len(presets)-1,max(0,p))]
    # When the predicted move repeats a failed trial, explore its neighbours.
    candidates = [x]
    for key in ("preset","threads","cache","pool","nice"):
        values = SPACE[key]
        order = sorted(values,key=lambda v:abs(values.index(v)-values.index(x[key])))
        candidates.extend({**x,key:v} for v in order)
    return next(y for y in candidates if all(y != r["config"] for r in rows))


def route(arm, rows, calls):
    if arm != "hybrid":
        return arm
    # Consult Qwen at most once, after a measured feedback adjustment stalled
    # or a second adjustment still missed a limit.
    if not calls and len(rows)>1 and (rows[-1]["loss"] >= .9*rows[0]["loss"] or len(rows)>=3):
        return "agent"
    return "traditional"
