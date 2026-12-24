"""Live-only domain. Never accept process IDs, file paths, SQL or raw commands."""

from benchmarks.mixed.spec import SPACE as MIXED

SPACE = {**MIXED, "pace": [20, 35, 55, 85, 120, 180], "compression": [1, 3, 6, 9]}
LOADS = ("normal", "traffic", "cpu", "combined", "compression", "pipeline")
GZIP_LOADS = ("compression", "pipeline")
BASE = {
    "threads": 2,
    "preset": "fast",
    "pool": 2,
    "cache": 0,
    "nice": 5,
    "pace": 55,
    "compression": 6,
}


def legal(config):
    return (
        isinstance(config, dict)
        and config.keys() == SPACE.keys()
        and all(
            type(config[k]) is type(v[0]) and config[k] in v for k, v in SPACE.items()
        )
    )
