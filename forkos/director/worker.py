"""Linux-only private PostgreSQL cluster, HTTP service and supervised live workloads."""

import asyncio
import contextlib
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
from collections import OrderedDict, deque
from pathlib import Path

import asyncpg
import imageio_ffmpeg
import psutil
from aiohttp import ClientError, ClientSession, ClientTimeout, web
from mcp.server.fastmcp import FastMCP

from benchmarks.mixed.measure import SQL, p95, snapshot

from . import exports
from .controls import BASE, GZIP_LOADS, LOADS, legal

now = time.monotonic
HOME = Path.home() / ".local/share/forkos-live"
FF = imageio_ffmpeg.get_ffmpeg_exe()
GZIP = shutil.which("gzip")


@contextlib.contextmanager
def database():
    """Only a fresh database, on a private Unix socket. Ignore ambient database targets."""
    roots = [HOME / "pg/usr/lib/postgresql", Path("/usr/lib/postgresql")]
    bins = [
        f.parent for d in roots for f in sorted(d.glob("*/bin/initdb"), reverse=True)
    ]
    if not bins or os.getuid() == 0:
        raise RuntimeError("Install PostgreSQL and run as a normal Linux user.")
    env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}
    if HOME in bins[0].parents:
        env["LD_LIBRARY_PATH"] = str(HOME / "pg/usr/lib/x86_64-linux-gnu")
    with tempfile.TemporaryDirectory(prefix="forkos-", dir="/tmp") as d:

        def pg(tool, *args):
            subprocess.run(
                [str(bins[0] / tool), "-D", d + "/db", *args],
                env=env,
                stdout=subprocess.DEVNULL,
                check=True,
                timeout=35,
            )

        pg(
            "initdb",
            "-A",
            "trust",
            "--locale=C",
            "-E",
            "UTF8",
            "--no-sync",
            "-U",
            "forkos",
        )
        try:
            pg(
                "pg_ctl",
                "-l",
                d + "/postgres.log",
                "-w",
                "-o",
                f"-h '' -k {d} -p 55437 -c shared_buffers=32MB -c jit=off -c max_parallel_workers_per_gather=0",
                "start",
            )
            yield {"host": d, "port": 55437, "user": "forkos", "database": "postgres"}
        finally:
            if Path(d, "db", "postmaster.pid").exists():
                pg("pg_ctl", "-m", "fast", "-w", "stop")


def inspect_binary(path, flag):
    if not path:
        return ""
    return subprocess.run(
        [path, flag], check=True, capture_output=True, text=True, timeout=5
    ).stdout[:4000]


def discover():
    help_text = inspect_binary(GZIP, "--help")
    return {
        "ffmpeg": inspect_binary(FF, "-version").splitlines()[0][:70],
        "gzip": bool(GZIP and "--fast" in help_text and "--best" in help_text),
        "gzip_help": [
            s.strip() for s in help_text.splitlines() if "--fast" in s or "--best" in s
        ],
        "cores": os.cpu_count(),
    }


async def terminate(proc):
    if proc and proc.returncode is None:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        await proc.wait()


