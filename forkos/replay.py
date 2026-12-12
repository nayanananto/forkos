"""Seeded event fixtures that operate on virtual records."""

import hashlib
import random


ARTIFACT_PATH = "/inbox/workspace-addon.sample"
ARTIFACT_CONTENT = "FORKOS_DEMO_INDICATOR_V1: inert text for the fixture scanner"
NOTES_PATH = "/notes/meeting-notes.md"

CASES = [
    {"id": "blind", "label": "Blind replay"},
    {"id": "sync", "label": "Approved sync"},
    {"id": "incident", "label": "Workspace incident"},
    {"id": "ambiguous", "label": "Incomplete attribution"},
]


def digest(text):
    if text is None:
        return "missing"
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def build(seed, requested_case):
    rng = random.Random(seed)
    case = rng.choice(("sync", "incident", "ambiguous")) if requested_case == "blind" else requested_case
    ids = [f"P{n}" for n in rng.sample(range(10, 100), 3)]
    names = ("Snapshot Sync", "Workspace Worker", "Notes Editor")
    processes = {
        pid: {
            "id": pid,
            "name": name,
            "identity": "unregistered" if index == 1 else "approved",
            "status": "running",
            "writes": 0,
        }
        for index, (pid, name) in enumerate(zip(ids, names))
    }
    exports = [f"/exports/report-{n:02d}.txt" for n in range(1, 25)]
    protected = [
        f"/{folder}/{label}-{n:02d}.txt"
        for folder, label in (("docs", "brief"), ("projects", "asset"))
        for n in range(1, 13)
    ]
    rng.shuffle(exports)
    rng.shuffle(protected)
    paths = exports if case == "sync" else protected
    actor = ids[0] if case == "sync" else ids[1]
    baseline = {path: f"Known-good contents for {path}\n" for path in exports + protected}
    baseline[NOTES_PATH] = "Meeting notes from the baseline snapshot.\n"
    baseline[ARTIFACT_PATH] = ARTIFACT_CONTENT
    plan = {
        "initial_actor": actor,
        "initial_paths": paths[:20],
        "followup_paths": paths[20:],
        "sync_actor": ids[0],
        "editor": ids[2],
        "background_path": exports[-1],
        "attribution_available": case != "ambiguous",
        "source_available": case == "incident",
    }
    return case, baseline, processes, plan
