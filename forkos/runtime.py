"""SQLite-backed virtual OS and deterministic incident actions."""

import json
import logging
import re
import secrets
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from . import replay
from .guest_bridge import GuestBridgeError
from .guest_worker import JOBS as GUEST_JOBS, REPORT_INPUTS, REPORT_OUTPUTS, SEARCH_QUERY
from .incident_log import save_incident_log


BOOKS = Path(__file__).resolve().parents[1] / "runbooks"
ACTIVE = {"queued", "investigating"}
FINISHED = {"completed", "needs_review", "failed"}
log = logging.getLogger(__name__)


class ActionError(ValueError):
    """A request was rejected before making a virtual change."""


def mark(state, kind, title, detail, tool=None, data=None):
    state["timeline"].append({
        "id": len(state["timeline"]) + 1,
        "tick": state["tick"],
        "kind": kind,
        "title": title,
        "detail": detail,
        "tool": tool,
        "data": data or {},
    })


def evidence(state, kind, detail, **data):
    record = {"id": f"E{len(state['evidence']) + 1:03d}", "kind": kind, "detail": detail, **data}
    state["evidence"].append(record)
    mark(state, "evidence", kind.replace("_", " ").capitalize(), f"{record['id']} · {detail}", data=record)
    return record


class Runtime:
    def __init__(self, db_path, guest=None, incident_log_dir=None):
        self.db_path = Path(db_path)
        self.incident_log_dir = Path(incident_log_dir) if incident_log_dir else self.db_path.parent / "incident-logs"
        self.report_write_errors = set()
        self.guest = guest
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.policy = json.loads((BOOKS / "policy.json").read_text(encoding="utf-8"))
        self.indicators = {replay.digest(replay.ARTIFACT_CONTENT)}
        with closing(self.connect()) as db, db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, created_at TEXT, state TEXT)")
            db.execute("CREATE TABLE IF NOT EXISTS incident_reports (run_id TEXT PRIMARY KEY, written INTEGER DEFAULT 0)")
            db.executemany(
                "INSERT OR IGNORE INTO incident_reports (run_id) "
                "SELECT id FROM runs WHERE json_extract(state, '$.status') = ?",
                ((status,) for status in FINISHED),
            )
            db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS runbooks USING fts5(source UNINDEXED, heading, excerpt)")
            db.execute("DELETE FROM runbooks")
            for book in sorted(BOOKS.glob("*.md")):
                sections = re.split(r"(?m)^## ", book.read_text(encoding="utf-8"))
                for section in sections[1:]:
                    heading, _, excerpt = section.partition("\n")
                    db.execute("INSERT INTO runbooks VALUES (?, ?, ?)", (book.name, heading.strip(), excerpt.strip()))

    def connect(self):
        return sqlite3.connect(self.db_path, timeout=10)

    def create(self, requested_case, seed, mode, model):
        if requested_case not in {c["id"] for c in replay.CASES} or mode not in {"live", "demo"}:
            raise ActionError("Choose a supported scenario and engine.")
        seed = secrets.randbelow(2**32) if seed is None else seed
        case, baseline, processes, plan = replay.build(seed, requested_case)
        state = self.session(requested_case, case, seed, mode, model, baseline, processes, plan)
        self.write(state, plan["initial_actor"], plan["initial_paths"], attributed=False)
        mark(state, "system", "Workspace opened", "Known-good snapshot loaded. Virtual jobs are running.")
        evidence(state, "bulk_write_alert", "20 files changed in one window. Attribution is pending.", count=20)
        mark(state, "alert", "20 files changed", "Investigate the writer, the destinations, and the workspace policy.")
        with closing(self.connect()) as db, db:
            self.insert(db, state)
        return self.public(state)

    def session(self, requested_case, case, seed, mode, model, baseline, processes, plan):
        return {
            "id": uuid.uuid4().hex[:12],
            "created_at": datetime.now(timezone.utc).isoformat(),
            "seed": seed,
            "case": requested_case,
            "resolved_case": case,
            "mode": mode,
            "model": model,
            "status": "queued",
            "outcome": None,
            "summary": "Initial alert recorded. Waiting for investigation.",
            "tick": 1,
            "baseline": baseline,
            "files": {path: {"content": body, "actor": None, "status": "baseline"} for path, body in baseline.items()},
            "processes": processes,
            "plan": plan,
            "evidence": [],
            "timeline": [],
            "quarantine": [],
            "recovery": None,
            "blocked": 0,
        }

    def insert(self, db, state):
        db.execute("INSERT INTO runs VALUES (?, ?, ?)", (state["id"], state["created_at"], json.dumps(state)))

    def save(self, db, state):
        db.execute("UPDATE runs SET state = ? WHERE id = ?", (json.dumps(state), state["id"]))
        if state["status"] in FINISHED:
            db.execute("INSERT OR IGNORE INTO incident_reports (run_id) VALUES (?)", (state["id"],))

    def flush_incident_logs(self):
        with closing(self.connect()) as db, db:
            pending = db.execute(
                "SELECT runs.id, runs.state FROM incident_reports JOIN runs ON runs.id = incident_reports.run_id "
                "WHERE incident_reports.written = 0"
            ).fetchall()
            written = []
            for run_id, saved in pending:
                try:
                    save_incident_log(self.incident_log_dir / f"forkos-{run_id}.txt", json.loads(saved))
                except OSError:
                    if run_id not in self.report_write_errors:
                        log.warning("Could not save incident report %s. It will be retried.", run_id, exc_info=True)
                        self.report_write_errors.add(run_id)
                else:
                    written.append((run_id,))
                    self.report_write_errors.discard(run_id)
            if written:
                db.executemany("UPDATE incident_reports SET written = 1 WHERE run_id = ?", written)

    def load(self, db, run_id):
        row = db.execute("SELECT state FROM runs WHERE id = ?", (run_id,)).fetchone()
        if row is None:
            raise ActionError("Run not found.")
        return json.loads(row[0])

    def mutate(self, run_id, change):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            state = self.load(db, run_id)
            result = change(state)
            self.save(db, state)
        if state["status"] in FINISHED:
            self.flush_incident_logs()
        return result

    def get(self, run_id):
        with closing(self.connect()) as db:
            return self.public(self.load(db, run_id))

    def recent(self):
        with closing(self.connect()) as db:
            rows = db.execute("SELECT state FROM runs ORDER BY created_at DESC LIMIT 15").fetchall()
        keys = ("id", "created_at", "mode", "model", "status", "outcome", "summary", "case", "seed")
        return [{key: state[key] for key in keys} for state in (json.loads(row[0]) for row in rows)]

    def status(self, run_id, status, detail):
        def change(state):
            if state["status"] in ACTIVE:
                state["status"] = status
                state["summary"] = detail
                if status == "needs_review":
                    state["outcome"] = "review"
                mark(state, "error" if status == "failed" else "system", status.replace("_", " ").capitalize(), detail)
            return self.public(state)

        return self.mutate(run_id, change)

    def approved_path(self, process, path):
        return any(path.startswith(prefix) for prefix in self.policy["approved"].get(process["name"], []))

    def violation(self, process, path):
        return path.startswith(tuple(self.policy["protected"])) and not self.approved_path(process, path)

    def write(self, state, actor, paths, attributed=True, contents=None):
        process = state["processes"][actor]
        if process["status"] == "paused":
            state["blocked"] += len(paths)
            evidence(state, "blocked_writes", f"{actor} attempted {len(paths)} queued virtual writes. The pause blocked them.",
                     process_id=actor, count=len(paths), paths=paths)
            return
        for path in paths:
            state["files"][path] = {
                "content": contents or f"Fixture revision {state['tick']} by {actor} for {path}\n",
                "actor": actor,
                "status": "affected" if attributed and self.violation(process, path) else "updated",
            }
        process["writes"] += len(paths)

    def window(self, state):
        if state.get("stream") or state["tick"] >= 5:
            return
        state["tick"] += 1
        tick = state["tick"]
        plan = state["plan"]
        actor = plan["initial_actor"]
        if tick == 2:
            if plan["attribution_available"]:
                process = state["processes"][actor]
                paths = plan["initial_paths"]
                for path in paths:
                    if self.violation(process, path):
                        state["files"][path]["status"] = "affected"
                evidence(state, "attributed_writes",
                         f"The runtime linked the original {len(paths)} writes to {actor} ({process['name']}).",
                         process_id=actor, paths=paths)
            else:
                evidence(state, "attribution_pending", "This replay has no trusted process attribution for the bulk writes.")
            self.write(state, plan["editor"], [replay.NOTES_PATH], contents="Latest approved meeting notes, saved during the alert.\n")
            evidence(state, "user_edit", "Notes Editor saved a new version of meeting-notes.md.",
                     process_id=plan["editor"], paths=[replay.NOTES_PATH])
        if tick == 3 and plan["source_available"]:
            evidence(state, "launch_record", f"A launch record links {actor} to a virtual artifact.",
                     process_id=actor, path=replay.ARTIFACT_PATH)
        if tick in (3, 4):
            start = (tick - 3) * 2
            paths = plan["followup_paths"][start:start + 2]
            running = state["processes"][actor]["status"] == "running"
            self.write(state, actor, paths, attributed=plan["attribution_available"])
            if running and plan["attribution_available"]:
                evidence(state, "attributed_writes", f"{actor} completed {len(paths)} more virtual writes.",
                         process_id=actor, paths=paths)
            elif running:
                evidence(state, "unattributed_writes", f"{len(paths)} more writes were recorded. Attribution is unavailable.")
            if plan["sync_actor"] != actor:
                self.write(state, plan["sync_actor"], [plan["background_path"]])
                evidence(state, "healthy_job", "Snapshot Sync completed an export while incident handling continued.",
                         process_id=plan["sync_actor"], paths=[plan["background_path"]])
        if tick == 5:
            evidence(state, "window_complete", "All scheduled observation windows have been delivered.")

    def observe_events(self, state):
        self.window(state)
        fields = ("id", "name", "identity", "status", "pid")
        if state.get("blind"):
            fields += ("output_state", "input_path", "runs")
        return {
            "tick": state["tick"],
            "more_windows": state["tick"] < 5,
            "evidence": self.observable(state),
            "processes": [
                {key: process[key] for key in fields if key in process}
                for process in state["processes"].values()
            ],
        }

    def observable(self, state):
        if not state.get("stream"):
            return state["evidence"]
        useful = [item for item in state["evidence"] if item["kind"] != "healthy_job"]
        normal = [item for item in state["evidence"] if item["kind"] == "healthy_job"]
        return sorted(useful[:4] + useful[max(4, len(useful) - 10):] + normal[-2:], key=lambda item: item["id"])

    def inspect_process(self, state, process_id):
        process = self.process(state, process_id)
        linked = [event for event in state["evidence"] if event.get("process_id") == process_id]
        fields = ("id", "name", "identity", "status", "pid")
        if state.get("file_incident"):
            fields += ("output_state", "input_path", "reason", "runs")
        return {
            **{key: process[key] for key in fields if key in process},
            "evidence": linked,
            "attributed_destinations": sorted({path for event in linked for path in event.get("paths", [])}),
        }

    def search_runbook(self, state, query, *, performance=False, game=False, linux=False, encoding=False):
        words = list(dict.fromkeys(re.findall(r"[a-zA-Z0-9]+", query.lower())))[:14]
        if not words:
            return {"matches": []}
        query = " OR ".join(f'"{word}"' for word in words)
        with closing(self.connect()) as db:
            rows = db.execute(
                "SELECT source, heading, excerpt FROM runbooks WHERE runbooks MATCH ? "
                "AND (source IN ('performance.md', 'game.md', 'linux.md', 'encoding.md')) = ? AND (source = 'game.md') = ? "
                "AND (source = 'linux.md') = ? AND (source = 'encoding.md') = ? "
                "ORDER BY bm25(runbooks,0,3,1) LIMIT 3",
                (query, performance, game, linux, encoding),
            ).fetchall()
        return {"matches": [{"source": source, "heading": heading, "excerpt": excerpt} for source, heading, excerpt in rows]}

    def process(self, state, process_id):
        if process_id not in state["processes"]:
            raise ActionError("Use a process ID from the observed process inventory.")
        return state["processes"][process_id]

    def find_event(self, state, event_id):
        event = next((event for event in state["evidence"] if event["id"] == event_id), None)
        if event is None:
            raise ActionError("Cite an evidence ID from the current incident.")
        return event

    def guest_call(self, state, operation, **arguments):
        if not self.guest or not self.guest.online:
            raise ActionError("The Linux guest is disconnected. Review the saved incident evidence.")
        try:
            return self.guest.call(operation, run_id=state["id"], **arguments)
        except GuestBridgeError as error:
            raise ActionError(str(error)) from error

    def pause_process(self, state, process_id, evidence_id, rationale):
        process = self.process(state, process_id)
        event = self.find_event(state, evidence_id)
        if (event["kind"] != "attributed_writes" or event.get("process_id") != process_id
                or not any(self.violation(process, path) for path in event.get("paths", []))):
            raise ActionError("Pause requires attributed writes by this process outside its allowed scope in protected folders.")
        if state.get("guest"):
            if state["stream"]["actor"] != process_id:
                raise ActionError("The requested process is not the Linux guest's owned fixture worker.")
            receipt = self.guest_call(state, "pause")
            if receipt["process_state"] != "paused":
                raise ActionError("The Linux kernel did not show the fixture worker as paused.")
            state["guest"]["process_state"] = receipt["process_state"]
            mark(state, "evidence", "Linux process stopped", f"Guest PID {receipt['pid']} is stopped in /proc.",
                 data={"pid": receipt["pid"], "process_state": receipt["process_state"]})
        process["status"] = "paused"
        mark(state, "decision", f"{process_id} paused", f"{evidence_id} · {rationale}", "pause_process")
        return {"process_id": process_id, "status": "paused", "evidence_id": evidence_id,
                **({"guest_pid": process["pid"], "kernel_state": "paused"} if "pid" in process else {})}

    def quarantine_artifact(self, state, process_id, evidence_id, rationale):
        process = self.process(state, process_id)
        event = self.find_event(state, evidence_id)
        if process["status"] != "paused" or event["kind"] != "launch_record" or event.get("process_id") != process_id:
            raise ActionError("Quarantine requires a paused process and its observed launch record.")
        path = event["path"]
        existing = next((item for item in state["quarantine"] if item["path"] == path), None)
        if existing:
            return existing
        artifact_hash = replay.digest(state["files"][path]["content"])
        if state.get("guest"):
            receipt = self.guest_call(state, "quarantine")
            if receipt["artifact"] != "quarantined" or receipt["sha256"] != artifact_hash:
                raise ActionError("The guest fixture quarantine receipt did not match the expected digest.")
            state["guest"]["artifact"] = "quarantined"
        item = {
            "id": f"Q{len(state['quarantine']) + 1:02d}", "path": path, "process_id": process_id,
            "verdict": "pending", "blocked": True, "sha256": artifact_hash,
        }
        state["files"][path]["status"] = "quarantined"
        state["quarantine"].append(item)
        mark(state, "decision", "Virtual artifact quarantined", f"{evidence_id} · {rationale}", "quarantine_artifact")
        return item

    def scan_quarantine(self, state, quarantine_id):
        item = next((item for item in state["quarantine"] if item["id"] == quarantine_id), None)
        if not item:
            raise ActionError("Provide an existing quarantine ID.")
        item["verdict"] = "simulated_indicator_match" if item["sha256"] in self.indicators else "inconclusive"
        return item

    def verify_state(self, state):
        self.window(state)
        if not state.get("stream") and state["tick"] == 5 and not state["blocked"]:
            for event in state["evidence"]:
                actor = event.get("process_id")
                if event["kind"] == "attributed_writes" and state["processes"][actor]["status"] == "paused":
                    # A virtual write probe tests containment after the fixture's last scheduled window.
                    path = event["paths"][0]
                    self.write(state, actor, [path])
                    break
        proof = {}
        if state.get("guest"):
            snapshot = self.guest_call(state, "status")
            proof = {"guest_pid": snapshot["pid"], "kernel_state": snapshot["process_state"],
                     "healthy_jobs": sum(job["status"] == "running" for job in snapshot["jobs"])}
        return {
            "tick": state["tick"],
            "blocked_writes": state["blocked"],
            "processes": [
                {"id": process["id"], "name": process["name"], "status": process["status"]}
                for process in state["processes"].values()
            ],
            "evidence": self.observable(state),
            **proof,
        }

    def stage_recovery(self, state, process_id, rationale):
        process = self.process(state, process_id)
        if process["status"] != "paused" or not state["blocked"]:
            raise ActionError("Verify containment in a later observation window before staging recovery.")
        if state["recovery"]:
            return state["recovery"]
        changes, preserved = [], []
        for path, entry in sorted(state["files"].items()):
            before = replay.digest(entry["content"])
            after = replay.digest(state["baseline"][path])
            if before == after:
                continue
            if entry["actor"] == process_id and entry["status"] == "affected":
                changes.append({"path": path, "before_hash": before, "after_hash": after})
            else:
                preserved.append({"path": path, "hash": before})
        if not changes:
            raise ActionError("There are no verified affected files to stage.")
        recovery = {"id": f"F-{state['id'][:6].upper()}", "state": "staged", "process_id": process_id,
                    "changes": changes, "preserved": preserved, "verified": False}
        state["recovery"] = recovery
        mark(state, "recovery", "Recovery fork staged",
             f"{len(changes)} files to restore and {len(preserved)} newer edits to preserve. {rationale}", "stage_recovery",
             {"changes": changes, "preserved": preserved})
        return recovery

    def close_case(self, state, disposition, evidence_id, rationale):
        event = self.find_event(state, evidence_id)
        if disposition == "normal" and state.get("blind"):
            validated = {item["paths"][0] for item in state["evidence"] if item["kind"] == "valid_input"}
            if (event["kind"] != "pipeline_progress" or validated != REPORT_INPUTS.keys()
                    or state["file_incident"]["alerted"] or state["quarantine"]):
                raise ActionError("Normal needs observed pipeline progress and successful validation of both inputs.")
            state["status"], state["outcome"] = "completed", "normal"
        elif disposition == "normal":
            writes = [item for item in state["evidence"] if item["kind"] == "attributed_writes"]
            if (event not in writes or not writes or
                    any(not all(self.approved_path(self.process(state, item["process_id"]), path)
                                for path in item["paths"]) for item in writes)):
                raise ActionError("Normal requires observed attribution and approved scopes for the investigated writes.")
            state["status"], state["outcome"] = "completed", "normal"
        elif disposition == "approval":
            if not state["recovery"] or state["recovery"]["state"] != "staged":
                raise ActionError("Stage a recovery fork before requesting approval.")
            if state.get("guest") and not any(item["verdict"] == "simulated_indicator_match"
                                             for item in state["quarantine"]):
                raise ActionError("Quarantine and scan the identified Linux fixture before requesting removal approval.")
            state["status"] = "waiting_approval"
        elif disposition == "review":
            if state["tick"] < 4:
                raise ActionError("Check another observation window before closing for review.")
            state["status"], state["outcome"] = "needs_review", "review"
        else:
            raise ActionError("Choose normal, approval, or review.")
        state["summary"] = rationale
        mark(state, "decision", state["status"].replace("_", " ").capitalize(),
             f"{evidence_id} · {rationale}", "close_case")
        return {"status": state["status"], "outcome": state["outcome"]}

    def inspect_report(self, state):
        if state.get("blind"):
            raise ActionError("Use inspect_input with an observed pipeline path.")
        return self.report_inspection(state)

    def inspect_input(self, state, path):
        if not state.get("blind") or path not in REPORT_INPUTS:
            raise ActionError("Use a managed input path from the observed blind test pipeline.")
        return self.report_inspection(state, path)

    def report_inspection(self, state, path=None):
        incident = state.get("file_incident")
        if not incident or not (incident["alerted"] or state.get("blind", {}).get("ready")):
            raise ActionError("Wait for the report monitor to collect worker evidence.")
        receipt = self.guest_call(state, "report_inspect", path=path)
        if receipt["valid"]:
            if state.get("blind"):
                record = evidence(state, "valid_input", f"{receipt['path']} passed validation.",
                                  paths=[receipt["path"]], digest=receipt["hash"])
                return {**receipt, "evidence_id": record["id"]}
            return receipt
        record = evidence(state, "invalid_input",
                          f"{receipt['path']} failed validation. {receipt['reason']}",
                          paths=[receipt["path"]], digest=receipt["hash"], reason=receipt["reason"],
                          dependent_jobs=receipt["dependent_jobs"])
        incident["diagnosis"] = record["id"]
        incident["diagnosed_path"] = receipt["path"]
        incident["fault"] = receipt["reason"]
        if not state["quarantine"]:
            state["files"][receipt["path"]]["status"] = "affected"
        return {**receipt, "evidence_id": record["id"]}

    def quarantine_report(self, state, evidence_id, rationale):
        incident = state.get("file_incident")
        if not incident or not incident["alerted"] or (not state.get("blind") and evidence_id != incident.get("diagnosis")):
            raise ActionError("Inspect the report and cite its latest failed validation.")
        record = self.find_event(state, evidence_id)
        if record["kind"] != "invalid_input" or len(record["paths"]) != 1:
            raise ActionError("Use validation evidence for the source of the invalid data.")
        path = record["paths"][0]
        target = incident["targets"].get(path)
        if not target:
            raise ActionError("Use validation evidence for the source of the invalid data.")
        receipt = self.guest_call(state, "report_quarantine", path=path, digest=record["digest"])
        if receipt["path"] != path or receipt["hash"] != target["fixture_hash"] or not receipt["quarantined"]:
            raise ActionError("The report quarantine receipt did not match the diagnosed fixture.")
        existing = next((item for item in state["quarantine"] if item["path"] == path), None)
        if existing:
            return existing
        item = {"id": f"Q{len(state['quarantine']) + 1:02d}", "path": path, "process_id": None, "verdict": "invalid_demo_input",
                "blocked": True, "sha256": receipt["hash"]}
        incident.update(diagnosis=record["id"], diagnosed_path=receipt["path"], fault=record["reason"])
        state["quarantine"].append(item)
        state["files"][path]["status"] = "quarantined"
        mark(state, "decision", "Invalid report quarantined", f"{evidence_id} · {rationale}", "quarantine_report")
        return item

    def stage_report_recovery(self, state, rationale):
        incident = state.get("file_incident")
        if not incident or not state["quarantine"]:
            raise ActionError("Isolate the invalid report before staging the clean input.")
        if {item["path"] for item in state["quarantine"]} != incident["targets"].keys():
            raise ActionError("Check for other independently invalid inputs before staging recovery.")
        changes = [{"path": path, "before_hash": item["fixture_hash"], "after_hash": item["backup_hash"]}
                   for path, item in sorted(incident["targets"].items())]
        return self.stage_report_plan(state, changes, rationale)

    def probe_report_service(self, state):
        incident = state.get("file_incident")
        if not state.get("blind") or not incident or not state["blind"]["ready"]:
            raise ActionError("Wait for the monitor to collect report pipeline evidence.")
        receipt = self.guest_call(state, "report_probe")
        kind = "service_available" if receipt["available"] else "service_unavailable"
        record = evidence(state, kind, receipt["reason"], endpoint="/report")
        return {**receipt, "endpoint": "/report", "evidence_id": record["id"]}

    def stage_service_recovery(self, state, evidence_id, rationale):
        event = self.find_event(state, evidence_id)
        validated = {item["paths"][0] for item in state["evidence"] if item["kind"] == "valid_input"}
        if (not state.get("blind", {}).get("service_outage") or event["kind"] != "service_unavailable"
                or validated != REPORT_INPUTS.keys() or state["quarantine"]):
            raise ActionError("Service recovery requires an unavailable endpoint and two verified clean inputs.")
        state["file_incident"].update(diagnosis=event["id"], fault=event["detail"], service_issue=True)
        return self.stage_report_plan(state, [], rationale, service=True)

    def stage_report_plan(self, state, changes, rationale, service=False):
        if state["recovery"]:
            return state["recovery"]
        targets = {item["path"] for item in changes}
        plan = {"id": f"F-{state['id'][:6].upper()}", "state": "staged", "changes": changes,
                "preserved": self.preserved_updates(state, targets), "verified": False}
        if service:
            plan["service"] = "/report"
        state["recovery"] = plan
        title = "Report service recovery staged" if service else "Report recovery staged"
        tool = "stage_service_recovery" if service else "stage_report_recovery"
        mark(state, "recovery", title, rationale, tool,
             {"changes": changes, "preserved": plan["preserved"], **({"endpoint": "/report"} if service else {})})
        return plan

    @staticmethod
    def preserved_updates(state, targets):
        downstream = {f"/{path}" for name, path, _ in GUEST_JOBS.values() if name != "Notes Editor"}
        return [
            {"path": path, "hash": replay.digest(entry["content"])}
            for path, entry in sorted(state["files"].items())
            if path not in targets and entry["content"] != state["baseline"][path]
            and not (state.get("file_incident") and path in downstream)
        ]

    def recover_report(self, state):
        incident = state["file_incident"]
        receipt = self.guest_call(state, "report_recover")
        expected = {path: item["backup_hash"] for path, item in incident["targets"].items()}
        if (receipt["hashes"] != expected or receipt["service_restored"] != bool(state["recovery"].get("service"))
                or receipt["fresh_cycles"] < 2
                or receipt["healthy_jobs"] != len(GUEST_JOBS)
                or set(receipt["restored_outputs"]) != set(REPORT_OUTPUTS)
                or receipt["search_query"] != SEARCH_QUERY or receipt["search_matches"] < 1):
            raise ActionError("Wait for verified report, index and search results and six healthy workers.")
        for output in receipt["outputs"]:
            if replay.digest(output["content"]) != output["hash"]:
                raise ActionError("The downstream file receipt failed hash verification.")
            actor = next(pid for pid, p in state["processes"].items() if p["name"] == output["name"])
            state["files"][output["path"]] = {"actor": actor, "status": "updated", "content": output["content"]}
            state["processes"][actor].update(output_state="healthy", reason=None, runs=output["runs"],
                                               writes=output["runs"], last_result="Output verified")
        state["recovery"]["preserved"] = self.preserved_updates(state, set(expected))
        incident["restored_outputs"] = receipt["restored_outputs"]
        incident["fresh_cycles"] = receipt["fresh_cycles"]
        incident["healthy_jobs"] = receipt["healthy_jobs"]
        incident["search_query"] = receipt["search_query"]
        incident["search_matches"] = receipt["search_matches"]
        incident["service_restored"] = receipt["service_restored"]
        if receipt["service_restored"]:
            verified = "The report endpoint returned a healthy response."
        elif len(expected) > 1:
            verified = "Both recovered input hashes matched the known-good versions."
        else:
            verified = "The recovered input hash matched the known-good version."
        mark(state, "recovery", "Report pipeline and search verified",
             verified + " All four downstream workers produced fresh outputs, and search found the report.",
             data={"input_hash": receipt["hash"], "restored_input_hashes": receipt["hashes"],
                   "service_restored": receipt["service_restored"], "restored_outputs": incident["restored_outputs"],
                   "fresh_cycles": incident["fresh_cycles"], "search_query": incident["search_query"],
                   "search_matches": incident["search_matches"]})

    def apply(self, run_id, recovery_id):
        def change(state):
            recovery = state["recovery"]
            if not recovery or recovery["id"] != recovery_id:
                raise ActionError("Recovery fork not found.")
            if recovery["state"] == "applied":
                return self.public(state)
            if state["status"] != "waiting_approval":
                raise ActionError("This recovery fork is not awaiting approval.")
            for item in recovery["changes"]:
                if replay.digest(state["files"][item["path"]]["content"]) != item["before_hash"]:
                    raise ActionError("An affected file changed after the preview. Review the case again.")
            if state.get("stream"):
                targets = {item["path"] for item in recovery["changes"]}
                recovery["preserved"] = self.preserved_updates(state, targets)
            for item in recovery["preserved"]:
                if replay.digest(state["files"][item["path"]]["content"]) != item["hash"]:
                    raise ActionError("A preserved file changed after the preview. Review the case again.")
            mark(state, "recovery", "Operator approved recovery",
                 "The operator approved the staged plan for the runtime to apply.",
                 data={"recovery_id": recovery_id})
            if state.get("file_incident"):
                self.recover_report(state)
            elif not state["blocked"] or self.process(state, recovery["process_id"])["status"] != "paused":
                raise ActionError("Verify containment before applying recovery.")
            if state.get("guest"):
                expected = {item["path"]: item["after_hash"] for item in recovery["changes"]}
                receipt = self.guest_call(state, "recover", paths=list(expected))
                if (receipt["process_state"] != "exited" or not receipt["artifact_absent"]
                        or receipt["healthy_progress"] != len(GUEST_JOBS) or receipt["hashes"] != expected):
                    raise ActionError("The Linux recovery receipt did not prove removal, restored files and healthy jobs.")
                state["guest"].update(pid=receipt["pid"], process_state="exited", artifact="removed",
                                      healthy_progress=receipt["healthy_progress"])
                state["processes"][recovery["process_id"]]["status"] = "exited"
                for item in state["quarantine"]:
                    item["removed"] = True
                    state["files"][item["path"]].update(status="removed", content=None)
                mark(state, "recovery", "Linux fixture removed",
                     f"Guest PID {receipt['pid']} exited and the inert artifact was removed from quarantine.",
                     data={"pid": receipt["pid"], "artifact_absent": True})
            for item in recovery["changes"]:
                path = item["path"]
                state["files"][path] = {"content": state["baseline"][path], "actor": None, "status": "restored"}
            restored_ok = all(replay.digest(state["files"][item["path"]]["content"]) == item["after_hash"]
                              for item in recovery["changes"])
            preserved_ok = all(replay.digest(state["files"][item["path"]]["content"]) == item["hash"]
                               for item in recovery["preserved"])
            if not (restored_ok and preserved_ok):
                raise ActionError("Recovery verification failed. The transaction was rolled back.")
            recovery["state"], recovery["verified"] = "applied", True
            state["status"], state["outcome"] = "completed", "recovered"
            restored = len(recovery["changes"])
            preserved = len(recovery["preserved"])
            state["summary"] = (f"Verified {restored} restored {'file' if restored == 1 else 'files'} and preserved "
                                f"{preserved} newer {'edit' if preserved == 1 else 'edits'}.")
            if state.get("guest"):
                state["summary"] += " Linux confirmed the fixture exited, the artifact is absent and all healthy jobs advanced."
            if state.get("file_incident"):
                state["summary"] += " Four downstream workers produced fresh cycles and search found the recovered report."
            if recovery.get("service"):
                state["summary"] = "Verified the restored report service. Four downstream workers produced fresh cycles and search found the report."
            mark(state, "recovery", "Recovery applied and verified", state["summary"], data={"recovery_id": recovery_id})
            return self.public(state)

        return self.mutate(run_id, change)

    def invoke(self, run_id, name, arguments):
        handlers = {
            "observe_events": self.observe_events, "inspect_process": self.inspect_process,
            "search_runbook": self.search_runbook, "pause_process": self.pause_process,
            "quarantine_artifact": self.quarantine_artifact, "scan_quarantine": self.scan_quarantine,
            "verify_state": self.verify_state, "stage_recovery": self.stage_recovery,
            "inspect_report": self.inspect_report, "inspect_input": self.inspect_input, "quarantine_report": self.quarantine_report,
            "stage_report_recovery": self.stage_report_recovery, "probe_report_service": self.probe_report_service,
            "stage_service_recovery": self.stage_service_recovery,
            "close_case": self.close_case,
        }

        def change(state):
            if state["status"] not in ACTIVE:
                return {"ok": False, "error": "This incident is no longer open for agent actions."}
            try:
                rationale = arguments.get("rationale")
                if rationale is not None and not 5 <= len(rationale.strip()) <= 360:
                    raise ActionError("Supply a short decision rationale of 5 to 360 characters.")
                result = handlers[name](state, **arguments)
                outcome = {"ok": True, **result}
                mark(state, "tool", name.replace("_", " "), "Tool result recorded.", name,
                     {"arguments": arguments, "result": outcome})
                return outcome
            except ActionError as error:
                outcome = {"ok": False, "error": str(error)}
                mark(state, "tool", name.replace("_", " "), str(error), name, {"arguments": arguments, "result": outcome})
                return outcome

        return self.mutate(run_id, change)

    def public(self, state):
        keys = ("id", "created_at", "seed", "case", "mode", "model", "status", "outcome", "summary", "tick",
                "timeline", "recovery", "quarantine")
        view = {key: state[key] for key in keys}
        if state.get("stream"):
            view["stream"] = True
        reveal = state["status"] not in ACTIVE and not (state.get("blind") and state["status"] == "waiting_approval")
        if reveal:
            view["resolved_case"] = state["resolved_case"]
        if blind := state.get("blind"):
            view["blind"] = {"ready": blind["ready"]}
            if reveal:
                expected = blind.get("expected_paths", [blind["expected_path"]] if blind.get("expected_path") else [])
                attempted_quarantine = any(item["tool"] == "quarantine_report" for item in state["timeline"])
                if blind.get("service_outage"):
                    passed = (state["outcome"] == "recovered" and not attempted_quarantine
                              and bool(state["file_incident"].get("service_restored")))
                    action = "restore_service"
                elif expected:
                    passed = (state["outcome"] == "recovered" and [item["path"] for item in state["quarantine"]]
                              and {item["path"] for item in state["quarantine"]} == set(expected)
                              and state["recovery"]["verified"])
                    action = "restore_files"
                else:
                    passed = state["outcome"] == "normal" and not attempted_quarantine
                    action = "observe"
                view["blind"].update(expected_path=expected[0] if len(expected) == 1 else None,
                                     expected_paths=expected, expected_action=action, passed=bool(passed))
        processes = list(state["processes"].values())
        known_actors = {event.get("process_id") for event in state["evidence"] if event.get("paths")}
        view["processes"] = [
            {**process, "writes": process["writes"] if state.get("file_incident") or process["id"] in known_actors else 0}
            for process in processes
        ]
        view["files"] = [
            {"path": path, "status": entry["status"], "hash": replay.digest(entry["content"]),
             "last_process": entry["actor"] if entry["actor"] in known_actors else None}
            for path, entry in sorted(state["files"].items())
        ]
        view["stats"] = {
            "changed_files": sum(entry["status"] != "removed" and entry["content"] != state["baseline"][path]
                                 for path, entry in state["files"].items()),
            "affected_files": sum(entry["status"] == "affected" for entry in state["files"].values()),
            "restored_files": sum(entry["status"] == "restored" for entry in state["files"].values()),
            "paused_processes": sum(process["status"] == "paused" for process in processes),
            "healthy_processes": sum(process["identity"] == "approved" and process["status"] == "running"
                                     for process in processes),
            "blocked_writes": state["blocked"],
        }
        evidence_id = next((item["id"] for item in state["evidence"] if item["kind"] == "attributed_writes"), None)
        recovery = state["recovery"]
        artifact = next(iter(state["quarantine"]), None)
        guest = state.get("guest")
        target = (state.get("stream") or state["plan"]).get("actor") or state["plan"].get("initial_actor")
        process = state["processes"].get(target, {})
        view["control"] = {
            "environment": "linux" if guest else "simulation",
            "evidence_id": evidence_id,
            "policy_lookup": any(item["tool"] == "search_runbook" and
                                 item["data"].get("result", {}).get("matches") for item in state["timeline"]),
            "process_id": target if evidence_id else None, "pid": guest["pid"] if guest and evidence_id else None,
            "process_state": process.get("status") if evidence_id else None, "blocked_writes": state["blocked"],
            "artifact": guest["artifact"] if guest else "quarantined" if artifact else "unobserved",
            "artifact_id": artifact["id"] if artifact else None,
            "staged_files": len(recovery["changes"]) if recovery else 0,
            "restored_files": view["stats"]["restored_files"],
            "preserved_files": len(recovery["preserved"]) if recovery else 0,
            "healthy_jobs": view["stats"]["healthy_processes"],
            "healthy_progress": guest["healthy_progress"] if guest else 0,
            "verified": bool(recovery and recovery["verified"]),
        }
        if state.get("file_incident"):
            incident = state["file_incident"]
            worker = next(process for process in processes if process["name"] == incident.get("monitor_job", "Snapshot Sync"))
            healthy = incident.get("healthy_jobs", sum(p.get("output_state") == "healthy" and p["status"] == "running"
                                                       for p in processes))
            view["stats"]["healthy_processes"] = healthy
            view["control"].update(
                kind="file_input", environment="linux", alerted=incident["alerted"],
                input_path=incident.get("diagnosed_path") if state.get("blind") else incident["path"],
                evidence_id=incident.get("diagnosis"), fault=incident.get("fault"), process_id=worker["id"],
                pid=worker.get("pid"), process_state=worker["status"], restored_outputs=incident["restored_outputs"],
                monitor_job=incident.get("monitor_job"), simulator=incident.get("simulator"),
                simulator_version=incident.get("simulator_version"),
                search_query=incident.get("search_query"), search_matches=incident.get("search_matches"),
                service_issue=incident.get("service_issue", False), service_restored=incident.get("service_restored", False),
                fresh_cycles=incident.get("fresh_cycles", 0), healthy_jobs=healthy,
                healthy_progress=len(incident["restored_outputs"]),
            )
        return view
