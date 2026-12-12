import json
import os
import platform
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from forkos.app import Settings, create_app
from forkos.guest_worker import GOOD_REPORT, JOBS, REPORT_FIXTURES, REPORT_OUTPUTS, SEARCH_QUERY, GuestError, report_fixture, validate_report


@pytest.fixture(scope="module")
def linux_console(tmp_path_factory):
    wsl = os.getenv("FORKOS_TEST_WSL")
    native = platform.system() == "Linux"
    wiremock = os.getenv("FORKOS_TEST_WIREMOCK")
    if not wsl and not native:
        pytest.skip("Set FORKOS_TEST_WSL to a WSL2 distro with Python.")
    settings = Settings(db=tmp_path_factory.mktemp("report-guest") / "test.sqlite3", wsl_distro=wsl,
                        guest_local=native and not wsl, wiremock_jar=Path(wiremock) if wiremock else None,
                        scripted_delay=0.1, live_interval=0.2)
    with TestClient(create_app(settings), base_url="http://localhost") as console:
        yield console


def until(read, accepts, seconds=18):
    until_time = time.monotonic() + seconds
    while time.monotonic() < until_time:
        value = read()
        if accepts(value):
            return value
        time.sleep(0.15)
    pytest.fail(f"Condition timed out. Last status: {value.get('status', value.get('active_status'))}")


@pytest.mark.parametrize("kind", sorted(REPORT_FIXTURES))
def test_monitor_wakes_agent_and_file_recovery_restores_pipeline(linux_console, kind):
    guest = until(lambda: linux_console.get("/api/live").json(),
                  lambda state: state["guest"]["online"] and not state["active_run_id"]
                  and all(j["output_state"] == "healthy" for j in state["jobs"]))
    original_pids = {j["name"]: j["pid"] for j in guest["jobs"]}
    assert len(original_pids) == len(JOBS)
    expected_source = "WireMock" if os.getenv("FORKOS_TEST_WIREMOCK") else "Local fixture"
    assert guest["guest"]["simulator"] == expected_source
    result = linux_console.post("/api/live/inject", json={"kind": kind, "mode": "demo"})
    assert result.status_code == 201, result.text
    assert result.json()["status"] == "queued"
    assert not result.json()["control"]["alerted"]
    run_id = result.json()["id"]
    incident = until(lambda: linux_console.get(f"/api/runs/{run_id}").json(),
                     lambda run: run["status"] not in {"queued", "investigating"})
    assert incident["status"] == "waiting_approval", incident["summary"]
    assert incident["control"]["alerted"] and incident["control"]["fault"]
    assert incident["control"]["monitor_job"] == "Validator"
    assert incident["control"]["simulator"] == expected_source
    assert incident["control"]["artifact"] == "quarantined"
    assert incident["stats"]["paused_processes"] == 0
    order = [event["title"] for event in incident["timeline"]]
    assert order.index("Worker output stalled") < order.index("Investigating") < order.index("Invalid report quarantined")
    processes = {j["name"]: j for j in incident["processes"]}
    assert all(processes[name]["status"] == "running" and processes[name]["output_state"] == "blocked"
               for name in ("Validator", "Index Worker", "Search Service"))
    assert processes["Notes Editor"]["output_state"] == "healthy"
    recovery = linux_console.post(f"/api/runs/{run_id}/apply", json={"recovery_id": incident["recovery"]["id"]})
    assert recovery.status_code == 200, recovery.text
    verified = recovery.json()
    assert verified["control"]["verified"]
    assert verified["control"]["fresh_cycles"] == 2
    assert set(verified["control"]["restored_outputs"]) == set(REPORT_OUTPUTS)
    assert verified["control"]["search_query"] == SEARCH_QUERY
    assert verified["control"]["search_matches"] == 1
    assert verified["control"]["artifact"] == "quarantined"
    assert verified["control"]["healthy_jobs"] == len(JOBS)
    assert {j["name"]: j["pid"] for j in verified["processes"]} == original_pids
    assert any(item["path"] == "/notes/live-draft.md" for item in verified["recovery"]["preserved"])


@pytest.mark.parametrize("kind", sorted(REPORT_FIXTURES))
def test_report_presets_fail_validation_and_clean_input_passes(kind):
    with pytest.raises(GuestError):
        validate_report(report_fixture(kind))
    assert validate_report(json.dumps(GOOD_REPORT)) == GOOD_REPORT


def test_generated_reports_are_classified_by_structure():
    hypothesis = pytest.importorskip("hypothesis")
    import hypothesis.strategies as st

    report_text = st.text(alphabet='Ab09 -_\n"\\éবাংলা界🙂', max_size=50)

    @hypothesis.given(st.integers(min_value=GOOD_REPORT["version"], max_value=10_000), report_text,
                      st.lists(report_text, max_size=10))
    # CPU scheduling during WSL runs can skew the strategy-generation timing check.
    @hypothesis.settings(max_examples=30, database=None, suppress_health_check=[hypothesis.HealthCheck.too_slow])
    def check(version, title, items):
        valid = {"version": version, "title": title, "items": items}
        assert validate_report(json.dumps(valid)) == valid
        for bad in ({**valid, "version": str(version)}, {**valid, "items": {"wrong": "mapping"}},
                    {k: v for k, v in valid.items() if k != "title"}):
            with pytest.raises(GuestError):
                validate_report(json.dumps(bad))

    check()
