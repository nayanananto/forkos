"""Isolated live Linux testbed. Only the evaluator knows the workload recipe."""
import asyncio
from collections import OrderedDict
from contextlib import AsyncExitStack
import json
import math
import os
from pathlib import Path
import random
import sys
import time

from aiohttp import web, ClientSession, ClientTimeout
import asyncpg
import psutil

from .spec import SPACE, BASE

CLOCK = time.monotonic

# Deployment inputs are private to the evaluator, never included in observations.
CASES = [
    dict(rps=35, width=12000, keys=512, cpu=2, mem=0, writes=0),
    dict(rps=120, width=100000, keys=32, cpu=0, mem=0, writes=0),
    dict(rps=65, width=30000, keys=128, cpu=1, mem=280, writes=1),
    dict(rps=95, width=78000, keys=84, cpu=1, mem=225, writes=1),
    dict(rps=30, width=6000, keys=512, cpu=0, mem=0, writes=0),
]
SQL = "SELECT sum(value) FROM sales WHERE id >= $1 AND id < $2"


async def prepare():
    conn = await asyncpg.connect()
    try:
        await conn.execute("""CREATE TABLE sales(id integer PRIMARY KEY, value integer NOT NULL);
            INSERT INTO sales SELECT i, i FROM generate_series(1, 800000) i;
            ANALYZE sales;""")
        assert await conn.fetchval("SELECT count(*) FROM sales") == 800000
    finally:
        await conn.close()


def p95(series):
    return round(sorted(series)[math.ceil(.95 * len(series)) - 1] * 1000, 2) if series else 0


def snapshot(groups):
    cpu = {}
    mem = 0
    for label, processes in groups.items():
        ticks = 0.
        for proc in processes:
            u = proc.cpu_times()
            ticks += u.user + u.system
            mem += proc.memory_full_info().pss
        cpu[label] = ticks
    return cpu, mem / (1024*1024)


async def stop(proc):
    if proc.returncode is None:
        # Synthetic stream has no persistent output. Stop immediately after sampling.
        proc.kill()
    try:
        await asyncio.wait_for(proc.wait(), 4)
    except TimeoutError:
        proc.kill()
        await proc.wait()


