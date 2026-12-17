"""Linux guest supervisor for owned demo processes and inert fixture records."""

import base64
import hashlib
import json
import os
import platform
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from contextlib import contextmanager
from pathlib import Path

if __package__:
    from .encode_worker import EncodingLab
    from .linux_game import LinuxGame
    from .linux_lab import LinuxLab, LinuxError
    from .search_lab import SearchLab
else:
    from encode_worker import EncodingLab
    from linux_game import LinuxGame
    from linux_lab import LinuxLab, LinuxError
    from search_lab import SearchLab


JOBS = {
    "source": ("Report Source", "reports/latest.json", "Published a report from the mock source"),
    "sync": ("Snapshot Sync", "exports/report-intake.json", "Copied the report to intake"),
    "validator": ("Validator", "exports/live-report.txt", "Validated and published the report"),
    "index": ("Index Worker", "index/workspace-index.txt", "Indexed the project filenames"),
    "search": ("Search Service", "search/latest.json", "Queried the current index"),
    "notes": ("Notes Editor", "notes/live-draft.md", "Saved a draft revision"),
}
REPORT_OUTPUTS = ("Snapshot Sync", "Validator", "Index Worker", "Search Service")
SEARCH_QUERY = "daily workspace report"
ARTIFACT = b"FORKOS_DEMO_INDICATOR_V1: inert text for the fixture scanner"
REPORT_PATH = "/reports/latest.json"
INTAKE_PATH = "/" + JOBS["sync"][1]
REPORT_INPUTS = {REPORT_PATH: "source", INTAKE_PATH: "sync"}
REPORT_VERSION = 10
REPORT_FIXTURES = {"report_missing_field", "report_wrong_type", "report_stale"}
GOOD_REPORT = {"version": REPORT_VERSION, "title": "Daily workspace report", "items": ["sample project activity"]}
LOOPBACK_HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class GuestError(ValueError):
    pass


