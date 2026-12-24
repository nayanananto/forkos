"""Small closed-loop controller. Measurements, not model claims, determine acceptance."""

from benchmarks.mixed.control import misses

from .controls import GZIP_LOADS, SPACE

METRIC = {
    "min_fps": "video speed",
    "max_p95_ms": "API latency",
    "max_cpu_pct": "CPU",
    "max_pss_mib": "memory",
    "max_errors": "request errors",
}


def assess(m, p):
    limits = p["limits"]
    bad = misses(m, limits)
    weights = {"api": "max_p95_ms", "video": "min_fps", "database": "max_p95_ms"}
    loss = sum(
        (3 if key == weights.get(p["priority"]) else 1)
        * abs(limits[key] - m[key[4:]])
        / max(1, limits[key])
        for key in bad
    )
    return bad, round(loss, 5)


def next_config(trials, p, mode, rejected=()):
    row = min(
        (t for t in reversed(trials) if t["config"] not in rejected),
        key=lambda r: r["loss"],
    )
    bad = row["failed"]
    cfg = row["config"]
    x = cfg.copy()

    def move(k, delta):
        levels = SPACE[k]
        return levels[max(0, min(len(levels) - 1, levels.index(cfg[k]) + delta))]

    if "max_p95_ms" in bad or "max_errors" in bad:
        x.update(cache=256, nice=15, pool=4)
        if p["priority"] != "video":
            x.update(pace=move("pace", -1), threads=1)
    if "min_fps" in bad:
        x.update(preset=move("preset", 1), pace=move("pace", 1))
        if "max_cpu_pct" not in bad and "max_p95_ms" not in bad:
            x.update(threads=move("threads", 1), nice=move("nice", -1))
    if "max_cpu_pct" in bad or "max_pss_mib" in bad:
        x.update(threads=move("threads", -1), preset=move("preset", 1), cache=256)
        if "min_fps" not in bad:
            x.update(pace=move("pace", -1))
        if mode in GZIP_LOADS:
            x["compression"] = 1
    if "max_pss_mib" in bad:
        x.update(pool=1)
    options = [
        x,
        dict(x, preset=move("preset", 2)),
        dict(x, threads=1, preset="superfast"),
        dict(x, threads=2, preset="ultrafast"),
    ]
    return next((c for c in options if not any(r["config"] == c for r in trials)), None)


def reason(failed):
    return ", ".join(METRIC[k] for k in failed)
