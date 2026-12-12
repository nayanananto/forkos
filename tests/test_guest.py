"""Optional integration test with a real Linux guest."""

import os
import platform
import time

import pytest
from fastapi.testclient import TestClient

from forkos.app import Settings, create_app
from forkos.guest_worker import JOBS


def test_linux_receipts_prove_containment_and_recovery(tmp_path):
    wsl = os.getenv("FORKOS_TEST_WSL")
    native = platform.system() == "Linux"
    if not wsl and not native:
        pytest.skip("Set FORKOS_TEST_WSL to the name of a WSL2 distro with Python.")
    settings = Settings(
        db=tmp_path / "guest.sqlite3", wsl_distro=wsl, guest_local=native and not wsl,
        scripted_delay=0.3, live_interval=0.3,
    )
    with TestClient(create_app(settings), base_url="http://localhost") as client:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            workspace = client.get("/api/live").json()
            if all(job.get("pid") and job["runs"] for job in workspace["jobs"]):
                break
            time.sleep(0.15)
        assert workspace["guest"]["online"]
        assert workspace["guest"]["kernel"]
        assert len({job["pid"] for job in workspace["jobs"]}) == len(JOBS)
        result = client.post("/api/live/inject", json={
            "kind": "missing", "target": "projects", "intensity": 8, "mode": "demo",
        })
        assert result.status_code == 201, result.text
        run_id = result.json()["id"]
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            run = client.get(f"/api/runs/{run_id}").json()
            if run["status"] not in {"queued", "investigating"}:
                break
            time.sleep(0.2)
        assert run["status"] == "waiting_approval", run["summary"]
        assert run["control"]["environment"] == "linux"
        assert run["control"]["process_state"] == "paused"
        assert run["control"]["artifact"] == "quarantined"
        assert run["control"]["blocked_writes"] >= 1
        result = client.post(f"/api/runs/{run_id}/apply", json={"recovery_id": run["recovery"]["id"]})
        assert result.status_code == 200, result.text
        completed = result.json()
        proof = completed["control"]
        assert proof["process_state"] == "exited"
        assert proof["artifact"] == "removed"
        assert proof["healthy_progress"] == proof["healthy_jobs"] == len(JOBS)
        assert proof["restored_files"] >= 2 and proof["verified"]
        assert completed["quarantine"][0]["removed"]
        assert any(item["status"] == "removed" and item["path"] == "/inbox/workspace-addon.sample"
                   for item in completed["files"])
        assert any(item["title"] == "Linux fixture removed" for item in completed["timeline"])
