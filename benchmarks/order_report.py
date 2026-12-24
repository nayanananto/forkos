"""Validate decision-only probes against the exact live request for every review."""

from .gpu_trial import DIGEST, MODEL
from .live_report import require
from .model_comparison import load, ndjson, stats
from .selection_probe import variants


def summarize(probes, live):
    require(len(probes) == len(live) * 4 and live, "Incomplete set of probes")
    rows = []
    for i, trial in enumerate(live, 1):
        group = [p for p in probes if p["decision"] == i]
        actions = {
            (p["swap_text"], p["swap_enum"]): p["answer"]["action"] for p in group
        }
        require(len(actions) == 4, "Missing order variant")
        rows.append(
            {
                "decision": i,
                "session": trial["session"],
                "live": trial["action"],
                "unchanged": actions[False, False],
                "candidates_only": actions[True, False],
                "enum_only": actions[False, True],
                "both": actions[True, True],
            }
        )
    return {
        "live_matches": sum(row["live"] == row["unchanged"] for row in rows),
        "flips": {
            key: sum(row["unchanged"] != row[key] for row in rows)
            for key in ("candidates_only", "enum_only", "both")
        },
        "total": len(probes),
        "candidate_first": sum(
            p["answer"]["action"] == p["text_first"] for p in probes
        ),
        "enum_first": sum(p["answer"]["action"] == p["enum_first"] for p in probes),
        "rows": rows,
    }


def audit(root, prompts):
    manifest = load(root / "experiment.json")
    folder = root / "order-check"
    require(
        manifest["strategy"] == "order_check"
        and (folder / "revision.txt").read_text().strip() == manifest["revision"],
        "Mismatched decision job",
    )
    activation = load(root / "activation.json")
    require(
        activation["model"] == MODEL and activation["digest"] == DIGEST,
        "Unexpected model",
    )
    for path in (
        root / "initial-device.json",
        root / "warmed-device.json",
        folder / "device_after.json",
    ):
        device = next(item for item in load(path)["models"] if item["digest"] == DIGEST)
        require(
            device["size_vram"] >= device["size"] * 0.95 > 0,
            "Insufficient accelerator residency",
        )
    probes = ndjson(folder / "replay.jsonl")
    calls = ndjson(folder / "inference.ndjson")
    live = []
    requests = []
    for label, session in prompts.items():
        for msg in session:
            if msg["phase"] == "ranking":
                live.append({"session": label, "action": msg["output"]["action"]})
                requests.append(
                    {key: msg[key] for key in ("system", "input", "schema")}
                )
    require(len(probes) == len(calls) == 4 * len(requests), "Probe count mismatch")
    for (expected, request), actual, timing in zip(
        variants(requests), probes, calls, strict=True
    ):
        require(
            timing["model"] == MODEL
            and timing["phase"] == "ranking"
            and timing["status"] == "stop"
            and timing["generated_tokens"] > 0,
            "Missing completed inference",
        )
        require(
            expected == {k: v for k, v in actual.items() if k != "answer"},
            "Wrong input hash or order",
        )
        props = request["schema"]["properties"]
        require(
            set(actual["answer"]) == set(props)
            and all(actual["answer"][k] in prop["enum"] for k, prop in props.items()),
            "Unrecognized answer",
        )
    return {**summarize(probes, live), "manifest": manifest, "inference": stats(calls)}
