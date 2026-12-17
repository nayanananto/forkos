"""Integration checks use real worker processes and the stdio MCP boundary."""

import asyncio
import os
import time

from fastapi.testclient import TestClient
import pytest

from forkos.agent import MCPConnection
from forkos.app import Settings, create_app
from forkos.harness import violations
from forkos.guidance import Documentation
from forkos.task_log import TaskLog


def wait(client, endpoint, condition, seconds=45):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        row = client.get(endpoint).json()
        if condition(row):
            return row
        time.sleep(.15)
    pytest.fail(f"Timeout at {row.get('status')}: {row.get('summary')} {row.get('latest')}")


@pytest.fixture(scope="module")
def performance(tmp_path_factory):
    wsl = os.getenv("FORKOS_TEST_WSL")
    settings = Settings(db=tmp_path_factory.mktemp("lab") / "perf.db", wsl_distro=wsl, live_interval=.3)
    with TestClient(create_app(settings), base_url="http://localhost") as client:
        if wsl:
            wait(client, "/api/live", lambda row: all(j["output_state"] == "healthy" for j in row["jobs"]))
        yield client


def test_mcp_permissions_and_rag(tmp_path):
    async def check():
        async with MCPConnection.open(tmp_path / "tools.db") as mcp:
            names = {tool["name"] for tool in mcp.model_tools({"configure_search", "browse_performance_docs"})}
            assert names == {"configure_search", "browse_performance_docs"}
            docs = await mcp.call("search_performance_runbook", query="queue throughput batch")
            assert docs["matches"] and all(hit["source"] == "performance.md" for hit in docs["matches"])
            opened = await mcp.call("start_search_lab", run_id="a", workers=2, batch=8, rate=20)
            assert opened["ok"]
            for params in ({"run_id": "another"}, {"workers": 40}, {"batch": 8192}, {"reason": ""}):
                result = await mcp.call("configure_search", **{
                    "run_id": "a", "workers": 4, "batch": 32, "reason": "Check scope.", **params})
                assert not result["ok"]
            assert (await mcp.call("observe_search", run_id="a"))["pid"] == opened["pid"]
            assert not (await mcp.call("stop_search_lab", run_id="b"))["ok"]
            assert (await mcp.call("stop_search_lab", run_id="a"))["stopped"]
    asyncio.run(check())


def test_task_verifies_fresh_outputs_and_saves_context(performance):
    client = performance
    response = client.post("/api/performance", json={"web": False, "max_mib": 65, "max_p95_ms": 500})
    assert response.status_code == 201, response.text
    endpoint = "/api/performance/" + response.json()["id"]
    assert client.post("/api/performance", json={}).status_code == 409
    result = wait(client, endpoint, lambda row: not row["active"])
    assert result["status"] == "completed", (result["summary"], result["samples"])
    assert result["calls"] == 0
    assert result["verified"] == result["samples"][-1]
    first, second = result["samples"][-2:]
    assert first["generation"] == second["generation"] > 1
    assert first["sample"]["window"] < second["sample"]["window"]
    assert first["sample"]["result_hash"] == second["sample"]["result_hash"]
    assert not first["failed"] and not second["failed"]
    assert result["context"]["trials"][-1]["outcome"] == "verified"
    assert result["context"]["guidance"][0]["source"] == "performance.md"
    assert result["context"]["baseline"]["failed"] and "memory" in result["context"]["baseline"]["failed"]
    assert result["events"][-1]["tool"] == "stop_search_lab"
    assert "browse_performance_docs" not in [e["tool"] for e in result["events"]]
    if os.getenv("FORKOS_TEST_WSL"):
        assert result["platform"] == "Linux"


def test_rejected_trials_roll_back_and_use_outcomes(performance):
    client = performance
    task = client.post("/api/performance", json={"web": False, "max_mib": 16, "max_p95_ms": 10,
                                                "max_trials": 2}).json()
    result = wait(client, "/api/performance/" + task["id"], lambda s: not s["active"])
    assert result["status"] == "needs_review"
    assert result["config"] == result["context"]["baseline"]["config"]
    assert result["verified"] is None
    a, b = result["context"]["trials"]
    assert a["config"] != b["config"] and a["failed"] and b["failed"]
    assert a["outcome"] == b["outcome"] == "rolled_back"
    assert result["context"]["current"]["generation"] > 1
    assert sum(e["kind"] == "rollback" for e in result["events"]) == 2


def test_monitor_load_switch_and_stop(performance):
    client = performance
    task = client.post("/api/performance", json={"monitor": True, "web": False, "profile": "balanced",
                                                "max_mib": 100, "max_p95_ms": 500}).json()
    url = "/api/performance/" + task["id"]
    assert client.post(url + "/load", json={"rate": 60}).status_code == 409
    healthy = wait(client, url, lambda s: s["status"] == "monitoring")
    assert healthy["active"] and not healthy["attempt"]
    assert client.post(url + "/load", json={"rate": 60}).status_code == 200
    second = wait(client, url, lambda s: s["episode"] == 2 and s["status"] in {"monitoring", "watching"})
    assert second["goal"]["rate"] == 60
    assert second["windows"] > healthy["windows"]
    assert second["attempt"] > 0 and second["input_hash"] == healthy["input_hash"]
    assert second["context"]["baseline"]["config"]["rate"] == 60
    assert client.post(url + "/stop", json={}).json()["status"] == "stopped"
    assert client.post(url + "/stop", json={}).status_code == 409
    assert not client.get(url).json()["active"]


def test_api_rejects_unavailable_modes_and_custom_commands(performance):
    assert performance.post("/api/performance", json={"mode": "live"}).status_code == 409
    for body in [{"command": "example"}, {"rate": 1200}, {"max_trials": 100}, {"web": "yes"}]:
        assert performance.post("/api/performance", json=body).status_code == 422


def test_web_lookup_unavailable_and_query_is_local(monkeypatch):
    docs = Documentation()
    seen = []

    async def failure(title):
        seen.append(title)
        raise OSError()

    monkeypatch.setattr(docs, "read", failure)
    result = asyncio.run(docs.browse("memory vmhwm private-test-value https://invalid.example/"))
    assert seen and not result["matches"] and result["unavailable"]
    assert all("private-test-value" not in key for key in seen)
    assert not asyncio.run(docs.browse("https://invalid.example/"))["matches"]


def test_interrupted_task_and_prior_memory(tmp_path):
    path = tmp_path / "history.db"
    data = {"id": "task", "active": True, "platform": "Linux",
            "outcomes": [{"outcome": "verified", "config": {"rate": 20}}]}
    TaskLog(path).save(data)
    journal = TaskLog(path)
    assert journal.get()["status"] == "interrupted" and not journal.get()["active"]
    assert journal.recall("Linux", 20)[0]["task"] == "task"
    assert not journal.recall("Linux", 60) and not journal.recall("Windows", 20)


def test_success_requires_correct_output():
    sample = dict(peak_mib=12, p95_ms=40, rps=19, queued=0, correct=19, requests=20)
    assert violations(sample, dict(max_mib=60, max_p95_ms=200, min_rps=18, rate=20)) == ["output"]
