"""Matched decision-only replays. No worker, service config files or action tools."""

import asyncio
import copy
import hashlib
import json
from pathlib import Path


def originals(source):
    from .blind_report import analyze

    summary, conversations, _ = analyze(source)
    if summary["manifest"]["strategy"] != "independent_selection":
        raise ValueError("Expected a verified selection trial")
    return [
        {k: msg[k] for k in ("system", "input", "schema")}
        for messages in conversations.values()
        for msg in messages
        if msg["phase"] == "ranking"
    ]


def variants(requests):
    """Rotate presentation order independently from the output grammar order."""
    orders = [(False, False), (True, True), (False, True), (True, False)]
    for i, source in enumerate(requests):
        offset = i % len(orders)
        for swap_text, swap_enum in orders[offset:] + orders[:offset]:
            request = copy.deepcopy(source)
            slots = request["input"]["candidates"]
            menu = request["schema"]["properties"]["action"]["enum"]
            if len(slots) != 2 or menu != [
                slots[0]["action"],
                slots[1]["action"],
                "hold",
            ]:
                raise ValueError("Unexpected original selection")
            if swap_text:
                slots.reverse()
            if swap_enum:
                menu[0], menu[1] = menu[1], menu[0]
            encoded = json.dumps(
                request, ensure_ascii=False, separators=(",", ":")
            ).encode()
            yield (
                {
                    "decision": i + 1,
                    "swap_text": swap_text,
                    "swap_enum": swap_enum,
                    "request_sha256": hashlib.sha256(encoded).hexdigest(),
                    "text_first": slots[0]["action"],
                    "enum_first": menu[0],
                },
                request,
            )


async def run(requests, out):
    from forkos.director.model import LocalModel

    from .gpu_trial import MODEL

    model = LocalModel(MODEL)
    for metadata, request in variants(requests):
        answer = await model.complete(
            request["system"], request["input"], request["schema"]
        )
        print(json.dumps({**metadata, "answer": answer}), file=out, flush=True)
        print(
            "REVIEW",
            metadata["decision"],
            metadata["swap_text"],
            metadata["swap_enum"],
            answer["action"],
            flush=True,
        )


if __name__ == "__main__":
    inputs = json.loads(Path("reviews.json").read_text(encoding="utf8"))
    with Path("results/replay.jsonl").open("x", encoding="utf8") as stream:
        asyncio.run(run(inputs, stream))
