"""Local, validated priority changes. Model output can never introduce a numeric limit."""

import re

from .controls import BASE, GZIP_LOADS

# Target rate, latency, workload CPU share, sampled proportional memory.
PROFILES = {
    "balanced": (32, 85, 85, 540),
    "api": (16, 28, 80, 540),
    "video": (76, 160, 92, 600),
    "database": (18, 40, 80, 540),
}
BOUNDS = {
    "min_fps": (1, 5000),
    "max_p95_ms": (1, 5000),
    "max_cpu_pct": (1, 100),
    "max_pss_mib": (32, 8192),
}
NAMES = {
    "min_fps": r"fps|frames per second",
    "max_cpu_pct": r"cpu(?: usage)?",
    "max_p95_ms": r"p95|latency|response time|লেটেন্সি",
    "max_pss_mib": r"memory|ram|মেমোরি",
}
NUMBER = r"(\d+(?:\.\d+)?)"
WORDS = {
    "api": r"api|website|web(?: server)?|requests?|এপিআই|ওয়েব",
    "database": r"database|db|sql|postgres(?:ql)?|ডেটাবেস",
    "video": r"video|ffmpeg|encod(?:e|ing|er)|render(?:ing)?|ভিডিও",
    "balanced": r"balance(?:d)?|normal|reset|সমান|স্বাভাবিক|ব্যালেন্স",
}


def policy(name, overrides=None):
    if name not in PROFILES:
        raise ValueError("Choose API, database, video or balanced.")
    goals = dict(zip(BOUNDS, PROFILES[name]))
    for k, v in (overrides or {}).items():
        if k not in BOUNDS or not BOUNDS[k][0] <= v <= BOUNDS[k][1]:
            raise ValueError(f"{k} must be in the range {BOUNDS.get(k)}.")
        goals[k] = v
    return {"priority": name, "limits": {**goals, "max_errors": 0}}


def read_request(text, previous):
    s = " ".join(text.lower().split())
    if (
        not s
        or len(s) > 320
        or re.search(
            r"(?<!\w)(never|don['’]t|not|stop|kill|disable|delete|ignore|না)(?!\w)", s
        )
    ):
        raise ValueError(
            "Use a positive priority request such as “Prioritize the API” without system commands."
        )
    if re.search(r"[-−]\s*\d|[;\x60{}]|\$\(", s):
        raise ValueError("Use a positive target without system commands.")
    if re.search(
        r"\b(gpu|disk|network|battery|ssd|bandwidth|iops|watt|temperature)\b", s
    ):
        raise ValueError("This lab manages video speed, API latency, CPU and memory.")
    limits = {}
    spans = {}
    units = {
        "min_fps": r"fps",
        "max_cpu_pct": "%",
        "max_p95_ms": "ms",
        "max_pss_mib": r"mib|mb|gb|gib",
    }
    lower = r"at least|over|above|minimum|min|>=|>|কমপক্ষে"
    upper = r"at most|under|below|less than|within|maximum|max|<=|<|নিচে"
    for k, field in NAMES.items():
        unit = units[k]
        matches = list(
            re.finditer(r"(?<![\w.])" + NUMBER + r"\s*(?:" + unit + r")(?!\w)", s)
        )
        # A number with no unit needs an adjacent metric.
        matches += list(
            re.finditer(
                r"(?<!\w)(?:"
                + field
                + r")\s*(?:to|cap|limit|at|of|er|=|:)?\s*(?:"
                + lower
                + "|"
                + upper
                + r")?\s*"
                + NUMBER
                + r"(?!\d|\.\d)",
                s,
            )
        )
        for m in matches:
            raw = m.group(1)
            i, j = m.span(1)
            if (i, j) in spans:
                if spans[i, j] != k:
                    raise ValueError("The metric and unit disagree.")
                continue
            prefix = s[max(0, i - 32) : i].strip()
            if re.search(
                r"(?:" + (upper if k == "min_fps" else lower) + r")\s*$", prefix
            ):
                raise ValueError(
                    "Use a minimum for FPS and ceilings for CPU, memory and latency."
                )
            opposite = upper if k == "min_fps" else lower
            if re.search(
                r"(?:\b(?:" + opposite + r"))\s+(?:" + field + r")\s*$", prefix
            ):
                raise ValueError("Use minimum FPS and maximum CPU, memory and latency.")
            val = float(raw)
            if k == "max_pss_mib" and re.match(r"\s*gi?b", s[j:]):
                val *= 1024
            if val != int(val) or k in limits:
                raise ValueError("Use one whole-number target per metric.")
            limits[k] = int(val)
            spans[i, j] = k
    if any(m.span() not in spans for m in re.finditer(r"(?<![a-z\d])\d+(?:\.\d+)?", s)):
        raise ValueError("Use units such as 45 FPS, CPU 80%, 100 ms or RAM 500 MiB.")
    # Validate before any model request.
    policy("balanced", limits)
    found = {
        k
        for k, pat in WORDS.items()
        if re.search(r"(?<!\w)(?:" + pat + r")(?![a-z])", s)
    }
    if len(found) == 1:
        name = next(iter(found))
    elif not found and limits:
        name = previous["priority"]
    else:
        name = None
    if not found and limits and not re.search(r"\b(reset|default)\b", s):
        limits = {**{k: previous["limits"][k] for k in BOUNDS}, **limits}
    return name, limits


def initial(p, mode):
    focus = p["priority"]
    cfg = BASE.copy()
    if focus == "video":
        cfg.update(threads=3, preset="veryfast", pace=120, cache=64, nice=0)
    elif focus in ("api", "database"):
        cfg.update(
            threads=1,
            preset="veryfast",
            pool=4 if focus == "database" else 2,
            cache=256,
            nice=15,
            pace=35,
        )
    if mode in GZIP_LOADS and focus != "balanced":
        cfg["compression"] = 1
    return cfg
