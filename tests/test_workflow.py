import asyncio
import time

import pytest
from fastapi.testclient import TestClient

from forkos.agent import MCPConnection
from forkos.app import Settings, create_app
from forkos.replay import NOTES_PATH


@pytest.fixture(scope="module")
def console(tmp_path_factory):
    db = tmp_path_factory.mktemp("forkos") / "sessions.sqlite3"
    with TestClient(create_app(Settings(db=db, scripted_delay=0, live_interval=0.08)), base_url="http://localhost") as client:
        yield client


def run(client, case, seed=51):
    start = client.post("/api/runs", json={"case": case, "mode": "demo", "seed": seed})
    assert start.status_code == 201, start.text
    return wait_for_case(client, start.json()["id"])


def wait_for_case(client, run_id):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        snapshot = client.get(f"/api/runs/{run_id}").json()
        if snapshot["status"] not in {"queued", "investigating"}:
            return snapshot
        time.sleep(0.025)
    pytest.fail("Incident did not reach a terminal or approval state")


def test_same_initial_alert_yields_different_evidence_based_actions(console):
    normal = run(console, "sync")
    assert normal["outcome"] == "normal"
    assert normal["stats"]["paused_processes"] == 0
    assert normal["recovery"] is None
    case = run(console, "incident")
    assert case["status"] == "waiting_approval"
    assert case["stats"]["paused_processes"] == 1
    assert case["stats"]["healthy_processes"] == 2
    assert case["stats"]["blocked_writes"] == 2
    assert case["quarantine"][0]["blocked"] is True
    assert case["quarantine"][0]["verdict"] == "simulated_indicator_match"
    assert case["recovery"]["state"] == "staged"
    assert len(case["recovery"]["changes"]) == 20
    for snapshot in (normal, case):
        assert any(item["title"] == "20 files changed" for item in snapshot["timeline"])
        assert any(item["tool"] == "search_runbook" and item["data"]["result"]["matches"]
                   for item in snapshot["timeline"])


def test_apply_verifies_recovered_hashes_and_preserves_new_user_work(console):
    staged = run(console, "incident", seed=17)
    old = {item["path"]: item for item in staged["files"]}
    recovery = staged["recovery"]
    url = f'/api/runs/{staged["id"]}/apply'
    assert console.post(url, json={"recovery_id": "wrong"}).status_code == 409
    applied = console.post(url, json={"recovery_id": recovery["id"]})
    assert applied.status_code == 200, applied.text
    view = applied.json()
    assert view["outcome"] == "recovered"
    assert view["recovery"]["verified"] is True
    assert view["stats"]["affected_files"] == 0
    assert view["stats"]["restored_files"] == 20
    current = {item["path"]: item for item in view["files"]}
    assert current[NOTES_PATH]["hash"] == old[NOTES_PATH]["hash"]
    assert current[NOTES_PATH]["status"] == "updated"
    assert all(current[item["path"]]["hash"] == item["after_hash"] for item in recovery["changes"])
    exported = console.get(f'/api/runs/{staged["id"]}/export')
    assert exported.headers["Content-Disposition"].startswith("attachment;")
    assert any(item["title"] == "Recovery applied and verified" for item in exported.json()["timeline"])
    assert console.post(url, json={"recovery_id": recovery["id"]}).json() == view


def test_incomplete_attribution_goes_to_review(console):
    case = run(console, "ambiguous")
    assert case["status"] == "needs_review"
    assert case["outcome"] == "review"
    assert case["stats"]["paused_processes"] == 0
    assert all(item["last_process"] is None for item in case["files"] if item["path"].startswith(("/docs/", "/projects/")))
    assert console.post("/api/runs", json={"case": "sync", "mode": "live"}).status_code == 409


