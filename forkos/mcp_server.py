"""Local stdio boundary for the virtual OS, runbooks and recovery."""

import argparse

from mcp.server.fastmcp import FastMCP

from .guest_bridge import GuestBridge
from .live import LiveWorkspace
from .runtime import ActionError, Runtime


def make_server(runtime):
    server = FastMCP("ForkOS Virtual Workspace", log_level="WARNING")
    live = LiveWorkspace(runtime)

    def host_action(action, *values):
        try:
            return {"ok": True, "view": action(*values)}
        except ActionError as error:
            return {"ok": False, "error": str(error)}

    @server.tool()
    def get_live() -> dict:
        """Host control. Read the always-running workspace."""
        return host_action(live.get)

    @server.tool()
    def tick_live() -> dict:
        """Host control. Dispatch one independent virtual scheduler cycle."""
        live.tick()
        runtime.flush_incident_logs()
        return {"ok": True}

    @server.tool()
    def inject_live(kind: str, target: str, intensity: int, mode: str, model: str) -> dict:
        """Host control. Inject an inert symptom fixture into the virtual workspace."""
        return host_action(live.inject, kind, target, intensity, mode, model)

    @server.tool()
    def start_run(case: str, seed: int | None, mode: str, model: str) -> dict:
        """Host control. Open an isolated synthetic workspace."""
        return host_action(runtime.create, case, seed, mode, model)

    @server.tool()
    def get_run(run_id: str) -> dict:
        """Host control. Read the public incident view."""
        return host_action(runtime.get, run_id)

    @server.tool()
    def recent_runs() -> dict:
        """Host control. List the fifteen most recent sessions."""
        return {"ok": True, "runs": runtime.recent()}

    @server.tool()
    def set_run_status(run_id: str, status: str, detail: str) -> dict:
        """Host control. Record engine status or a transport failure."""
        return host_action(runtime.status, run_id, status, detail)

    @server.tool()
    def approve_recovery(run_id: str, recovery_id: str) -> dict:
        """Host control. Apply an operator-approved fork and verify the hashes."""
        return host_action(runtime.apply, run_id, recovery_id)

    @server.tool()
    def observe_events(run_id: str) -> dict:
        """Advance one virtual observation window and return available evidence IDs and process inventory."""
        return runtime.invoke(run_id, "observe_events", {})

    @server.tool()
    def inspect_process(run_id: str, process_id: str) -> dict:
        """Read trusted identity, state and currently attributed destinations for a virtual process."""
        return runtime.invoke(run_id, "inspect_process", {"process_id": process_id})

    @server.tool()
    def search_runbook(run_id: str, query: str) -> dict:
        """Retrieve short workspace policy and incident response passages with source filenames and headings."""
        return runtime.invoke(run_id, "search_runbook", {"query": query})

    @server.tool()
    def pause_process(run_id: str, process_id: str, evidence_id: str, rationale: str) -> dict:
        """Pause a virtual process if the cited event attributes unauthorized writes to it in protected folders."""
        return runtime.invoke(run_id, "pause_process", {
            "process_id": process_id, "evidence_id": evidence_id, "rationale": rationale,
        })

    @server.tool()
    def verify_state(run_id: str) -> dict:
        """Advance one observation window and check blocked writes and still-running jobs after containment."""
        return runtime.invoke(run_id, "verify_state", {})

    @server.tool()
    def quarantine_artifact(run_id: str, process_id: str, evidence_id: str, rationale: str) -> dict:
        """Quarantine a virtual artifact using an observed launch record that links it to the paused process."""
        return runtime.invoke(run_id, "quarantine_artifact", {
            "process_id": process_id, "evidence_id": evidence_id, "rationale": rationale,
        })

    @server.tool()
    def scan_quarantine(run_id: str, quarantine_id: str) -> dict:
        """Check a quarantined fixture digest against the simulator's indicator catalogue."""
        return runtime.invoke(run_id, "scan_quarantine", {"quarantine_id": quarantine_id})

    @server.tool()
    def stage_recovery(run_id: str, process_id: str, rationale: str) -> dict:
        """Stage selected affected files against the known-good snapshot. Preserve unrelated edits for review."""
        return runtime.invoke(run_id, "stage_recovery", {"process_id": process_id, "rationale": rationale})

    @server.tool()
    def inspect_report(run_id: str) -> dict:
        """Inspect the managed report input, its validation error, digest and dependent jobs."""
        return runtime.invoke(run_id, "inspect_report", {})

    @server.tool()
    def inspect_input(run_id: str, path: str) -> dict:
        """Read validation, the digest and evidence ID for a specific observed pipeline input."""
        return runtime.invoke(run_id, "inspect_input", {"path": path})

    @server.tool()
    def probe_report_service(run_id: str) -> dict:
        """Check availability of the owned report endpoint and record the result as evidence."""
        return runtime.invoke(run_id, "probe_report_service", {})

    @server.tool()
    def stage_service_recovery(run_id: str, evidence_id: str, rationale: str) -> dict:
        """Stage approved recovery of the managed report endpoint using availability evidence."""
        return runtime.invoke(run_id, "stage_service_recovery", {"evidence_id": evidence_id, "rationale": rationale})

    @server.tool()
    def quarantine_report(run_id: str, evidence_id: str, rationale: str) -> dict:
        """Isolate the managed bad report using the evidence ID from the latest failed validation."""
        return runtime.invoke(run_id, "quarantine_report", {"evidence_id": evidence_id, "rationale": rationale})

    @server.tool()
    def stage_report_recovery(run_id: str, rationale: str) -> dict:
        """Prepare clean report recovery and verification of the downstream pipeline through search."""
        return runtime.invoke(run_id, "stage_report_recovery", {"rationale": rationale})

    @server.tool()
    def close_case(run_id: str, disposition: str, evidence_id: str, rationale: str) -> dict:
        """Finish with normal, approval (a staged fork), or review (missing evidence)."""
        return runtime.invoke(run_id, "close_case", {
            "disposition": disposition, "evidence_id": evidence_id, "rationale": rationale,
        })

    return server


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", required=True)
    parser.add_argument("--incident-log-dir")
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--wsl-distro")
    target.add_argument("--guest-local", action="store_true")
    parser.add_argument("--wiremock-jar")
    options = parser.parse_args()
    if options.wiremock_jar and not (options.wsl_distro or options.guest_local):
        parser.error("--wiremock-jar requires a Linux guest.")
    guest = (GuestBridge(options.wsl_distro, options.guest_local, options.wiremock_jar)
             if options.wsl_distro or options.guest_local else None)
    try:
        make_server(Runtime(options.db, guest, options.incident_log_dir)).run(transport="stdio")
    finally:
        if guest:
            guest.close()


if __name__ == "__main__":
    main()
