"""Paired, blinded multi-service controller comparison on one disposable Linux host."""
import asyncio
import json
import os
from pathlib import Path
import random
import sys
import time
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from .control import misses, route, score, traditional
from .measure import prepare
from .planner import decide
from .explore import experience
from .search import bayes
from .spec import BASE, SPACE

OUT = Path("results")
ARMS = ["default", "traditional", "bayes", "agent", "hybrid"]
PAIR = [*ARMS, "explorer"]
BUDGET = 3
GOALS = [dict(min_fps=f, max_p95_ms=t, max_cpu_pct=c, max_pss_mib=m, max_kib_frame=k, max_errors=0)
         for f,t,c,m,k in [(95,20,86,420,23), (160,12,82,415,16), (115,17,78,505,23),
                            (110,15,82,475,23), (75,20,94,420,24)]]


def design(rep):
    order = list(range(4))
    random.Random(887+rep).shuffle(order)
    order.append(4)
    config = []
    for i,index in enumerate(order):
        start = (i+rep)%len(ARMS)
        arms = ARMS[start:]+ARMS[:start]
        # Counterbalance adjacent old/new planners, preserving the original five-policy order.
        arms.insert(arms.index("agent") + (i+rep)%2, "explorer")
        config.append(dict(index=index, limits=GOALS[index], arms=arms,
                           seed=50000+100*rep+10*i))
    return config


async def tool(session, name, **kw):
    result = await session.call_tool(name,kw)
    if result.isError:
        raise RuntimeError(str(result.content)[:500])
    return json.loads(result.content[0].text)


async def evaluate(session, arm, initial, phase, docs, memory):
    start = time.monotonic()
    limits, seed = phase["limits"], phase["seed"]
    rng = random.Random(seed)
    async def measure(cfg, stream):
        m = await tool(session, "probe_services",config=cfg,input_index=phase["index"],stream=stream)
        return dict(config=cfg,metrics=m,failed=misses(m,limits),loss=score(m,limits),stream=stream)

    rows = [await measure(initial,seed)]
    decisions = []
    calls = 0
    for i in range(BUDGET):
        if arm == "default" or any(not r["failed"] for r in rows):
            break
        source = route("agent" if arm=="explorer" else arm,rows,calls)
        action = dict(source=source)
        if source == "traditional":
            cfg = traditional(rows,limits)
        elif source == "bayes":
            cfg = bayes(rows,SPACE,rng)
        else:
            cfg, record = await decide(rows,limits,docs,BUDGET-i,seed+i,memory)
            action["model"] = record
            calls += 1
        action.update(config=cfg,accepted=bool(cfg and all(cfg != r["config"] for r in rows)))
        decisions.append(action)
        if action["accepted"]:
            rows.append(await measure(cfg,seed))
    # Same selection and two unseen, independently replayed request streams for every policy.
    candidate = min(rows,key=lambda r:r["loss"])["config"]
    checks = [await measure(candidate,seed+offset) for offset in (1,2)]
    success = all(not x["failed"] for x in checks)
    return dict(arm=arm,phase=phase["index"],seed=seed,limits=limits,entry=initial,
                trials=rows,actions=decisions,checks=checks,passed=success,
                next_config=candidate if success else initial,seconds=round(time.monotonic()-start,3))


async def main(rep, first, end):
    if first == 0:
        await prepare()
    server = StdioServerParameters(command=sys.executable,args=["-m","benchmarks.mixed.server"],
        env={k:os.environ[k] for k in ["PATH","PGHOST","PGPORT","PGDATABASE","PGUSER"]})
    async with stdio_client(server) as (read,write), ClientSession(read,write) as session:
        await session.initialize()
        current = {arm:BASE for arm in PAIR}
        banks = {"explorer": [], "hybrid": []}

        def commit(row):
            owner = row["arm"]
            current[owner] = row["next_config"]
            if owner in banks:
                record = experience(row)
                if record is not None:
                    banks[owner].append(record)
        schedule = design(rep)
        # Retrieve only field definitions based on the exposed observation/control schema.
        docs = await tool(session, "lookup_fields",names=[*SPACE,"cpu_pct","pss_mib","p95_ms",
                              "sql_ms","pool_wait_ms","hits","kib_frame","fps"])
        (OUT/"plan.json").write_text(json.dumps(dict(rep=rep,schedule=schedule,docs=docs,protocol="explore-v2"),indent=2))
        trace = OUT/"trace.jsonl"
        if first:
            earlier = [json.loads(line) for line in trace.read_text().splitlines()]
            assert len(earlier) == len(PAIR)*first
            for row in earlier:
                commit(row)
        with trace.open("a" if first else "x") as out:
            for phase in schedule[first:end]:
                for arm in phase["arms"]:
                    row = await evaluate(session,arm,current[arm],phase,docs,banks.get(arm))
                    commit(row)
                    print(json.dumps(row),file=out,flush=True)
                    print(phase["index"],arm,row["passed"],[x["failed"] for x in row["checks"]],
                          len(row["actions"]),row["seconds"],flush=True)


if __name__ == "__main__":
    asyncio.run(main(*map(int,sys.argv[1:])))
