"""Continuous virtual jobs and inert, operator-selected incident fixtures."""

import json
import random
import secrets
import uuid
from contextlib import closing

from . import replay
from .guest_bridge import GuestBridgeError
from .runtime import ACTIVE, ActionError, evidence, mark


LIVE_CASES = {"changes", "missing", "unattributed"}
ACTIVE_CASES = ACTIVE | {"waiting_approval"}
JOB_FILES = {
    "Snapshot Sync": ("/exports/live-report.txt", "Synced the latest report"),
    "Notes Editor": ("/notes/live-draft.md", "Saved the workspace draft"),
    "Index Worker": ("/index/workspace-index.txt", "Refreshed the search index"),
}


class LiveWorkspace:
    def __init__(self, runtime):
        self.runtime = runtime
        self.guest_incident = None
        _, files, processes, _ = replay.build(2026, "sync")
        jobs = {item["id"]: {**item, "runs": 0, "last_result": "Waiting for first cycle"}
                for item in processes.values() if item["identity"] == "approved"}
        jobs["P-index"] = {
            "id": "P-index", "name": "Index Worker", "identity": "approved",
            "status": "running", "writes": 0, "runs": 0, "last_result": "Waiting for first cycle",
        }
        for path, _ in JOB_FILES.values():
            files[path] = f"Initial workspace data for {path}"
        initial = {
            "tick": 0, "jobs": jobs, "files": files, "snapshot": dict(files), "events": [],
            "active": None, "last": None, "last_status": None,
        }
        with closing(runtime.connect()) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS live_workspace (id INTEGER PRIMARY KEY, state TEXT)")
            db.execute("INSERT OR IGNORE INTO live_workspace VALUES (1, ?)", (json.dumps(initial),))
            live = self.load(db)
            if live["active"]:
                state = runtime.load(db, live["active"])
                if state.get("guest") and state["status"] in ACTIVE_CASES:
                    state["status"], state["outcome"] = "needs_review", "review"
                    state["summary"] = "The console restarted. The tracked Linux fixture belonged to the earlier guest session."
                    mark(state, "system", "Guest session ended", state["summary"])
                    runtime.save(db, state)

    def load(self, db):
        return json.loads(db.execute("SELECT state FROM live_workspace WHERE id = 1").fetchone()[0])

    def save(self, db, live):
        db.execute("UPDATE live_workspace SET state = ? WHERE id = 1", (json.dumps(live),))

    def event(self, live, title, detail, kind="job"):
        live["events"].append({"tick": live["tick"], "title": title, "detail": detail, "kind": kind})
        del live["events"][:-24]

    def visible(self, live, state):
        guest = self.runtime.guest
        return {
            "tick": live["tick"], "jobs": list(live["jobs"].values()), "events": live["events"][::-1],
            "active_run_id": live["active"] if state and state["status"] in ACTIVE_CASES else None,
            "active_status": state["status"] if state else None, "last_run_id": live["last"],
            "guest": {"configured": bool(guest), "online": bool(guest and guest.online and not live.get("guest_error")),
                      "distribution": guest.distribution if guest else None, "kernel": guest.kernel if guest else None},
        }

    def get(self):
        with closing(self.runtime.connect()) as db, db:
            live = self.load(db)
            state = self.runtime.load(db, live["active"]) if live["active"] else None
            return self.visible(live, state)

    def retire(self, live, state):
        if state and state["status"] not in ACTIVE_CASES:
            if state["outcome"] == "recovered":
                for item in state["recovery"]["changes"]:
                    path = item["path"]
                    live["files"][path] = state["files"][path]["content"]
            if self.guest_incident == state["id"]:
                try:
                    self.runtime.guest_call(state, "finish")
                except ActionError as error:
                    self.event(live, "Linux guest cleanup", str(error), "action")
                self.guest_incident = None
            self.event(live, "Incident session finished",
                       state["summary"], "action")
            live["active"], live["last_status"] = None, None
            return None
        return state

    def inject(self, kind, target, intensity, mode, model):
        if kind not in LIVE_CASES or target not in {"docs", "projects", "mixed"} or not 3 <= intensity <= 12:
            raise ActionError("Choose a supported incident profile.")
        with closing(self.runtime.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            live = self.load(db)
            previous = self.runtime.load(db, live["active"]) if live["active"] else None
            if self.retire(live, previous):
                raise ActionError("Finish the active investigation or apply its recovery before injecting another case.")
            seed = secrets.randbelow(2**32)
            prefixes = ("/docs/", "/projects/") if target == "mixed" else (f"/{target}/",)
            paths = [path for path in live["snapshot"] if path.startswith(prefixes)]
            paths = random.Random(seed).sample(paths, intensity)
            processes = {pid: {**job} for pid, job in live["jobs"].items()}
            actor = f"JOB-{uuid.uuid4().hex[:5].upper()}"
            processes[actor] = {"id": actor, "name": "Workspace Worker", "identity": "unregistered",
                                "status": "running", "writes": 0}
            case = f"live_{kind}"
            state = self.runtime.session(case, case, seed, mode, model, dict(live["snapshot"]), processes, {})
            for path, value in live["files"].items():
                state["files"][path]["content"] = value
                if value != state["baseline"][path]:
                    state["files"][path]["status"] = "updated"
            state["stream"] = {"actor": actor, "kind": kind, "paths": paths, "cursor": 0}
            if self.runtime.guest:
                receipt = self.runtime.guest_call(state, "start")
                self.guest_incident = state["id"]
                state["guest"] = {"pid": receipt["pid"], "process_state": receipt["process_state"],
                                  "artifact": "unobserved", "healthy_progress": 0}
                processes[actor]["pid"] = receipt["pid"]
                mark(state, "system", "Linux fixture registered",
                     f"Owned guest PID {receipt['pid']} started with a data-only incident profile.",
                     data={"pid": receipt["pid"], "process_state": receipt["process_state"]})
            mark(state, "system", "Continuous workspace", "Background jobs keep running during this investigation.")
            mark(state, "alert", "Workspace change alert", "A virtual file monitor detected an unexpected change batch.")
            if kind != "unattributed":
                evidence(state, "launch_record", f"A trusted launch record links {actor} to a virtual fixture.",
                         process_id=actor, path=replay.ARTIFACT_PATH)
            self.emit(live, state, 2)
            self.runtime.insert(db, state)
            live["active"] = live["last"] = state["id"]
            live["last_status"] = state["status"]
            self.event(live, "Incident injected", f"{len(paths)} virtual paths in the selected fixture.", "alert")
            self.save(db, live)
            return self.runtime.public(state)

    def emit(self, live, state, count):
        stream = state["stream"]
        actor = stream["actor"]
        count = min(count, len(stream["paths"]))
        cursor = stream["cursor"]
        paths = [stream["paths"][(cursor + offset) % len(stream["paths"])] for offset in range(count)]
        stream["cursor"] += count
        process = state["processes"][actor]
        if process["status"] == "paused":
            if not state["blocked"]:
                self.runtime.write(state, actor, paths)
                self.event(live, "Queued virtual changes blocked", f"{actor} is paused. Normal jobs are still running.", "action")
            return
        attributed = stream["kind"] != "unattributed"
        self.runtime.write(state, actor, paths, attributed=attributed)
        for path in paths:
            if stream["kind"] == "missing":
                state["files"][path]["content"] = None
            live["files"][path] = state["files"][path]["content"]
        if attributed:
            description = "reported missing" if stream["kind"] == "missing" else "changed"
            evidence(state, "attributed_writes", f"{len(paths)} virtual files {description} by {actor}.",
                     process_id=actor, paths=paths, operation=description)
        else:
            evidence(state, "attribution_pending", f"{len(paths)} file changes arrived without trusted process attribution.")
        self.event(live, "Virtual file monitor", f"{len(paths)} additional file observations.", "alert")

    def tick(self):
        with closing(self.runtime.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            live = self.load(db)
            live["tick"] += 1
            state = self.runtime.load(db, live["active"]) if live["active"] else None
            state = self.retire(live, state)
            if state and live["last_status"] != state["status"]:
                self.event(live, state["status"].replace("_", " ").capitalize(), state["summary"], "action")
                live["last_status"] = state["status"]
            try:
                background = self.background(live)
                live.pop("guest_error", None)
            except GuestBridgeError as error:
                background = []
                if live.get("guest_error") != str(error):
                    self.event(live, "Linux guest disconnected", str(error), "action")
                live["guest_error"] = str(error)
            if state:
                state["tick"] += 1
                for job, path, text in background:
                    self.runtime.write(state, job["id"], [path], contents=text)
                if state.get("guest"):
                    for job in live["jobs"].values():
                        state["processes"][job["id"]].update(job)
                if state["tick"] == 2 or state["tick"] % 5 == 0:
                    for job, path, _ in background:
                        evidence(state, "healthy_job", f"{job['name']} completed its background cycle.",
                                 process_id=job["id"], paths=[path])
                if live.get("guest_error") and state.get("guest"):
                    state["status"], state["outcome"] = "needs_review", "review"
                    state["summary"] = live["guest_error"]
                    mark(state, "error", "Linux guest disconnected", state["summary"])
                elif state["status"] in ACTIVE and state["tick"] % 2 == 0:
                    self.emit(live, state, 1)
                self.runtime.save(db, state)
            self.save(db, live)

    def background(self, live):
        jobs = list(live["jobs"].values())
        guest = self.runtime.guest
        if guest:
            by_name = {job["name"]: job for job in guest.call("health")["jobs"]}
            events = []
            for job in jobs:
                current = by_name[job["name"]]
                moved = current["pid"] != job.get("pid") or current["runs"] > job["runs"]
                job.update(pid=current["pid"], runs=current["runs"], writes=current["runs"],
                           status=current["status"], last_result=current["last_result"])
                if moved and current.get("path"):
                    events.append((job, current["path"], current["content"]))
        else:
            job = jobs[(live["tick"] - 1) % len(jobs)]
            for simulated in jobs:
                simulated.pop("pid", None)
                simulated["status"] = "running"
            path, caption = JOB_FILES[job["name"]]
            job["runs"] += 1
            job["writes"] += 1
            job["last_result"] = caption
            events = [(job, path, f"{caption} · virtual revision {job['runs']}")]
        for job, path, text in events:
            live["files"][path] = text
            live["snapshot"][path] = text
            self.event(live, job["name"], f"{job['last_result']} · cycle {job['runs']}")
        return events