class Services:
    def __init__(self):
        self.cfg = BASE.copy()
        self.mode = "normal"
        self.generation = 0
        self.cache = OrderedDict()
        self.frames = deque(maxlen=100)
        self.results = deque(maxlen=1500)
        self.export_trace = (
            int(sys.argv[sys.argv.index("--export-trace") + 1])
            if "--export-trace" in sys.argv
            else None
        )
        self.rng = random.Random(32 if self.export_trace is None else self.export_trace)
        self.delivered = 0
        self.inflight = set()
        self.bg = []
        self.seq = 0
        self.encoder = self.reader = self.driver = self.server = self.client = (
            self.pool
        ) = None
        self.inventory = discover()
        self.light = "--light" in sys.argv
        self.scale = 100 if self.light else 1000
        self.resolution = "480x270" if self.light else "960x540"
        self.inventory.update(
            light=self.light, resolution=self.resolution, rows=self.scale * 800
        )
        self.sent = self.trace_index = 0
        self.queries = 0
        self.request_errors = 0

    async def start(self, db):
        self.backends = []
        self.postmaster = int(
            (Path(db["host"]) / "db" / "postmaster.pid").read_text().splitlines()[0]
        )

        async def connected(link):
            # asyncpg can retire backends after a timeout. Track the replacements.
            self.backends[:] = [p for p in self.backends if p.is_running()]
            self.backends.append(psutil.Process(link.get_server_pid()))

        self.pool = await asyncpg.create_pool(
            **db, min_size=8, max_size=8, command_timeout=15, init=connected
        )
        async with contextlib.AsyncExitStack() as opened:
            for _ in range(8):
                link = await opened.enter_async_context(self.pool.acquire())
            await link.execute(
                f"""CREATE TABLE sales(id integer PRIMARY KEY,value integer NOT NULL);
                INSERT INTO sales SELECT i,i FROM generate_series(1,{self.scale * 800}) i; ANALYZE sales""",
                timeout=60,
            )
            self.inventory["postgres"] = str(link.get_server_version().major)
        self.slots = asyncio.Semaphore(self.cfg["pool"])
        app = web.Application()
        app.router.add_get("/sales/{key}", self.sales)
        self.server = web.AppRunner(app, access_log=None)
        await self.server.setup()
        site = web.TCPSite(self.server, "127.0.0.1", 0)
        await site.start()
        self.url = f"http://127.0.0.1:{self.server.addresses[0][1]}/sales/"
        self.client = ClientSession(timeout=ClientTimeout(total=4))
        await self.video(self.cfg)
        self.driver = asyncio.create_task(self.traffic())

    async def sales(self, request):
        key = int(request.match_info["key"])
        if not 0 <= key < 700:
            raise web.HTTPBadRequest()
        if self.export_trace is not None:
            return await self.report(key)
        if key in self.cache:
            self.cache.move_to_end(key)
            return web.json_response([self.cache[key], True, 0])
        start = now()
        epoch = self.generation
        async with self.slots:
            lo = 1 + key * self.scale
            val = await self.pool.fetchval(SQL, lo, lo + 40 * self.scale)
            self.queries += 1
        if self.cfg["cache"] and epoch == self.generation:
            self.cache[key] = val
            while len(self.cache) > self.cfg["cache"]:
                self.cache.popitem(last=False)
        return web.json_response([val, False, now() - start])

    async def report(self, key):
        hit = key in self.cache
        if hit:
            self.cache.move_to_end(key)
            body = self.cache[key][:]
            sql = 0
        else:
            epoch = self.generation
            began = now()
            async with self.slots:
                body = await exports.query(
                    self.pool, 1 + key * self.scale, 40 * self.scale
                )
                self.queries += 1
            sql = now() - began
            if self.cfg["cache"] and epoch == self.generation:
                if key in self.cache:
                    self.cache.pop(key).close()
                self.cache[key] = exports.resident(body)
                while len(self.cache) > self.cfg["cache"]:
                    self.cache.popitem(last=False)[1].close()
        return web.Response(
            body=body,
            content_type="application/octet-stream",
            headers={"X-Hit": str(int(hit)), "X-SQL": str(sql)},
        )

    async def fetch(self, key, due, epoch):
        try:
            async with self.client.get(self.url + str(key)) as reply:
                reply.raise_for_status()
                n = 40 * self.scale
                if self.export_trace is not None:
                    body = await reply.read()
                    exports.validate(body, 1 + key * self.scale, n)
                    hit = reply.headers["X-Hit"] == "1"
                    sql = float(reply.headers["X-SQL"])
                    self.delivered += len(body)
                else:
                    val, hit, sql = await reply.json()
                    if val != n * (2 * (1 + key * self.scale) + n - 1) // 2:
                        raise ValueError("incorrect range total")
                row = (now() - due, hit, sql, 0)
        except (TimeoutError, ClientError, ValueError, OSError):
            row = (max(4.0, now() - due), False, 0, 1)
        self.request_errors += row[3]
        if epoch == self.generation:
            self.results.append(row)

    async def traffic(self):
        deadline = now()
        while True:
            burst = self.mode in ("combined", "traffic", "pipeline")
            keys = 128 if self.mode == "pipeline" else 36 if burst else 192
            self.sent += 1
            self.trace_index += 1
            key = (
                self.rng.randrange(keys)
                if self.trace_index % 9
                else 450 + self.trace_index % 230
            )
            if self.export_trace == 0:
                key = self.trace_index % 8
            if len(self.inflight) < 48:
                task = asyncio.create_task(self.fetch(key, deadline, self.generation))
                self.inflight.add(task)
                task.add_done_callback(self.inflight.discard)
            else:
                self.request_errors += 1
                self.results.append((4.0, False, 0, 1))
            rate = (42 if burst else 10) if self.light else (110 if burst else 18)
            deadline = max(deadline + 1 / rate, now() - 0.04)
            await asyncio.sleep(max(0, deadline - now()))

    async def video(self, cfg):
        candidate = await asyncio.create_subprocess_exec(
            "nice",
            "-n",
            str(cfg["nice"]),
            FF,
            "-nostdin",
            "-loglevel",
            "error",
            "-stats_period",
            "0.15",
            "-progress",
            "pipe:1",
            "-nostats",
            "-readrate",
            str(cfg["pace"] / 30),
            "-f",
            "lavfi",
            "-i",
            f"testsrc2=size={self.resolution}:rate=30",
            "-filter_threads",
            "1",
            "-c:v",
            "libx264",
            "-threads",
            str(cfg["threads"]),
            "-preset",
            cfg["preset"],
            "-crf",
            "23",
            "-g",
            "60",
            "-f",
            "h264",
            "-y",
            "/dev/null",
            stdout=asyncio.subprocess.PIPE,
        )
        buf = deque(maxlen=100)
        ready = asyncio.Event()

        async def read():
            async for raw in candidate.stdout:
                k, _, v = raw.decode().strip().partition("=")
                if k == "frame":
                    buf.append((now(), int(v)))
                    ready.set()

        task = asyncio.create_task(read())
        try:
            await asyncio.wait_for(ready.wait(), 20)
            if candidate.returncode is not None:
                raise RuntimeError("encoder did not start")
        except BaseException:
            await terminate(candidate)
            task.cancel()
            raise
        await terminate(self.encoder)
        if self.reader:
            await self.reader
        self.encoder, self.reader, self.frames = candidate, task, buf

    async def pressure(self, mode, cfg):
        if mode in GZIP_LOADS and not self.inventory["gzip"]:
            raise ValueError("gzip not available")
        replacement = []
        try:
            if mode in ("cpu", "combined", *GZIP_LOADS):
                count = 2 if mode in ("cpu", "pipeline") else 1
                for index in range(count):
                    cmd = (
                        [GZIP, "-" + str(cfg["compression"]), "-c"]
                        if mode in GZIP_LOADS and index == 0
                        else ["sha256sum", "/dev/zero"]
                    )
                    with open("/dev/zero", "rb") as zero:  # noqa: ASYNC230 - local character device
                        replacement.append(
                            await asyncio.create_subprocess_exec(
                                *cmd, stdin=zero, stdout=asyncio.subprocess.DEVNULL
                            )
                        )
                await asyncio.sleep(0.08)
                if any(p.returncode is not None for p in replacement):
                    raise RuntimeError("pressure task exited")
        except BaseException:
            for p in replacement:
                await terminate(p)
            raise
        for p in self.bg:
            await terminate(p)
        self.bg = replacement

    async def apply(self, cfg, mode, reset_trace=False):
        if not legal(cfg) or mode not in LOADS:
            raise ValueError("invalid control")
        video = any(
            cfg[k] != self.cfg[k] for k in ("threads", "preset", "nice", "pace")
        )
        if video:
            await self.video(cfg)
        try:
            if (
                mode != self.mode
                or (
                    mode in GZIP_LOADS and cfg["compression"] != self.cfg["compression"]
                )
                or any(p.returncode is not None for p in self.bg)
            ):
                await self.pressure(mode, cfg)
        except Exception:
            if video:
                await self.video(self.cfg)
            raise
        if cfg["pool"] != self.cfg["pool"]:
            self.slots = asyncio.Semaphore(cfg["pool"])
        if reset_trace:
            self.cache.clear()
            self.rng.seed(32 if self.export_trace is None else self.export_trace)
            self.trace_index = 0
        self.cfg, self.mode = cfg.copy(), mode
        while len(self.cache) > cfg["cache"]:
            _, item = self.cache.popitem(last=False)
            if self.export_trace is not None:
                item.close()
        self.generation += 1
        self.results.clear()
        priority = os.getpriority(os.PRIO_PROCESS, self.encoder.pid)
        if priority != min(19, os.getpriority(os.PRIO_PROCESS, 0) + cfg["nice"]):
            raise RuntimeError("Linux did not apply the requested relative nice value")
        return {
            "config": self.cfg,
            "load": self.mode,
            "encoder": self.encoder.pid,
            "epoch": self.generation,
            "actual_nice": priority,
            "trace_reset": reset_trace,
            "pressure_workers": len(self.bg),
        }

    async def measure(self):
        for attempt in range(3):
            try:
                return await self.window()
            except psutil.NoSuchProcess as exc:
                if attempt == 2 or not any(
                    p.pid == exc.pid for p in self.current_backends
                ):
                    raise
                # Discard the incomplete interval. Don't mix CPU counters across PIDs.
                await asyncio.sleep(0.1)
        raise RuntimeError("No complete measurement window")

    async def window(self):
        self.current_backends = [p for p in self.backends if p.is_running()]
        if (
            self.driver.done()
            or self.reader.done()
            or any(p.returncode is not None for p in self.bg)
        ):
            raise RuntimeError("workload stopped")
        groups = {
            "api": [psutil.Process()],
            "postgres": self.current_backends,
            "video": [psutil.Process(self.encoder.pid)],
            "extra": [psutil.Process(p.pid) for p in self.bg],
        }
        start = now()
        before, mem = snapshot(groups)
        self.results.clear()
        sent, queries = self.sent, self.queries
        delivered = self.delivered
        for _ in range(4):
            await asyncio.sleep(0.5)
            _, size = snapshot(groups)
            mem = max(mem, size)
        after, _ = snapshot(groups)
        duration = now() - start
        cpu = {
            k: round((v - before[k]) * 100 / os.cpu_count() / duration, 2)
            for k, v in after.items()
        }
        rows = list(self.results)
        frames = [s for s in self.frames if s[0] >= start]
        fps = 0
        if len(frames) > 1:
            fps = (frames[-1][1] - frames[0][1]) / (frames[-1][0] - frames[0][0])
        self.seq += 1
        counters = {}
        if self.export_trace is not None:
            counters = {
                "response_bytes": self.delivered - delivered,
                "entries": len(self.cache),
                "service_pss_mib": {
                    k: round(sum(p.memory_full_info().pss for p in group) / 1048576, 2)
                    for k, group in groups.items()
                },
            }
        return {
            "seq": self.seq,
            "config": self.cfg,
            "load": self.mode,
            "epoch": self.generation,
            "metrics": {
                "fps": round(fps, 1),
                "p95_ms": p95([x[0] for x in rows]) if rows else 4000,
                "sql_ms": p95([x[2] for x in rows if not x[1]]),
                "cpu_pct": round(sum(cpu.values()), 1),
                "pss_mib": round(mem),
                "by_cpu": cpu,
                "errors": sum(x[3] for x in rows) if rows else 1,
                "requests": len(rows),
                "rps": round(len(rows) / duration, 1),
                **counters,
                "hits": sum(x[1] for x in rows),
                "sent": self.sent - sent,
                "queries": self.queries - queries,
            },
            "pids": {
                "video": self.encoder.pid,
                "api": os.getpid(),
                "postgres": self.postmaster,
            },
            "totals": {
                "requests": self.sent,
                "queries": self.queries,
                "errors": self.request_errors,
            },
            "duration": round(duration, 3),
        }

    async def close(self):
        if getattr(self, "closed", False):
            return
        self.closed = True
        if self.driver:
            self.driver.cancel()
            await asyncio.gather(self.driver, return_exceptions=True)
        await terminate(self.encoder)
        for p in self.bg:
            await terminate(p)
        for t in list(self.inflight):
            t.cancel()
        await asyncio.gather(*list(self.inflight), return_exceptions=True)
        if self.client:
            await self.client.close()
        if self.server:
            await self.server.cleanup()
        if self.pool:
            await self.pool.close()


