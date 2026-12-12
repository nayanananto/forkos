import json
import os
import platform
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from forkos.app import Settings, create_app
from forkos.guest_worker import (
    GOOD_REPORT, INTAKE_PATH, JOBS, REPORT_FIXTURES, REPORT_INPUTS, REPORT_OUTPUTS, REPORT_PATH, SEARCH_QUERY, GuestError,
    report_fixture, validate_report,
)
from forkos.live import BLIND_DECK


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


def test_blind_deck_checks_both_inputs_and_scores_every_card(linux_console):
    revealed = set()
    for _ in BLIND_DECK:
        live = until(lambda: linux_console.get("/api/live").json(),
                     lambda data: data["guest"]["online"] and not data["active_run_id"]
                     and all(job["output_state"] == "healthy" for job in data["jobs"]))
        notes_before = next(job["runs"] for job in live["jobs"] if job["name"] == "Notes Editor")
        request = linux_console.post("/api/live/inject", json={"kind": "report_blind", "mode": "demo"})
        assert request.status_code == 201, request.text
        opened = request.json()
        assert opened["case"] == "live_report_blind"
        assert "resolved_case" not in opened and opened["blind"] == {"ready": False}
        assert opened["control"]["input_path"] is None
        assert all(item["status"] == "baseline" for item in opened["files"] if item["path"] in REPORT_INPUTS)

        endpoint = f"/api/runs/{opened['id']}"
        staged = until(lambda: linux_console.get(endpoint).json(),
                       lambda data: data["status"] not in {"queued", "investigating"})
        assert staged["status"] in {"completed", "waiting_approval"}, staged["summary"]
        tools = [entry for entry in staged["timeline"] if entry["kind"] == "tool"]
        assert not any(entry["tool"] == "inspect_report" for entry in tools)
        assert {entry["data"]["arguments"]["path"] for entry in tools if entry["tool"] == "inspect_input"} == REPORT_INPUTS.keys()
        first_observation = next(entry["data"]["result"] for entry in tools if entry["tool"] == "observe_events")
        assert not {"case", "resolved_case", "expected_path", "seed"}.intersection(first_observation)
        if staged["status"] == "waiting_approval":
            assert "resolved_case" not in staged and staged["blind"] == {"ready": True}
            recovery = linux_console.post(f"{endpoint}/apply", json={"recovery_id": staged["recovery"]["id"]})
            assert recovery.status_code == 200, recovery.text
            final = recovery.json()
            expected = set(final["blind"]["expected_paths"])
            assert {entry["path"] for entry in final["quarantine"]} == expected
            assert {entry["path"] for entry in final["recovery"]["changes"]} == expected
            assert final["control"]["search_matches"] == 1
            assert final["control"]["fresh_cycles"] == 2
            assert any(item["path"] == "/notes/live-draft.md" for item in final["recovery"]["preserved"])
            if final["resolved_case"] == "live_report_outage":
                probe = next(entry["data"]["result"] for entry in tools if entry["tool"] == "probe_report_service")
                assert not probe["available"]
                if os.getenv("FORKOS_TEST_WIREMOCK"):
                    assert "HTTP 503" in probe["reason"]
                assert not any(entry["tool"] == "quarantine_report" for entry in tools)
                assert final["control"]["service_restored"] and final["recovery"]["service"] == "/report"
                assert expected == set()
            if final["resolved_case"] == "live_report_integrity":
                assert len({entry["sha256"] for entry in final["quarantine"]}) == 2
        else:
            final, expected = staged, set()
            assert final["outcome"] == "normal" and not final["quarantine"] and final["recovery"] is None
            assert not any(entry["tool"] == "quarantine_report" for entry in tools)
        assert final["blind"]["passed"] is True
        assert next(job["runs"] for job in final["processes"] if job["name"] == "Notes Editor") > notes_before
        revealed.add((final["resolved_case"].removeprefix("live_"), frozenset(expected)))

    assert revealed == {
        ("report_normal", frozenset()), ("report_outage", frozenset()),
        ("report_missing_field", frozenset({REPORT_PATH})), ("report_stale", frozenset({REPORT_PATH})),
        ("report_wrong_type", frozenset({INTAKE_PATH})), ("report_integrity", frozenset({REPORT_PATH, INTAKE_PATH})),
    }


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
