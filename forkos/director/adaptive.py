"""Constraint-aware feedback for the bounded Linux workload. No inference required."""

from math import ceil

from .controls import SPACE


def adaptive_config(trials, policy, load, rejected=(), cores=1):
    """Project the FPS floor onto the actuator grid, then adapt to measured contention.

    First provision the least input rate that can sustain demand. Avoid a cap
    exactly at the floor when there is room for sampling jitter. Estimate thread
    demand from video CPU time, leaving a quarter of each thread for variability.
    On continued misses search alternatives around the lowest observed loss.
    """
    lim = policy["limits"]
    floor = lim["min_fps"]
    feasible = [x for x in SPACE["pace"] if x >= floor]
    if not feasible:
        return None
    valid = [t for t in reversed(trials) if t["config"] not in rejected]
    if not valid:
        return None
    best = min(valid, key=lambda r: r["loss"])
    cfg, m = best["config"], best["metrics"]
    bad = set(best["failed"])
    cpu = m.get("by_cpu", {})
    crowded = m["cpu_pct"] >= 0.9 * lim["max_cpu_pct"]
    tight = m["pss_mib"] >= 0.93 * lim["max_pss_mib"]
    delay = bool(bad & {"max_p95_ms", "max_errors"})
    cap = feasible[0]
    if cap < 1.02 * floor and not crowded and len(feasible) > 1:
        cap = feasible[1]
    per_frame = cpu.get("video", m["cpu_pct"]) / max(m["fps"], 1)
    projected = per_frame * cap
    room = lim["max_cpu_pct"] - (m["cpu_pct"] - cpu.get("video", 0))
    saturated = "min_fps" in bad and cfg["pace"] >= floor
    # The input and the encoder can both bind. A faster preset reduces work
    # per frame. The thread count is a concurrency limit, not a CPU quota.
    need = ceil(projected * cores / 75)
    if saturated:
        need = max(need, cfg["threads"] + 1)
    if tight or crowded or projected > room:
        need = min(need, max(1, ceil(max(0, room) * cores / 75)))
    sizes = [n for n in SPACE["threads"] if n <= max(1, cores)]
    threads = min(sizes, key=lambda n: (abs(n - need), -n))
    if tight:
        threads = min(threads, 2)
    pool = cfg["pool"]
    if delay:
        miss_rate = m.get("rps", 0) * (
            1 - m.get("hits", 0) / max(m.get("requests", 0), 1)
        )
        demand = miss_rate * m.get("sql_ms", 0) / 1000
        pool = next(
            (n for n in SPACE["pool"] if n >= max(2, demand * 1.25)), max(SPACE["pool"])
        )
    base = dict(
        cfg,
        pace=cap,
        threads=threads,
        preset="ultrafast",
        pool=pool,
        cache=max(SPACE["cache"]),
        nice=5 if saturated and not delay else 15,
    )
    # Prefer additional service capacity under latency pressure, and fewer
    # encoder threads under memory or CPU pressure. Never repeat a live trial.
    options = [base]
    if delay:
        options.extend(dict(base, pool=n) for n in (4, 2, 1, 8))
    direction = -1 if saturated and not (tight or crowded) else 1
    options.extend(
        dict(base, threads=n)
        for n in sorted(sizes, key=lambda n: (abs(n - threads), direction * n))
    )
    options.extend(dict(base, pace=feasible[0], threads=n, nice=0) for n in sizes)
    seen = [r["config"] for r in trials] + list(rejected)
    return next((c for c in options if c not in seen), None)