lab = None


@contextlib.asynccontextmanager
async def lifespan(server):
    global lab
    with contextlib.ExitStack() as stack:
        db = stack.enter_context(database())
        lab = Services()
        lab.cluster = stack
        try:
            await lab.start(db)
            yield {}
        finally:
            await lab.close()


mcp = FastMCP("ForkOS Live", lifespan=lifespan, log_level="WARNING")


@mcp.tool()
def inventory() -> dict:
    return lab.inventory


@mcp.tool()
async def apply_limits(config: dict, load: str, reset_trace: bool = False) -> dict:
    return await lab.apply(config, load, reset_trace)


@mcp.tool()
async def sample_services() -> dict:
    return await lab.measure()


@mcp.tool()
def control_reference() -> dict:
    from benchmarks.mixed.server import lookup_fields

    docs = lookup_fields(
        [
            "threads",
            "nice",
            "cache",
            "pool",
            "p95_ms",
            "cpu_pct",
            "pss_mib",
            "fps",
            "sql_ms",
        ]
    )
    ffhelp = subprocess.run(
        [FF, "-hide_banner", "-h", "full"],
        capture_output=True,
        check=True,
        timeout=10,
        text=True,
        errors="replace",
    ).stdout
    docs.update(
        readrate_help=[
            line.strip()[:180]
            for line in ffhelp.splitlines()
            if line.strip().startswith("-readrate ")
        ][:1],
        pace="FFmpeg -readrate sets the input supply. Sustained fps <= input_ceiling_fps regardless of x264 speed.",
        resolution=lab.resolution,
        preset="FFmpeg x264 preset",
        cpu_pct="Total workload CPU time as a percent of all online logical processors.",
        sql_ms="95th percentile time from a cache miss to the SQL result, including queue time.",
        compression="gzip compression level for attached worker only",
        load_help=lab.inventory["gzip_help"],
        cores=lab.inventory["cores"],
    )
    return docs


@mcp.tool()
async def close_lab() -> dict:
    await lab.close()
    lab.cluster.close()
    return {"closed": True}


if __name__ == "__main__":
    mcp.run()
