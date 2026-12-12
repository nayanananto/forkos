"""Continuous virtual jobs and inert, operator-selected incident fixtures."""

import json
import random
import secrets
import uuid
from contextlib import closing

from . import replay
from .guest_bridge import GuestBridgeError
from .guest_worker import INTAKE_PATH, JOBS as GUEST_JOBS, REPORT_FIXTURES, REPORT_PATH
from .runtime import ACTIVE, ActionError, evidence, mark


LIVE_CASES = {"changes", "missing", "unattributed"}
BLIND_REPORT = "report_blind"
BLIND_DECK = (
    ("report_normal", REPORT_PATH),
    ("report_missing_field", REPORT_PATH),
    ("report_stale", REPORT_PATH),
    ("report_wrong_type", INTAKE_PATH),
    ("report_integrity", REPORT_PATH),
    ("report_outage", REPORT_PATH),
)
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
            saved_jobs = {job["name"]: job for job in live["jobs"].values()}
            if runtime.guest:
                current_jobs = {}
                for role, (name, relative_path, _) in GUEST_JOBS.items():
                    job = saved_jobs.get(name) or {
                        "id": f"P-{role}", "name": name, "identity": "approved", "status": "running",
                        "writes": 0, "runs": 0, "last_result": "Waiting for first cycle",
                    }
                    current_jobs[job["id"]] = {**job, "output_state": "starting"}
                    path = f"/{relative_path}"
                    live["snapshot"].setdefault(path, f"Starting workspace output for {name}")
                    live["files"].setdefault(path, live["snapshot"][path])
                live["jobs"] = current_jobs
            else:
                live["jobs"] = {pid: job for pid, job in live["jobs"].items() if job["name"] in JOB_FILES}
            self.save(db, live)
            if live["active"]:
                state = runtime.load(db, live["active"])
                if (state.get("guest") or state.get("file_incident")) and state["status"] in ACTIVE_CASES:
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
                      "distribution": guest.distribution if guest else None, "kernel": guest.kernel if guest else None,
                      "simulator": guest.simulator if guest else None,
                      "simulator_version": guest.simulator_version if guest else None},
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
                    if state.get("file_incident"):
                        live["snapshot"][path] = live["files"][path]
            if self.guest_incident == state["id"]:
                try:
                    operation = "report_finish" if state.get("file_incident") else "finish"
                    self.runtime.guest_call(state, operation)
                except ActionError as error:
                    self.event(live, "Linux guest cleanup", str(error), "action")
                self.guest_incident = None
            self.event(live, "Incident session finished",
                       state["summary"], "action")
            live["active"], live["last_status"] = None, None
            return None
        return state

    def inject(self, kind, target, intensity, mode, model):
        if (kind not in LIVE_CASES | REPORT_FIXTURES | {BLIND_REPORT}
                or target not in {"docs", "projects", "mixed"} or not 3 <= intensity <= 12):
            raise ActionError("Choose a supported incident profile.")
        with closing(self.runtime.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            live = self.load(db)
            previous = self.runtime.load(db, live["active"]) if live["active"] else None
            if self.retire(live, previous):
                raise ActionError("Finish the active investigation or apply its recovery before injecting another case.")
            seed = secrets.randbelow(2**32)
            if kind in REPORT_FIXTURES or kind == BLIND_REPORT:
                return self.inject_report(db, live, kind, seed, mode, model)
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

    def inject_report(self, db, live, kind, seed, mode, model):
        if not self.runtime.guest or live.get("guest_error"):
            raise ActionError("The report exercise requires a connected Linux guest.")
        if not all(job.get("output_state") == "healthy" for job in live["jobs"].values()):
            raise ActionError("Wait for all six Linux jobs to produce their first healthy output.")
        processes = {pid: dict(job) for pid, job in live["jobs"].items()}
        blind = kind == BLIND_REPORT
        input_path = REPORT_PATH
        fixture = kind
        if blind:
            saved = live.get("blind_remaining", [])
            remaining = saved + list(range(live.get("blind_deck_size", 4), len(BLIND_DECK))) if saved else list(range(len(BLIND_DECK)))
            card = secrets.choice(remaining)
            fixture, input_path = BLIND_DECK[card]
            live["blind_remaining"] = [number for number in remaining if number != card]
            live["blind_deck_size"] = len(BLIND_DECK)
        state = self.runtime.session(f"live_{kind}", f"live_{fixture}", seed, mode, model,
                                     dict(live["snapshot"]), processes, {})
        receipt = self.runtime.guest_call(state, "report_start", kind=fixture, input_path=input_path)
        self.guest_incident = state["id"]
        targets = receipt["targets"]
        for path, item in targets.items():
            state["baseline"][path] = item["backup_content"]
            state["files"][path] = {"content": item["backup_content"] if blind else item["fixture_content"],
                                    "actor": None, "status": "baseline" if blind else "updated"}
        state["stream"] = {"kind": kind}
        state["file_incident"] = {
            "path": input_path, "targets": {path: {"backup_hash": item["backup_hash"], "fixture_hash": item["fixture_hash"]}
                                            for path, item in targets.items()},
            "misses": 0, "last_poll": -1, "alerted": False, "restored_outputs": [],
            "monitor_job": "Validator", "simulator": receipt["simulator"],
            "simulator_version": receipt["simulator_version"],
        }
        if blind:
            search = next(job for job in processes.values() if job["name"] == "Search Service")
            state["blind"] = {"search_start": search["runs"], "ready": False,
                              "expected_paths": list(targets), "service_outage": fixture == "report_outage"}
            state["summary"] = "Blind observation started. Waiting for fresh worker evidence."
            mark(state, "system", "Blind observation started", state["summary"])
            self.event(live, "Blind observation started", state["summary"], "action")
        else:
            state["summary"] = "Report fixture loaded. Waiting for the worker monitor to detect missed output."
            mark(state, "system", "Report fixture loaded",
                 f"{receipt['simulator']} will supply the demo input. Monitoring two missed Validator cycles.",
                 data={"simulator": receipt["simulator"], "version": receipt["simulator_version"]})
            self.event(live, "Report fixture injected", f"{receipt['simulator']} supplied the named report fixture.", "action")
        self.runtime.insert(db, state)
        live["active"] = live["last"] = state["id"]
        live["last_status"] = state["status"]
        self.save(db, live)
        return self.runtime.public(state)

    def monitor_report(self, live, state):
        incident = state["file_incident"]
        blind = state.get("blind")
        worker = next(job for job in live["jobs"].values() if job["name"] == incident["monitor_job"])
        if incident["alerted"] or (blind and blind["ready"]) or worker.get("polls", 0) == incident["last_poll"]:
            return
        incident["last_poll"] = worker.get("polls", 0)
        if worker.get("output_state") != "blocked" or worker["status"] != "running":
            incident["misses"] = 0
            if blind and all(job["status"] == "running" and job.get("output_state") == "healthy"
                             for job in live["jobs"].values()):
                search = next(job for job in live["jobs"].values() if job["name"] == "Search Service")
                if search["runs"] >= blind["search_start"] + 3:
                    blind["ready"] = True
                    detail = "All six workers are producing healthy output. Search advanced three cycles."
                    evidence(state, "pipeline_progress", detail, process_id=search["id"], paths=[f"/{GUEST_JOBS['search'][1]}"])
                    mark(state, "evidence", "Pipeline advanced", detail)
            return
        incident["misses"] += 1
        if incident["misses"] >= 2:
            incident["alerted"] = True
            if blind:
                blind["ready"] = True
            detail = "Validator is running but missed two output cycles. Trace the report from its source through search."
            state["summary"] = detail
            evidence(state, "output_stalled", detail, process_id=worker["id"], paths=[INTAKE_PATH if blind else incident["path"]])
            mark(state, "alert", "Worker output stalled", detail)
            self.event(live, "Worker output stalled", detail, "alert")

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
                background = self.background(live, state)
                live.pop("guest_error", None)
            except GuestBridgeError as error:
                background = []
                if live.get("guest_error") != str(error):
                    self.event(live, "Linux guest disconnected", str(error), "action")
                live["guest_error"] = str(error)
            if state:
                state["tick"] += 1
                for job, path, text in background:
                    incident = state.get("file_incident", {})
                    if ((not state.get("blind") and path == incident.get("path"))
                            or any(item["path"] == path for item in state["quarantine"])):
                        continue
                    self.runtime.write(state, job["id"], [path], contents=text)
                if state.get("guest") or state.get("file_incident"):
                    for job in live["jobs"].values():
                        state["processes"][job["id"]].update(job)
                if state["tick"] == 2 or state["tick"] % 5 == 0:
                    for job, path, _ in background:
                        evidence(state, "healthy_job", f"{job['name']} completed its background cycle.",
                                 process_id=job["id"], paths=[path])
                if live.get("guest_error") and (state.get("guest") or state.get("file_incident")):
                    state["status"], state["outcome"] = "needs_review", "review"
                    state["summary"] = live["guest_error"]
                    mark(state, "error", "Linux guest disconnected", state["summary"])
                elif state.get("file_incident"):
                    self.monitor_report(live, state)
                elif state["status"] in ACTIVE and state["tick"] % 2 == 0:
                    self.emit(live, state, 1)
                self.runtime.save(db, state)
            self.save(db, live)

    def background(self, live, state):
        jobs = list(live["jobs"].values())
        guest = self.runtime.guest
        if guest:
            by_name = {job["name"]: job for job in guest.call("health")["jobs"]}
            events = []
            for job in jobs:
                current = by_name[job["name"]]
                moved = current["pid"] != job.get("pid") or current["runs"] > job["runs"]
                job.update(pid=current["pid"], runs=current["runs"], writes=current["runs"],
                           status=current["status"], last_result=current["last_result"],
                           output_state=current.get("output_state", "starting"), polls=current.get("polls", 0),
                           reason=current.get("reason"), input_path=current.get("input_path"))
                if moved and current.get("path") and "content" in current:
                    events.append((job, current["path"], current["content"]))
        else:
            job = jobs[(live["tick"] - 1) % len(jobs)]
            for simulated in jobs:
                simulated.pop("pid", None)
                simulated["status"] = "running"
                simulated["output_state"] = "healthy"
                simulated.pop("reason", None)
                simulated.pop("input_path", None)
            path, caption = JOB_FILES[job["name"]]
            job["runs"] += 1
            job["writes"] += 1
            job["last_result"] = caption
            events = [(job, path, f"{caption} · virtual revision {job['runs']}")]
        for job, path, text in events:
            live["files"][path] = text
            if not (state and state.get("file_incident")) or job["name"] == "Notes Editor":
                live["snapshot"][path] = text
            self.event(live, job["name"], f"{job['last_result']} · cycle {job['runs']}")
        return events