class WireMock:
    def __init__(self, root, jar):
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        self.url = f"http://127.0.0.1:{port}"
        credentials = "forkos:" + secrets.token_hex(16)
        self.auth = "Basic " + base64.b64encode(credentials.encode()).decode()
        self.mapping = str(uuid.uuid4())
        directory = root / "wiremock"
        directory.mkdir()
        # Java loads its classes on demand. Keep reads on the guest filesystem under WSL.
        local_jar = directory / "wiremock-standalone.jar"
        try:
            shutil.copyfile(jar, local_jar)
        except OSError as error:
            raise GuestError("The Linux guest could not read the configured WireMock JAR.") from error
        try:
            self.process = subprocess.Popen(
                ["java", "-Xms24m", "-Xmx192m", "-XX:ActiveProcessorCount=2", "-jar", str(local_jar),
                 "--bind-address", "127.0.0.1", "--port", str(port), "--root-dir", str(directory),
                 "--admin-api-basic-auth", credentials, "--no-request-journal"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
        except OSError as error:
            raise GuestError("The Linux guest could not launch Java for WireMock.") from error
        try:
            deadline = time.monotonic() + 35
            while time.monotonic() < deadline and self.process.poll() is None:
                try:
                    self.version = self.admin("/__admin/version", timeout=1.5)["version"]
                except (OSError, ValueError, KeyError):
                    time.sleep(0.2)
                else:
                    break
            else:
                status = self.process.poll()
                detail = f"Java exited with status {status}." if status is not None else "The loopback API did not respond."
                raise GuestError(f"WireMock did not start. {detail}")
            try:
                self.set_report(json.dumps(GOOD_REPORT, sort_keys=True).encode(), initial=True)
            except (OSError, ValueError) as error:
                raise GuestError("WireMock started but its report stub could not be installed.") from error
        except Exception:
            self.close()
            raise

    def admin(self, path, method="GET", body=None, timeout=7):
        request = urllib.request.Request(self.url + path, data=json.dumps(body).encode() if body else None,
                                         method=method, headers={"Authorization": self.auth,
                                                                 "Content-Type": "application/json"})
        with LOOPBACK_HTTP.open(request, timeout=timeout) as response:
            payload = response.read()
            return json.loads(payload) if payload else {}

    def set_report(self, report, initial=False, status=200):
        path = "/__admin/mappings"
        self.admin(path if initial else f"{path}/{self.mapping}", "POST" if initial else "PUT", {
            "id": self.mapping, "request": {"method": "GET", "urlPath": "/report"},
            "response": {"status": status, "headers": {"Content-Type": "application/json"}, "body": report.decode()},
        })

    def close(self):
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=3)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def replace(path, data):
    pending = path.with_suffix(path.suffix + ".tmp")
    pending.write_bytes(data)
    pending.replace(path)


def validate_report(body):
    try:
        report = json.loads(body)
    except (ValueError, UnicodeError) as error:
        raise GuestError("Report is not valid JSON.") from error
    if not isinstance(report, dict) or not {"version", "title", "items"}.issubset(report):
        raise GuestError("Report is missing required fields.")
    if (type(report["version"]) is not int or not isinstance(report["title"], str)
            or not isinstance(report["items"], list) or not all(isinstance(item, str) for item in report["items"])):
        raise GuestError("Report has a field with the wrong type.")
    if report["version"] < REPORT_VERSION:
        raise GuestError("Report version is older than the accepted demo version.")
    return report


def report_fixture(kind):
    report = dict(GOOD_REPORT)
    if kind == "report_missing_field":
        del report["items"]
    elif kind == "report_wrong_type":
        report["version"] = str(REPORT_VERSION)
    elif kind == "report_stale":
        report["version"] -= 1
    else:
        raise GuestError("Unknown demo report fixture.")
    return json.dumps(report, sort_keys=True).encode()


def read_heartbeat(root, role):
    path = root / "heartbeat" / f"{role}.json"
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return {"runs": 0, "polls": 0, "last_result": "Starting", "output_state": "starting"}


@contextmanager
def source_lock(root):
    # The source and supervisor use the same Linux lock for publish and quarantine.
    import fcntl
    with (root / "heartbeat" / "report.lock").open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def source_output(root, respect_hold=True):
    if respect_hold and (root / "heartbeat" / "source-held").exists():
        raise GuestError("Report publication waits for operator-approved recovery.")
    endpoint = root / "report-endpoint"
    if endpoint.is_file():
        url = endpoint.read_text()
        if not re.fullmatch(r"http://127\.0\.0\.1:\d{1,5}/report", url):
            raise GuestError("The report source must use the managed loopback endpoint.")
        try:
            with LOOPBACK_HTTP.open(url, timeout=1.2) as response:
                body = response.read(4097)
        except urllib.error.HTTPError as error:
            raise GuestError(f"Report endpoint returned HTTP {error.code}.") from error
        except OSError as error:
            raise GuestError("The WireMock report endpoint is unavailable.") from error
        if len(body) > 4096:
            raise GuestError("The mock report is larger than the managed input size.")
    else:
        if (root / "report-unavailable").exists():
            raise GuestError("Local report service is unavailable.")
        body = (root / "mock-report.json").read_bytes()
    return body.decode(), sha(body)


def upstream_file(root, upstream):
    receipt = read_heartbeat(root, upstream)
    if receipt["output_state"] != "healthy":
        raise GuestError(f"Waiting for output from {JOBS[upstream][0]}.")
    body = (root / JOBS[upstream][1]).read_bytes()
    if sha(body) != receipt["hash"]:
        raise GuestError(f"Waiting for a stable output from {JOBS[upstream][0]}.")
    return body, receipt["source_hash"]


def job_output(root, role, revision):
    if role == "sync":
        if (root / "heartbeat" / "sync-held").exists():
            raise GuestError("Intake publication waits for operator-approved recovery.")
        fixture = root / "intake-fixture.json"
        if fixture.is_file():
            body = fixture.read_bytes()
            return body.decode(), sha(body)
        body, digest = upstream_file(root, "source")
        return body.decode(), digest
    if role == "validator":
        body, digest = upstream_file(root, "sync")
        report = validate_report(body)
        text = f"{report['title']}\nReport version {report['version']}\nValidation cycle {revision}\n"
        return text, digest
    if role == "index":
        report, digest = upstream_file(root, "validator")
        entries = sorted(entry.name for entry in (root / "projects").glob("asset-*.txt"))
        text = f"# File index revision {revision}\n" + report.decode() + "\n".join(entries) + "\n"
        return text, digest
    if role == "search":
        index, digest = upstream_file(root, "index")
        matches = sum(SEARCH_QUERY in line.casefold() for line in index.decode().splitlines())
        return json.dumps({"query": SEARCH_QUERY, "matches": matches, "source_hash": digest,
                           "index_hash": sha(index), "search_cycle": revision}), digest
    return f"Demo draft\nAutosave revision {revision} at {time.time():.3f}\n", None


def worker(root, role):
    runs = polls = 0
    while True:
        polls += 1
        if role == "fixture":
            runs += 1
            payload = {"runs": runs, "polls": polls, "last_result": "Inert fixture heartbeat"}
        else:
            _, path, result = JOBS[role]
            payload = {"polls": polls, "path": f"/{path}", "output_state": "healthy", "last_result": result}
            inputs = {"source": "WireMock /report" if (root / "report-endpoint").is_file() else "Local report fixture",
                      "sync": REPORT_PATH, "validator": "/" + JOBS["sync"][1],
                      "index": "/" + JOBS["validator"][1], "search": "/" + JOBS["index"][1]}
            if role in inputs:
                payload["input_path"] = inputs[role]
            try:
                if role == "source":
                    with source_lock(root):
                        text, source_hash = source_output(root)
                        replace(root / path, text.encode())
                elif role == "sync":
                    with source_lock(root):
                        text, source_hash = job_output(root, role, runs + 1)
                        replace(root / path, text.encode())
                else:
                    text, source_hash = job_output(root, role, runs + 1)
                    replace(root / path, text.encode())
                runs += 1
                payload.update(content=text, hash=sha(text.encode()), source_hash=source_hash)
            except (GuestError, OSError, UnicodeError) as error:
                reason = str(error) if isinstance(error, GuestError) else "The demo input is unavailable."
                payload.update(output_state="blocked", reason=reason, last_result=reason)
            payload["runs"] = runs
        replace(root / "heartbeat" / f"{role}.json", json.dumps(payload).encode())
        time.sleep(0.65)


class Guest:
    def __init__(self, root, wiremock_jar=None):
        self.root = root
        self.search_lab = SearchLab()
        self.resources = LinuxLab()
        self.game = LinuxGame()
        self.children = {}
        self.incident = None
        self.report_case = None
        self.mock = None
        self.baseline = {}
        for folder in ("docs", "projects", "exports", "notes", "index", "inbox", "quarantine", "heartbeat", "reports", "search"):
            (root / folder).mkdir(parents=True, exist_ok=True)
        for directory, label in (("docs", "brief"), ("projects", "asset")):
            for number in range(1, 13):
                path = f"/{directory}/{label}-{number:02d}.txt"
                body = f"Known-good contents for {path}\n".encode()
                self.baseline[path] = body
                (root / path[1:]).write_bytes(body)
        clean = json.dumps(GOOD_REPORT, sort_keys=True).encode()
        (root / REPORT_PATH[1:]).write_bytes(clean)
        (root / "mock-report.json").write_bytes(clean)
        try:
            if wiremock_jar:
                self.mock = WireMock(root, wiremock_jar)
                (root / "report-endpoint").write_text(self.mock.url + "/report")
            for role in JOBS:
                self.children[role] = self.spawn(role)
        except (OSError, GuestError):
            self.close()
            raise

    def spawn(self, role):
        return subprocess.Popen(
            [sys.executable, "-B", __file__, "worker", role, str(self.root)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )

    def search_start(self, run_id, workers, batch, rate):
        index, _ = upstream_file(self.root, "index")
        return self.search_lab.start(run_id, index, workers, batch, rate)

    def proc_state(self, process):
        if process.poll() is not None:
            return "exited"
        try:
            status = Path(f"/proc/{process.pid}/status").read_text(encoding="ascii", errors="replace")
        except FileNotFoundError:
            return "exited"
        line = next(line for line in status.splitlines() if line.startswith("State:"))
        return "paused" if line.split()[1] in {"T", "t"} else "running"

    def jobs(self):
        snapshots = []
        for role, (name, _, _) in JOBS.items():
            process = self.children[role]
            info = read_heartbeat(self.root, role)
            snapshots.append({"name": name, "pid": process.pid, "status": self.proc_state(process), **info})
        return snapshots

    def health(self):
        return {"kernel": platform.release(), "jobs": self.jobs(),
                "simulator": "WireMock" if self.mock else "Local fixture",
                "simulator_version": self.mock.version if self.mock else None}

    def current(self, run_id):
        if self.incident is None or self.incident["run_id"] != run_id:
            raise GuestError("This incident does not own a worker in the connected Linux guest.")
        return self.incident

    def start(self, run_id):
        if self.report_case:
            raise GuestError("Finish the report exercise first.")
        if not re.fullmatch(r"[0-9a-f]{12}", run_id):
            raise GuestError("Unexpected incident reference.")
        if self.incident:
            if self.incident["run_id"] == run_id:
                return self.status(run_id)
            if not self.incident.get("receipt"):
                raise GuestError("Finish the previous guest exercise first.")
        marker = self.root / "inbox" / "workspace-addon.sample"
        if marker.exists():
            raise GuestError("The guest already has a pending fixture.")
        path = self.root / "quarantine" / f"{run_id}.sample"
        if path.exists():
            raise GuestError("A quarantine record already exists for this exercise.")
        process = self.spawn("fixture")
        try:
            marker.write_bytes(ARTIFACT)
            self.incident = {
                "run_id": run_id, "worker": process, "marker": marker, "path": path,
            }
        except Exception:
            self.stop(process)
            raise
        return self.status(run_id)

    def status(self, run_id):
        incident = self.current(run_id)
        process = incident["worker"]
        return {"pid": process.pid, "process_state": self.proc_state(process), "jobs": self.jobs()}

    def pause(self, run_id):
        incident = self.current(run_id)
        process = incident["worker"]
        if self.proc_state(process) == "exited":
            raise GuestError("The owned fixture worker already exited.")
        if self.proc_state(process) == "running":
            process.send_signal(signal.SIGSTOP)
        deadline = time.monotonic() + 1
        while self.proc_state(process) != "paused" and time.monotonic() < deadline:
            time.sleep(0.02)
        if self.proc_state(process) != "paused":
            raise GuestError("Linux did not report the owned fixture worker as stopped.")
        if "pause_jobs" not in incident:
            incident["pause_jobs"] = {job["name"]: job["runs"] for job in self.jobs()}
        return self.status(run_id)

    def quarantine(self, run_id):
        incident = self.current(run_id)
        if self.proc_state(incident["worker"]) != "paused":
            raise GuestError("Pause the owned fixture worker first.")
        marker, isolated = incident["marker"], incident["path"]
        if marker.is_file() and marker.read_bytes() == ARTIFACT and not isolated.exists():
            marker.replace(isolated)
        if marker.exists() or not isolated.is_file() or isolated.read_bytes() != ARTIFACT:
            raise GuestError("The expected inert fixture could not be moved to quarantine.")
        return {"artifact": "quarantined", "sha256": sha(isolated.read_bytes())}

    def recover(self, run_id, paths):
        incident = self.current(run_id)
        if not paths or len(paths) > 24 or len(set(paths)) != len(paths) or any(p not in self.baseline for p in paths):
            raise GuestError("Recovery is limited to seeded guest demo files.")
        existing = incident.get("receipt")
        if existing:
            if set(paths) != existing["hashes"].keys():
                raise GuestError("This incident already has a different recovery receipt.")
            return existing
        process = incident["worker"]
        isolated = incident["path"]
        if self.proc_state(process) != "paused" or not isolated.is_file() or isolated.read_bytes() != ARTIFACT:
            raise GuestError("Recovery requires the verified paused worker and the quarantined fixture.")
        jobs = self.jobs()
        progressed = sum(job["status"] == "running" and job["runs"] > incident["pause_jobs"][job["name"]] for job in jobs)
        if progressed != len(JOBS):
            raise GuestError("Wait for all approved workers to report another cycle before applying recovery.")
        for path in paths:
            replace(self.root / path[1:], self.baseline[path])
        hashes = {path: sha((self.root / path[1:]).read_bytes()) for path in paths}
        if any(hashes[path] != sha(self.baseline[path]) for path in paths):
            raise GuestError("The Linux guest could not verify every restored demo file.")
        self.stop(process)
        isolated.unlink()
        receipt = {
            "pid": process.pid, "process_state": self.proc_state(process), "artifact": "removed",
            "artifact_absent": not isolated.exists() and not incident["marker"].exists(),
            "hashes": hashes, "healthy_jobs": len(JOBS), "healthy_progress": progressed,
        }
        incident["receipt"] = receipt
        return receipt

    def finish(self, run_id):
        incident = self.current(run_id)
        self.stop(incident["worker"])
        marker = incident["marker"]
        if marker.is_file() and marker.read_bytes() == ARTIFACT and not incident["path"].exists():
            marker.replace(incident["path"])
        self.incident = None
        return {}

    def report_start(self, run_id, kind, input_path=REPORT_PATH):
        if self.incident or self.report_case or not re.fullmatch(r"[0-9a-f]{12}", run_id):
            raise GuestError("Finish the previous guest exercise first.")
        if input_path not in REPORT_INPUTS:
            raise GuestError("Use a managed report input path.")
        with source_lock(self.root):
            source_backup = (self.root / REPORT_PATH[1:]).read_bytes()
            clean = validate_report(source_backup)
            targets = {}
            outage = kind == "report_outage"
            if outage:
                self.publish(source_backup, status=503)
            elif kind == "report_normal":
                self.publish(json.dumps({**clean, "version": clean["version"] + 1}, sort_keys=True).encode())
            else:
                fixtures = ({REPORT_PATH: "report_missing_field", INTAKE_PATH: "report_wrong_type"}
                            if kind == "report_integrity" else {input_path: kind})
                for relative, fault in fixtures.items():
                    path = self.root / relative[1:]
                    producer = REPORT_INPUTS[relative]
                    backup = path.read_bytes()
                    validate_report(backup)
                    fixture = report_fixture(fault)
                    targets[relative] = {
                        "path": path, "producer": producer, "backup": backup, "fixture": fixture,
                        "held": self.root / "heartbeat" / f"{producer}-held",
                        "isolated": self.root / "quarantine" / f"{run_id}-{producer}.json",
                    }
                for target in targets.values():
                    if target["producer"] == "source":
                        self.publish(target["fixture"])
                    else:
                        replace(self.root / "intake-fixture.json", target["fixture"])
            self.report_case = {"id": run_id, "source_backup": source_backup, "input_path": input_path,
                                "targets": targets, "outage": outage}
        return {"targets": {relative: {"backup_hash": sha(item["backup"]), "fixture_hash": sha(item["fixture"]),
                                       "backup_content": item["backup"].decode(), "fixture_content": item["fixture"].decode()}
                            for relative, item in targets.items()},
                "simulator": "WireMock" if self.mock else "Local fixture",
                "simulator_version": self.mock.version if self.mock else None}

    def publish(self, body, status=200):
        if self.mock:
            self.mock.set_report(body, status=status)
        elif status != 200:
            (self.root / "report-unavailable").touch()
        else:
            replace(self.root / "mock-report.json", body)
            (self.root / "report-unavailable").unlink(missing_ok=True)

    def current_report(self, run_id):
        if not self.report_case or self.report_case["id"] != run_id:
            raise GuestError("The guest does not have this report exercise.")
        return self.report_case

    def report_inspect(self, run_id, path=None):
        report = self.current_report(run_id)
        path = path or report["input_path"]
        if path not in REPORT_INPUTS:
            raise GuestError("Inspect a managed input from the observed report pipeline.")
        source = self.root / path[1:]
        target = report["targets"].get(path)
        if not source.exists() and target and target["isolated"].exists():
            source = target["isolated"]
        body = source.read_bytes()
        try:
            validate_report(body)
        except GuestError as error:
            return {"path": path, "hash": sha(body), "valid": False, "reason": str(error),
                    "dependent_jobs": list(REPORT_OUTPUTS)}
        return {"path": path, "hash": sha(body), "valid": True, "reason": "Report passed validation."}

    def report_probe(self, run_id):
        self.current_report(run_id)
        try:
            source_output(self.root, respect_hold=False)
        except GuestError as error:
            return {"available": False, "reason": str(error)}
        return {"available": True, "reason": "Report service returned a response."}

    def report_quarantine(self, run_id, path, digest):
        report = self.current_report(run_id)
        target = report["targets"].get(path)
        if not target:
            raise GuestError("The file is not an owned faulty input.")
        with source_lock(self.root):
            inspected = self.report_inspect(run_id, path)
            if inspected["valid"] or inspected["hash"] != digest or digest != sha(target["fixture"]):
                raise GuestError("The validated input evidence does not match the owned invalid fixture.")
            target["held"].touch()
            if target["path"].exists() and not target["isolated"].exists():
                target["path"].replace(target["isolated"])
            if target["path"].exists() or sha(target["isolated"].read_bytes()) != digest:
                raise GuestError("The invalid report could not be isolated.")
        return {"path": path, "hash": digest, "quarantined": True}

    def reset_report_publisher(self, target):
        if target["producer"] == "source":
            self.publish(target["backup"])
        else:
            (self.root / "intake-fixture.json").unlink(missing_ok=True)

    def report_recover(self, run_id):
        report = self.current_report(run_id)
        targets = report["targets"]
        if not targets and not report["outage"]:
            raise GuestError("No report recovery is required.")
        expected = sha(report["source_backup"])
        if any(not item["isolated"].exists() or sha(item["isolated"].read_bytes()) != sha(item["fixture"])
               for item in targets.values()):
            raise GuestError("Quarantine the invalid input before restoring the report.")
        if "before" not in report:
            with source_lock(self.root):
                if any(item["path"].exists() and sha(item["path"].read_bytes()) != sha(item["backup"])
                       for item in targets.values()):
                    raise GuestError("A newer input arrived. Review it before restoring the report.")
                if report["outage"]:
                    self.publish(report["source_backup"])
                for item in targets.values():
                    self.reset_report_publisher(item)
                    replace(item["path"], item["backup"])
                report["before"] = {job["name"]: job["runs"] for job in self.jobs()}
                for item in targets.values():
                    item["held"].unlink(missing_ok=True)
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            jobs = self.jobs()
            outputs = [job for job in jobs if job["name"] in REPORT_OUTPUTS]
            if all(job["output_state"] == "healthy" and job["source_hash"] == expected
                   and job["runs"] >= report["before"][job["name"]] + 2 for job in outputs):
                hashes = {path: sha(item["path"].read_bytes()) for path, item in targets.items()}
                if hashes != {path: sha(item["backup"]) for path, item in targets.items()}:
                    raise GuestError("The recovered inputs changed during verification.")
                healthy = [j for j in jobs if j["status"] == "running" and j["output_state"] == "healthy"]
                if len(healthy) == len(JOBS) and all(sha((self.root / j["path"][1:]).read_bytes()) == j["hash"]
                                                     for j in healthy):
                    search = json.loads(next(j["content"] for j in outputs if j["name"] == "Search Service"))
                    if search["source_hash"] != expected or search["matches"] < 1:
                        raise GuestError("The search result does not contain a match from the recovered report.")
                    return {"hashes": hashes, "hash": expected, "service_restored": report["outage"],
                            "restored_outputs": [j["name"] for j in outputs],
                            "healthy_jobs": len(healthy), "fresh_cycles": 2,
                            "search_query": search["query"], "search_matches": search["matches"],
                            "outputs": [{key: j[key] for key in ("name", "path", "hash", "content", "runs")}
                                        for j in healthy]}
            time.sleep(0.12)
        restored = "The report endpoint was restored." if report["outage"] else "The clean inputs are installed."
        raise GuestError(f"{restored} Wait for two new output cycles and verify again.")

    def report_finish(self, run_id):
        report = self.current_report(run_id)
        with source_lock(self.root):
            if report["outage"] and "before" not in report:
                self.publish(report["source_backup"])
            for item in report["targets"].values():
                if "before" not in report:
                    self.reset_report_publisher(item)
                if item["path"].exists() and sha(item["path"].read_bytes()) == sha(item["fixture"]):
                    item["path"].replace(item["isolated"])
                if not item["path"].exists():
                    replace(item["path"], item["backup"])
                item["held"].unlink(missing_ok=True)
        self.report_case = None
        return {}

    @staticmethod
    def stop(process):
        if process.poll() is None:
            process.kill()
        process.wait(timeout=5)

    def close(self):
        try:
            try:
                if self.game.owner:
                    self.game.stop(self.game.owner)
                self.resources.close()
            except (OSError, LinuxError):
                pass
            self.search_lab.close()
            if self.incident:
                self.stop(self.incident["worker"])
            for child in self.children.values():
                self.stop(child)
        finally:
            if self.mock:
                self.mock.close()


def serve(wiremock_jar=None):
    if platform.system() != "Linux":
        raise SystemExit("ForkOS guest workers require a Linux kernel.")
    with tempfile.TemporaryDirectory(prefix="forkos-guest-") as directory:
        try:
            guest = Guest(Path(directory) / "workspace", wiremock_jar)
        except GuestError as error:
            print(json.dumps({"ok": False, "error": str(error)}), flush=True)
            return
        operations = {name: getattr(guest, name) for name in (
            "health", "start", "status", "pause", "quarantine", "recover", "finish",
            "report_start", "report_inspect", "report_probe", "report_quarantine", "report_recover", "report_finish",
        )}
        operations.update(search_start=guest.search_start, search_configure=guest.search_lab.configure,
                          search_observe=guest.search_lab.observe, search_stop=guest.search_lab.stop)
        encoder = EncodingLab()
        operations.update(linux_encode_start=encoder.start, linux_encode_configure=encoder.configure,
                          linux_encode_observe=encoder.observe, linux_encode_stop=encoder.stop)
        lab = guest.resources
        operations.update(linux_game_status=guest.game.readiness,
                          linux_game_start=guest.game.start, linux_game_observe=guest.game.observe,
                          linux_game_configure=guest.game.configure, linux_game_stop=guest.game.stop)
        operations.update(linux_discover=lambda: lab.discover({
            child.pid: JOBS[role][0] for role, child in guest.children.items() if child.poll() is None
        }), linux_inspect=lab.inspect, linux_start=lab.start, linux_observe=lab.observe,
            linux_configure=lab.configure, linux_stop=lab.stop)
        try:
            print(json.dumps({"ok": True, **guest.health()}), flush=True)
            for line in sys.stdin:
                try:
                    message = json.loads(line)
                    operation = operations[message.pop("operation")]
                    print(json.dumps({"ok": True, **operation(**message)}), flush=True)
                except (GuestError, OSError, ValueError, TypeError, KeyError) as error:
                    detail = str(error) if isinstance(error, (GuestError, LinuxError)) else "The Linux guest refused the requested operation."
                    print(json.dumps({"ok": False, "error": detail}), flush=True)
        finally:
            try:
                if encoder.owner:
                    encoder.stop(encoder.owner)
            finally:
                guest.close()


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "worker":
        root = Path(sys.argv[3]).resolve()
        if root.parent.parent != Path(tempfile.gettempdir()).resolve() or not root.parent.name.startswith("forkos-guest-"):
            raise SystemExit("The worker must use its managed guest workspace.")
        worker(root, sys.argv[2])
    else:
        arguments = sys.argv[1:]
        if arguments and (len(arguments) != 2 or arguments[0] != "--wiremock-jar"):
            raise SystemExit("Expected --wiremock-jar <standalone jar>.")
        serve(Path(arguments[1]).resolve() if arguments else None)
