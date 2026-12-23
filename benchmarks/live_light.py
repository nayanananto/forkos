"""Smoke test for the lean WSL workload on a native Linux runner."""

import asyncio
import sys

from forkos.director.worker import Services, database


async def run():
    sys.argv.append("--light")
    with database() as db:
        lab = Services()
        try:
            await lab.start(db)
            first = await lab.measure()
            assert lab.inventory["light"] and lab.inventory["rows"] == 80000
            assert first["metrics"]["fps"] > 0 and first["metrics"]["errors"] == 0
            async with lab.pool.acquire() as link:
                old = link.get_server_pid()
                link.terminate()
            await lab.pool.fetchval("SELECT 1")
            second = await lab.measure()
            assert all(p.pid != old for p in lab.current_backends)
            assert first["pids"] == second["pids"]
            assert (
                second["metrics"]["requests"] > 0 and second["metrics"]["errors"] == 0
            )
            print("Verified pool replacement", second["metrics"])
        finally:
            await lab.close()


if __name__ == "__main__":
    asyncio.run(run())