def test_finished_incidents_save_one_text_report(tmp_path):
    logs = tmp_path / "reports"
    settings = Settings(db=tmp_path / "sessions.sqlite3", scripted_delay=0, incident_log_dir=logs)
    with TestClient(create_app(settings), base_url="http://localhost") as client:
        case = run(client, "incident")
        report = logs / f"forkos-{case['id']}.txt"
        assert case["status"] == "waiting_approval"
        assert not report.exists()
        url = f"/api/runs/{case['id']}/apply"
        approval = {"recovery_id": case["recovery"]["id"]}
        response = client.post(url, json=approval)
        assert response.status_code == 200, response.text
        text = report.read_text(encoding="utf-8")
        steps = [
            "Alert — 20 files changed", "Tool result — search runbook", "Agent's reason:",
            "Operator approved recovery", "Recovery applied and verified", "Verified recovery",
        ]
        positions = [text.index(step) for step in steps]
        assert positions == sorted(positions)
        assert "Outcome: Recovered" in text
        assert f"Preserved edit: {NOTES_PATH}" in text
        assert "Restored file:" in text
        assert client.post(url, json=approval).status_code == 200
        assert report.read_text(encoding="utf-8") == text

        for scenario, expected in (("sync", "Normal"), ("ambiguous", "Review")):
            finished = run(client, scenario)
            other = (logs / f"forkos-{finished['id']}.txt").read_text(encoding="utf-8")
            assert f"Outcome: {expected}" in other
            assert "Operator approved recovery" not in other
        assert len(list(logs.iterdir())) == 3


def test_mcp_tools_enforce_scope_and_hide_host_controls(tmp_path):
    async def check():
        async with MCPConnection.open(tmp_path / "scope.sqlite3") as mcp:
            opened = await mcp.call("start_run", case="sync", seed=42, mode="demo", model="test")
            run_id = opened["view"]["id"]
            tools = {tool["name"]: tool["parameters"] for tool in mcp.model_tools()}
            assert "approve_recovery" not in tools
            assert "run_id" not in tools["pause_process"]["properties"]
            events = await mcp.agent_tool(run_id, "observe_events", {})
            event = next(item for item in events["evidence"] if item["kind"] == "attributed_writes")
            rejected = await mcp.agent_tool(run_id, "pause_process", {
                "process_id": event["process_id"], "evidence_id": event["id"], "rationale": "Test the protected-scope gate.",
            })
            assert rejected["ok"] is False
            assert (await mcp.call("get_run", run_id=run_id))["view"]["stats"]["paused_processes"] == 0

    asyncio.run(check())


def test_live_jobs_continue_before_incident_during_approval_and_after_recovery(console):
    initial = console.get("/api/live").json()
    time.sleep(0.45)
    observed = console.get("/api/live").json()
    assert observed["tick"] > initial["tick"]
    assert any(job["runs"] > 0 for job in observed["jobs"])
    fixture = {"kind": "missing", "target": "projects", "intensity": 7, "mode": "demo"}
    invalid = console.post("/api/live/inject", json={**fixture, "command": "ignored input"})
    assert invalid.status_code == 422
    started = console.post("/api/live/inject", json=fixture)
    assert started.status_code == 201, started.text
    case = wait_for_case(console, started.json()["id"])
    assert case["status"] == "waiting_approval", case["summary"]
    assert case["case"] == "live_missing"
    assert case["stats"]["healthy_processes"] == 3
    assert case["stats"]["blocked_writes"] > 0
    assert all(item["before_hash"] == "missing" for item in case["recovery"]["changes"])
    assert all(item["path"].startswith("/projects/") for item in case["recovery"]["changes"])
    assert console.post("/api/live/inject", json=fixture).status_code == 409
    waiting = console.get("/api/live").json()
    time.sleep(0.4)
    assert console.get("/api/live").json()["tick"] > waiting["tick"]
    applied = console.post(f'/api/runs/{case["id"]}/apply', json={"recovery_id": case["recovery"]["id"]})
    assert applied.status_code == 200, applied.text
    assert applied.json()["recovery"]["verified"]
    time.sleep(0.25)
    finished = console.get("/api/live").json()
    assert finished["active_run_id"] is None
    assert finished["last_run_id"] == case["id"]
    assert finished["tick"] > waiting["tick"]


def test_live_unattributed_profile_waits_for_observations_and_requests_review(console):
    started = console.post("/api/live/inject", json={
        "kind": "unattributed", "target": "docs", "intensity": 4, "mode": "demo",
    })
    assert started.status_code == 201, started.text
    case = wait_for_case(console, started.json()["id"])
    assert case["status"] == "needs_review", case["summary"]
    assert case["stats"]["paused_processes"] == 0
    assert case["stats"]["healthy_processes"] == 3
