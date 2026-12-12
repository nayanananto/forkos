"""Linux guest supervisor for owned demo processes and inert fixture records."""

import hashlib
import json
import os
import platform
import re
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path


JOBS = {
    "sync": ("Snapshot Sync", "exports/live-report.txt", "Copied the current report"),
    "notes": ("Notes Editor", "notes/live-draft.md", "Saved a draft revision"),
    "index": ("Index Worker", "index/workspace-index.txt", "Indexed the project filenames"),
}
ARTIFACT = b"FORKOS_DEMO_INDICATOR_V1: inert text for the fixture scanner"


class GuestError(ValueError):
    pass


def sha(data):
    return hashlib.sha256(data).hexdigest()


def replace(path, data):
    pending = path.with_suffix(path.suffix + ".tmp")
    pending.write_bytes(data)
    pending.replace(path)


def worker(root, role):
    tick = 0
    while True:
        tick += 1
        if role == "fixture":
            path = None
            result = "Inert fixture heartbeat"
        else:
            _, path, result = JOBS[role]
            if role == "sync":
                text = (root / "seed-report.txt").read_text(encoding="utf-8") + f"Sync cycle {tick}\n"
            elif role == "notes":
                text = f"Demo draft\nAutosave revision {tick} at {time.time():.3f}\n"
            else:
                entries = sorted(entry.name for entry in (root / "projects").glob("asset-*.txt"))
                text = f"# File index revision {tick}\n" + "\n".join(entries) + "\n"
            replace(root / path, text.encode())
        payload = {"runs": tick, "last_result": result, "path": f"/{path}" if path else None}
        if path:
            payload["content"] = text
            payload["hash"] = sha(text.encode())
        replace(root / "heartbeat" / f"{role}.json", json.dumps(payload).encode())
        time.sleep(0.7 if role == "fixture" else 1.05)


class Guest:
    def __init__(self, root):
        self.root = root
        self.children = {}
        self.incident = None
        self.baseline = {}
        for folder in ("docs", "projects", "exports", "notes", "index", "inbox", "quarantine", "heartbeat"):
            (root / folder).mkdir(parents=True, exist_ok=True)
        for directory, label in (("docs", "brief"), ("projects", "asset")):
            for number in range(1, 13):
                path = f"/{directory}/{label}-{number:02d}.txt"
                body = f"Known-good contents for {path}\n".encode()
                self.baseline[path] = body
                (root / path[1:]).write_bytes(body)
        (root / "seed-report.txt").write_text("Daily workspace report\n", encoding="utf-8")
        try:
            for role in JOBS:
                self.children[role] = self.spawn(role)
        except OSError:
            self.close()
            raise

    def spawn(self, role):
        return subprocess.Popen(
            [sys.executable, "-B", __file__, "worker", role, str(self.root)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )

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
            heartbeat = self.root / "heartbeat" / f"{role}.json"
            info = json.loads(heartbeat.read_text()) if heartbeat.is_file() else {"runs": 0, "last_result": "Starting"}
            snapshots.append({"name": name, "pid": process.pid, "status": self.proc_state(process), **info})
        return snapshots

    def health(self):
        return {"kernel": platform.release(), "jobs": self.jobs()}

    def current(self, run_id):
        if self.incident is None or self.incident["run_id"] != run_id:
            raise GuestError("This incident does not own a worker in the connected Linux guest.")
        return self.incident

    def start(self, run_id):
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
            raise GuestError("Wait for the three approved workers to report another cycle before applying recovery.")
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

    @staticmethod
    def stop(process):
        if process.poll() is None:
            process.kill()
        process.wait(timeout=5)

    def close(self):
        if self.incident:
            self.stop(self.incident["worker"])
        for child in self.children.values():
            self.stop(child)


def serve():
    if platform.system() != "Linux":
        raise SystemExit("ForkOS guest workers require a Linux kernel.")
    with tempfile.TemporaryDirectory(prefix="forkos-guest-") as directory:
        guest = Guest(Path(directory) / "workspace")
        operations = {name: getattr(guest, name) for name in ("health", "start", "status", "pause", "quarantine", "recover", "finish")}
        try:
            print(json.dumps({"ok": True, **guest.health()}), flush=True)
            for line in sys.stdin:
                try:
                    message = json.loads(line)
                    operation = operations[message.pop("operation")]
                    print(json.dumps({"ok": True, **operation(**message)}), flush=True)
                except (GuestError, OSError, ValueError, TypeError, KeyError) as error:
                    detail = str(error) if isinstance(error, GuestError) else "The Linux guest refused the requested operation."
                    print(json.dumps({"ok": False, "error": detail}), flush=True)
        finally:
            guest.close()


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "worker":
        root = Path(sys.argv[3]).resolve()
        if root.parent.parent != Path(tempfile.gettempdir()).resolve() or not root.parent.name.startswith("forkos-guest-"):
            raise SystemExit("The worker must use its managed guest workspace.")
        worker(root, sys.argv[2])
    else:
        serve()