async def run(cfg, case, seed, seconds=4):
    assert set(cfg) == set(SPACE) and all(v in SPACE[k] for k, v in cfg.items())
    r = random.Random(seed)
    width = case["width"]
    cache = OrderedDict()
    backend_ids = []
    async def remember_backend(conn):
        backend_ids.append(conn.get_server_pid())
    pool = await asyncpg.create_pool(min_size=cfg['pool'], max_size=cfg['pool'], init=remember_backend)
    async with AsyncExitStack() as stack:
        stack.push_async_callback(pool.close)

        async def sales(request):
            key = int(request.match_info["key"])
            low = 1 + key * 1153
            if key in cache:
                cache.move_to_end(key)
                return web.json_response([cache[key], 0, 0, 1])
            start = CLOCK()
            async with pool.acquire() as conn:
                begin = CLOCK()
                val = await conn.fetchval(SQL, low, low + width)
                end = CLOCK()
            if cfg["cache"]:
                cache[key] = val
                if len(cache) > cfg["cache"]:
                    cache.popitem(last=False)
            return web.json_response([val, begin-start, end-begin, 0])

        app = web.Application()
        app.router.add_get("/sales/{key}", sales)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        stack.push_async_callback(runner.cleanup)
        await web.TCPSite(runner, "127.0.0.1", 18762).start()
        client = await stack.enter_async_context(ClientSession(timeout=ClientTimeout(total=4)))
        groups = {"api": [psutil.Process()], "db": [], "background": [], "video": []}

        async def start(group, *args, **extra):
            proc = await asyncio.create_subprocess_exec(*args, **extra)
            stack.push_async_callback(stop, proc)
            groups[group].append(psutil.Process(proc.pid))
            return proc

        bg = []
        for _ in range(case["cpu"]):
            bg.append(await start("background", "sha256sum", "/dev/zero",
                                  stdout=asyncio.subprocess.DEVNULL))
        if case["mem"]:
            bg.append(await start("background", sys.executable, "-c",
                "import time; data=bytearray(%d*1024**2); time.sleep(90)" % case["mem"]))
        if case["writes"]:
            bg.append(await start("background", sys.executable, "-c", """
import time, tempfile, os
with tempfile.TemporaryFile() as f:
    buf = bytes(1024**2)
    while True:
        f.seek(0)
        for i in range(16):
            f.write(buf)
            f.flush()
            os.fsync(f.fileno())
            time.sleep(.016)
"""))
        ff = await start("video", "nice", "-n", str(cfg["nice"]), "ffmpeg", "-nostdin",
            "-loglevel", "error", "-stats_period", "0.12", "-progress", "pipe:1",
            "-nostats", "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30",
            "-filter_threads", "1", "-c:v", "libx264", "-threads", str(cfg["threads"]),
            "-preset", cfg["preset"], "-crf", "23", "-g", "60", "-f", "h264",
            "-y", "/dev/null", stdout=asyncio.subprocess.PIPE)
        frames = []

        async def progress():
            async for raw in ff.stdout:
                k, _, v = raw.decode().strip().partition("=")
                if k == "frame":
                    n = int(v)
                if k == "total_size" and v.isdigit():
                    frames.append((CLOCK(), n, int(v)))

        reader = asyncio.create_task(progress())
        stack.callback(reader.cancel)
        groups["db"] = [psutil.Process(pid) for pid in backend_ids]

        async def request(key, due):
            try:
                async with client.get(f"http://127.0.0.1:18762/sales/{key}") as response:
                    response.raise_for_status()
                    val, wait, query, hit = await response.json()
                    assert val == width * (2*(1 + key*1153) + width-1)//2
                    return CLOCK()-due, wait, query, hit
            except asyncio.TimeoutError:
                return (4., 0, 0, -1)

        async def send(duration):
            begin = CLOCK()
            pending = []
            for i in range(case["rps"] * duration):
                due = begin + i / case["rps"]
                await asyncio.sleep(max(0, due-CLOCK()))
                # Force some fresh keys even on high-locality streams.
                key = (530 + i // 25) if duration > 1 and i % 25 == 0 else r.randrange(case["keys"])
                pending.append(asyncio.create_task(request(key, due)))
            return await asyncio.gather(*pending)

        await send(1)
        assert ff.returncode is None and frames, "FFmpeg failed to start"
        before, peak = snapshot(groups)
        t = CLOCK()
        work = asyncio.create_task(send(seconds))
        while not work.done():
            await asyncio.sleep(.2)
            _, size = snapshot(groups)
            peak = max(peak, size)
        rows = await work
        assert any(hit == 0 for _,_,_,hit in rows) or any(hit < 0 for _,_,_,hit in rows)
        after, size = snapshot(groups)
        elapsed = CLOCK() - t
        assert all(p.returncode is None for p in [ff, *bg]) and not reader.done()
        samples = [f for f in frames if t <= f[0] <= t+seconds]
        assert len(samples) >= 3
        a, b = samples[0], samples[-1]
        speed = (b[1]-a[1])/(b[0]-a[0])
        assert b[2] > a[2] and speed > 0
        cpu = {k: round((after[k]-v)*100/os.cpu_count()/elapsed, 2) for k,v in before.items()}
        return dict(fps=round(speed,2), kib_frame=round((b[2]-a[2])/1024/(b[1]-a[1]),2),
                    p95_ms=p95([x[0] for x in rows]), pool_wait_ms=p95([x[1] for x in rows]),
                    sql_ms=p95([x[2] for x in rows if not x[3]]),
                    requests=len(rows), errors=sum(x[3]<0 for x in rows),
                    hits=sum(x[3]>0 for x in rows), frames=b[1]-a[1],
                    video_s=round(b[0]-a[0],4), cpu_pct=round(sum(cpu.values()),2),
                    by_cpu=cpu, pss_mib=round(max(peak,size),1), elapsed_s=round(elapsed,3))


async def pilot():
    await prepare()
    for i, case in enumerate(CASES):
        for cfg in [BASE, dict(BASE, threads=2,preset="veryfast",pool=4,cache=64),
                    dict(BASE, threads=1,preset="superfast",pool=2,cache=256,nice=5),
                    dict(BASE, threads=3,preset="ultrafast",pool=4,cache=16)]:
            row = await run(cfg,case,0)
            print(i, cfg, row, flush=True)
            with Path("results/pilot.jsonl").open("a") as out:
                print(json.dumps([i,cfg,row]),file=out)


if __name__ == "__main__":
    if len(sys.argv) == 1:
        asyncio.run(pilot())
    else:
        cfg, index, seed = json.loads(sys.argv[1])
        print(json.dumps(asyncio.run(run(cfg, CASES[index], seed))))
