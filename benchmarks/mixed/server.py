"""Typed ForkOS actuators, run as a separate local stdio MCP server."""
import asyncio
import subprocess
import sys
import json

from mcp.server.fastmcp import FastMCP
from .measure import CASES, SPACE

server = FastMCP("ForkOS concurrent service lab")


@server.tool()
async def probe_services(config: dict, input_index: int, stream: int) -> dict:
    """Replay one bounded concurrent deployment, returning observed metrics."""
    if not (0 <= input_index < len(CASES) and 0 <= stream < 2**31):
        raise ValueError("invalid workload")
    if set(config) != set(SPACE) or any(type(config[k]) is not type(v[0])
                                        or config[k] not in v for k, v in SPACE.items()):
        raise ValueError("control outside the actuator domain")
    # Keep MCP framework memory outside the client/API PSS accounting.
    proc = await asyncio.create_subprocess_exec(sys.executable, "-m", "benchmarks.mixed.measure",
        json.dumps([config,input_index,stream]),stdout=asyncio.subprocess.PIPE)
    data, _ = await asyncio.wait_for(proc.communicate(), 70)
    if proc.returncode:
        raise RuntimeError("invalid measurement")
    return json.loads(data)


@server.tool()
def lookup_fields(names: list[str]) -> dict:
    """Local schema reference. No profiles, tuning rules or scenarios."""
    info = {
        "pool": "Maximum number of concurrent asyncpg connections. One SQL query per uncached request.",
        "cache": "LRU capacity in distinct report keys. Entries are immutable for this trial. Zero disables caching.",
        "nice": "Linux nice value of the video encoder process. Higher numbers have lower scheduler priority.",
        "threads": "Number of libx264 encoder threads.",
        "preset": "Name passed to libx264, with a fixed CRF of 23.",
        "cpu_pct": "Mean CPU as a percent of all four logical processors. by_cpu gives group contributions.",
        "pss_mib": "Peak sampled sum of proportional resident memory of the measured processes in MiB.",
        "p95_ms": "95th percentile time from scheduled HTTP arrival to a checked JSON result, in milliseconds.",
        "sql_ms": "95th percentile SQL execution time on cache misses, measured in the API.",
        "pool_wait_ms": "95th percentile connection queue wait across all requests (zero for hits).",
        "hits": "Count of HTTP requests answered from the API cache.",
        "kib_frame": "Encoded stream KiB divided by frames during the measurement.",
        "fps": "Video encoding throughput in frames per second."
    }
    data = {k: info[k] for k in names if k in info}
    if "preset" in names:
        help_text = subprocess.check_output(["ffmpeg","-hide_banner","-h","encoder=libx264"],
                                            text=True, stderr=subprocess.STDOUT)
        data["encoder_help"] = [line.strip() for line in help_text.splitlines()
                                if line.strip().startswith(("-preset ", "-crf "))]
    return data


if __name__ == "__main__":
    server.run()
