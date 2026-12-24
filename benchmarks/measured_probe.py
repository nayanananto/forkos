"""Decision-only checks after all sessions, without any worker or action tools."""

import asyncio
import json
from pathlib import Path

from forkos.director.controlled import COMPARE, elected, vote
from forkos.director.model import LocalModel, object_schema


def direct_inputs(results):
    return {name: r["readings"] for name, r in zip(("X", "Y"), results, strict=True)}


async def check(model, results):
    ballots = {r["action"]: await vote(model, r["readings"]) for r in results}
    raw = await model.complete(
        COMPARE,
        direct_inputs(results),
        object_schema({"choice": {"type": "string", "enum": ["X", "Y", "hold"]}}),
    )
    name = raw["choice"]
    pick = {"X": results[0]["action"], "Y": results[1]["action"], "hold": "hold"}[name]
    return {
        "order": list(ballots),
        "ballots": ballots,
        "independent": elected(ballots),
        "paired_choice": name,
        "paired": pick,
    }


async def main(stream):
    model = LocalModel("qwen3:14b")
    for number in (1, 2, 3):
        folder = Path(f"../run-{number}/results/controlled")
        (log,) = folder.glob("*.jsonl")
        rows = map(json.loads, log.read_text(encoding="utf8").splitlines())
        results = []
        count = 0
        for row in rows:
            if row["kind"] == "review":
                results = []
            if row["kind"] != "probe":
                continue
            results.append(row["probe"])
            if len(results) != 2:
                continue
            count += 1
            for reverse in (False, True) if number % 2 else (True, False):
                record = await check(model, results[::-1] if reverse else results)
                print(
                    json.dumps(
                        {"session": number, "case": count, "reverse": reverse, **record}
                    ),
                    file=stream,
                    flush=True,
                )
                print(
                    "REPLAY",
                    number,
                    reverse,
                    record["independent"],
                    record["paired"],
                    flush=True,
                )
            results = []


if __name__ == "__main__":
    with Path("results/measured.jsonl").open("x", encoding="utf8") as out:
        asyncio.run(main(out))
