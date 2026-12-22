"""Local stdio boundary for the virtual OS, runbooks and recovery."""

import argparse
from typing import Literal

from mcp.server.fastmcp import FastMCP

from .guest_bridge import GuestBridge
from .game_lab import GameLab
from .guidance import Documentation
from .live import LiveWorkspace
from .runtime import ActionError, Runtime
from .search_lab import BATCHES, RATES, SAMPLE, WORKERS, SearchLab


def make_server(runtime):
    server = FastMCP("ForkOS Virtual Workspace", log_level="WARNING")
    live = LiveWorkspace(runtime)
    docs = Documentation()
    replica = None if runtime.guest else SearchLab()
    game = GameLab()

    def linux(action, **params):
        if not runtime.guest:
            return {"ok": False, "error": "Start ForkOS with --guest-local or --wsl-distro Ubuntu."}
        try:
            return runtime.guest.call("linux_" + action, **params)
        except (ValueError, OSError) as error:
            return {"ok": False, "error": str(error)}

    @server.tool()
    def start_encoding(run_id: str, max_cpu: int, max_crf: int = 24) -> dict:
        """Start a video benchmark against the fixed local source."""
        return linux("encode_start", run_id=run_id, max_cpu=max_cpu, max_crf=max_crf)

    @server.tool()
    def observe_encoding(run_id: str, index: int, seconds: int,
                         stress: Literal["none", "resident", "io"] = "none") -> dict:
        """Start or poll one clip and measure CPU, RAM, speed and SSIM."""
        return linux("encode_observe", run_id=run_id, index=index, seconds=seconds, stress=stress)

    @server.tool()
    def configure_encoding(run_id: str, preset: Literal["medium", "fast", "faster", "veryfast", "superfast", "ultrafast"],
                           threads: int, crf: int, cpu: int, weight: Literal[100, 200, 300], reason: str) -> dict:
        """Set x264 options and Linux CPU percentage and weight for the next clip."""
        return linux("encode_configure", run_id=run_id, preset=preset, threads=threads, crf=crf, cpu=cpu, weight=weight)

    @server.tool()
    def stop_encoding(run_id: str) -> dict:
        """Release the owned FFmpeg benchmark."""
        return linux("encode_stop", run_id=run_id)

    @server.tool()
    def search_encoding_runbook(query: str) -> dict:
        """Retrieve local FFmpeg tuning guidance."""
        return {"ok": True, **runtime.search_runbook(None, query[:240], performance=True, encoding=True)}

    @server.tool()
    def discover_linux_apps() -> dict:
        """List same-user Linux processes, opt-in scopes and supported controls."""
        return linux("discover")

    @server.tool()
    def diagnose_linux_app(key: str) -> dict:
        """Read-only process inspection. Compare two observations using the process start identity."""
        return linux("inspect", key=key)

    @server.tool()
    def start_linux_lab(run_id: str, target: str, max_cpu: int, max_mib: int) -> dict:
        """Host control. Open a managed Linux workload or attach to a dedicated opt-in scope."""
        return linux("start", run_id=run_id, target=target, max_cpu=max_cpu, max_mib=max_mib)

    @server.tool()
    def observe_linux(run_id: str) -> dict:
        """Measure CPU, pressure, memory, progress and bottleneck indicators for the original scope."""
        return linux("observe", run_id=run_id)

    @server.tool()
    def configure_linux(run_id: str, quota: int, weight: int, high: int, io_weight: int, reason: str) -> dict:
        """Set Linux scope quota in CPU percent, CPU weight, memory.high in MiB (0 leaves it unlimited)
        and IO weight within the allowed ranges. Give a concise evidence-based reason."""
        if not reason.strip() or len(reason) > 400:
            return {"ok": False, "error": "A brief reason is required."}
        return linux("configure", run_id=run_id, quota=quota, weight=weight, high=high, io_weight=io_weight)

    @server.tool()
    def stop_linux_lab(run_id: str) -> dict:
        """Stop a lab demo or restore defaults on the selected opt-in scope."""
        return linux("stop", run_id=run_id)

    @server.tool()
    def search_linux_runbook(query: str) -> dict:
        """Read Linux resource guidance from the local index."""
        return {"ok": True, **runtime.search_runbook(None, query[:240], performance=True, linux=True)}

    @server.tool()
    def linux_game_status() -> dict:
        """Check the Linux engine, assets and guest environment without launching anything."""
        return linux("game_status")

    @server.tool()
    def start_linux_game(run_id: str, profile: str, min_fps: int, max_cpu: int, max_mib: int) -> dict:
        """Host control. Start TPS in an isolated Linux user scope."""
        return linux("game_start", run_id=run_id, profile=profile, min_fps=min_fps, max_cpu=max_cpu, max_mib=max_mib)

    @server.tool()
    def observe_linux_game(run_id: str) -> dict:
        """Read rendered frames and corresponding cgroup measurements for this PID."""
        return linux("game_observe", run_id=run_id)

    @server.tool()
    def configure_linux_game(run_id: str, scale: int, aa: int, shadows: bool, cap: int, cpu_limit: int,
                             weight: int, high: int, reason: str) -> dict:
        """Set TPS graphics and Linux limits together. scale is a percentage, aa=0/1/2 means off/2x/4x.
        cap is FPS. cpu_limit is percent of total CPU, weight is CPU weight, high is MemoryHigh MiB.
        Zero for cpu_limit or high removes that limit. Give a short reason citing measurements."""
        if not reason.strip() or len(reason) > 400:
            return {"ok": False, "error": "A brief reason is required."}
        return linux("game_configure", run_id=run_id, scale=scale, aa=aa, shadows=shadows, cap=cap,
                     cpu_limit=cpu_limit, weight=weight, high=high)

    @server.tool()
    def stop_linux_game(run_id: str) -> dict:
        """Close only the game owned by this task, releasing its transient Linux limits."""
        return linux("game_stop", run_id=run_id)

    def game_action(operation, *args):
        try:
            return {"ok": True, **operation(*args)}
        except (ValueError, OSError) as error:
            return {"ok": False, "error": str(error)}

    @server.tool()
    def start_game(run_id: str, profile: str, min_fps: int, max_cpu: int, max_mib: int) -> dict:
        """Host control. Launch the local Godot TPS level."""
        return game_action(game.start, run_id, profile, min_fps, max_cpu, max_mib)

    @server.tool()
    def observe_game(run_id: str) -> dict:
        """Read frame rate, normalized process CPU and sampled peak RAM for this generation."""
        return game_action(game.observe, run_id)

    @server.tool()
    def configure_game(run_id: str, scale: int, shadows: bool, aa: int, cap: int, reason: str) -> dict:
        """Change Godot graphics live. Scale is 50, 60, 75, 85 or 100 percent. Shadows is boolean.
        MSAA index aa is 0 for off, 1 for 2x, 2 for 4x. Cap is 10 to 120 FPS. Explain briefly."""
        if not reason.strip() or len(reason) > 400:
            return {"ok": False, "error": "Include a short reason."}
        return game_action(game.configure, run_id, scale, aa, shadows, cap)

    @server.tool()
    def stop_game(run_id: str) -> dict:
        """Host control. Stop the game launched for this task."""
        return game_action(game.stop, run_id)

    @server.tool()
    def search_game_runbook(query: str) -> dict:
        """Find guidance for the Godot TPS workload."""
        return {"ok": True, **runtime.search_runbook(None, query[:240], performance=True, game=True)}

    def search_action(operation, run_id, **args):
        try:
            if runtime.guest:
                return runtime.guest.call("search_" + operation, run_id=run_id, **args)
            if operation == "start":
                args["index"] = SAMPLE
            return {"ok": True, **getattr(replica, operation)(run_id, **args)}
        except (OSError, ValueError) as error:
            return {"ok": False, "error": str(error) if isinstance(error, ValueError) else "Search replica failed."}

    @server.tool()
    def start_search_lab(run_id: str, workers: int, batch: int, rate: int) -> dict:
        """Host control. Pin the input and start a disposable search replica."""
        return search_action("start", run_id, workers=workers, batch=batch, rate=rate)

    @server.tool()
    def observe_search(run_id: str) -> dict:
        """Read a measured window from the owned search replica."""
        return search_action("observe", run_id)

    @server.tool()
    def configure_search(run_id: str, workers: int, batch: int, reason: str) -> dict:
        """Try a fresh replica with 2, 4, 6 or 8 workers and 8, 16, 32 or 64 pages per batch.
        Provide one short evidence-based reason. Input and request rate stay fixed."""
        if workers not in WORKERS or batch not in BATCHES or not reason.strip() or len(reason) > 400:
            return {"ok": False, "error": "Choose an allowed worker and batch combination with a short reason."}
        current = observe_search(run_id)
        if not current.get("ok"):
            return current
        return search_action("configure", run_id, workers=workers, batch=batch, rate=current["config"]["rate"])

    @server.tool()
    def set_search_load(run_id: str, rate: int) -> dict:
        """Host control. Switch the monitored request load between 20 and 60 per second."""
        current = observe_search(run_id)
        if not current.get("ok") or rate not in RATES:
            return {"ok": False, "error": "Choose an active replica and a supported request rate."}
        return search_action("configure", run_id, **{**current["config"], "rate": rate})

    @server.tool()
    def stop_search_lab(run_id: str) -> dict:
        """Host control. Stop only the replica that belongs to this task."""
        return search_action("stop", run_id)

    @server.tool()
    def search_performance_runbook(query: str) -> dict:
        """Retrieve local performance guidance from the SQLite FTS5 runbook index."""
        return {"ok": True, **runtime.search_runbook(None, query[:240], performance=True)}

    @server.tool()
    async def browse_performance_docs(query: str) -> dict:
        """Search official FFmpeg, Godot, Linux and Python documentation and read relevant passages.
        Specify technical terms for the issue, such as memory, threads, queue or tracemalloc."""
        return await docs.browse(query)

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
