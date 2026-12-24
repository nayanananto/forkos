"""After the live sessions, rescore identical inputs in opposite orders without actuating."""

import asyncio
import hashlib
import json
from pathlib import Path

from forkos.director.forecast import evaluate
from forkos.director.pointwise import inputs


def live_pairs(logs):
    """Recover only the single-candidate contexts for completed pairs."""
    pairs = []
    for rows in logs:
        current = []
        for row in rows:
            if row["kind"] == "review":
                current = []
            if row["kind"] == "model_input" and "experiment" in row["context"]:
                current.append(row["context"])
                if len(current) == 2:
                    pairs.append(current)
                    current = []
    return pairs


async def probe(model, groups, stream):
    for source, pairs in groups.items():
        for i, pair in enumerate(pairs, 1):
            for reverse in (False, True) if i % 2 else (True, False):
                requests = pair[::-1] if reverse else pair
                raw = json.dumps(
                    requests, separators=(",", ":"), ensure_ascii=False
                ).encode()
                metadata = {
                    "source": source,
                    "case": i,
                    "reverse": reverse,
                    "actions": [q["experiment"]["action"] for q in requests],
                    "input_sha256": hashlib.sha256(raw).hexdigest(),
                }
                answer = await evaluate(model, requests)
                print(json.dumps({**metadata, **answer}), file=stream, flush=True)
                print("PAIR", source, i, reverse, answer["action"], flush=True)


if __name__ == "__main__":
    from forkos.director.model import LocalModel

    results = Path("results")
    logs = []
    for number in (1, 2, 3):
        folder = Path(f"../run-{number}/results/hypothesis")
        (log,) = folder.glob("*.jsonl")
        logs.append(
            [json.loads(row) for row in log.read_text(encoding="utf8").splitlines()]
        )
    groups = {"live": live_pairs(logs)}
    if Path("prior.json").is_file():
        frozen = json.loads(Path("prior.json").read_text(encoding="utf8"))
        groups["prior"] = [inputs(review) for review in frozen]
    with (results / "pointwise.jsonl").open("x", encoding="utf8") as stream:
        asyncio.run(probe(LocalModel("qwen3:14b"), groups, stream))
