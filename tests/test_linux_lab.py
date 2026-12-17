import os
import time

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from forkos.app import Settings, create_app
from forkos.harness import LinuxRequest, violations
from forkos.linux_lab import LinuxLab, LinuxError, diagnoses, selected


def test_telemetry_is_not_an_unsupported_gpu_claim():
    m = dict(pressure=dict(memory=0, io=None, cpu=0), scope=True, throttles=0,
             hot_thread=96, cpu=97, major_faults=0, state="R", gpu=None)
    assert len(diagnoses(m)) == 1 and "thread" in diagnoses(m)[0]
    m.update(pressure=dict(memory=8, io=15, cpu=22), throttles=8)
    hints = " ".join(diagnoses(m))
    assert all(word in hints for word in ("quota", "memory", "I/O"))
    assert "GPU" not in hints


def test_linux_rejects_unsafe_targets_and_incomplete_goals():
    with pytest.raises(ValidationError):
        LinuxRequest(workload="linux", target="python -c example")
    with pytest.raises(LinuxError):
        selected("../123")
    with pytest.raises(LinuxError):
        LinuxLab().stop("unowned")
    goal = dict(min_read=2, max_cpu=75, max_mib=128)
    assert violations(dict(read_mib_s=None, cpu=95, peak_mib=152), goal) == ["cpu", "memory", "input"]
    assert violations(dict(read_mib_s=2, cpu=75, peak_mib=128), goal) == []


@pytest.mark.skipif(not os.getenv("FORKOS_TEST_WSL"), reason="requires the WSL integration environment")
def test_wsl_discovery_monitor_and_scope_guard(tmp_path):
    app = create_app(Settings(db=tmp_path / "test.sqlite3", wsl_distro=os.environ["FORKOS_TEST_WSL"]))
    with TestClient(app, base_url="http://localhost") as client:
        apps = client.get("/api/linux/apps").json()
        worker = next(p for p in apps["apps"] if p["name"] == "Index Worker")
        path = "/api/linux/apps/" + worker["key"]
        assert client.get(path).json()["sample"] is None
        time.sleep(.8)
        assert client.get(path).json()["sample"]["cores"]
        assert client.get(path + "9").status_code == 409
        body = dict(workload="linux", target=worker["key"], web=False, monitor=True)
        assert client.post("/api/performance", json=body).status_code == 409
        for target in ("gzip", "sha256sum"):
            body.update(target=target, monitor=target=="gzip")
            start = client.post("/api/performance", json=body)
            assert start.status_code == 201, start.text
            url = "/api/performance/" + start.json()["id"]
            for _ in range(80):
                state = client.get(url).json()
                if not state["active"] or state["status"] == "monitoring":
                    break
                time.sleep(.5)
            assert state["status"] in ("monitoring", "completed"), state["summary"]
            assert state["passes"] == 2 and state["verified"]
            assert all(r["pid"] == state["pid"] for r in state["samples"])
            if state["attempt"]:
                assert state["config"]["quota"] <= 75
                assert state["context"]["guidance"][0]["source"] == "linux.md"
            if state["active"]:
                assert client.post(url + "/stop", json={}).json()["status"] == "stopped"
            assert all(p["pid"] != state["pid"] for p in client.get("/api/linux/apps").json()["apps"])
