# Performance harness

The Performance Lab runs on port 8766 in the main ForkOS console. The [live dashboard](LIVE.md) on port 8770 is a separate application for testing several services together.

## Start the Performance Lab

From the repository root, use Python 3.10 or newer. On Linux, start with the scripted planner and no API calls.

```bash
python -m pip install -r requirements.txt
python -m forkos --guest-local --port 8766 --scripted-only
```

On Windows, replace `--guest-local` with `--wsl-distro Ubuntu`. Omit both guest options for a host-only search replica with sample data. To use the live planner, omit `--scripted-only` and configure the model API as described in the [console setup](GUEST_DESIGN.md#run-the-guest-demo).

Open the [Performance Lab](http://127.0.0.1:8766/performance). Choose **Scripted reference** and clear **Read web docs** for an offline test. Start with **High RAM** and **Targets are met**. Inspect **Agent context** for the goal, source links and earlier measurements. The **Activity timeline** separates decisions from tool calls. **Export task log** downloads the run as JSON.

For continuous operation, select **I stop monitoring**, **Balanced** and **20** requests/s. After monitoring begins, select **Switch to 60 req/s**. The controller checks the current settings against the new load. Use **Stop** to end the replica.

## Linux resources

Use `--wsl-distro Ubuntu` or `--guest-local`. Open [Linux resources](http://127.0.0.1:8766/performance?workload=linux). The inspector lists up to 256 accessible processes of the guest user. Select one to sample it every few seconds. Discovery and inspection stay local. The inspector uses the PID and start time together to reject a reused PID. Command lines, environment variables and file contents are excluded.

**Inspect a running process** measures CPU, busiest thread (up to 256 threads), resident memory, storage reads and writes. CPU percentages use one logical CPU as 100%. Core loads, optional GPU busy counters and Linux [pressure stall information](https://docs.kernel.org/accounting/psi.html) provide context. High device load alone does not establish the cause of an app slowdown. Unavailable sensors remain unknown. This view covers Linux processes, excluding games on the Windows host.

**Tune a workload** requires a systemd user manager with delegated [cgroup v2](https://docs.kernel.org/admin-guide/cgroup-v2.html) CPU and memory controllers in the standard user app slice. On a fresh WSL start, check that the user manager is ready before starting a trial. Run these commands inside Ubuntu. The second command briefly creates a user scope and exits.

```bash
systemctl --user is-system-running --wait
systemd-run --user --scope --quiet -p CPUWeight=100 -p MemoryAccounting=yes -- /bin/true
```

The gzip and SHA-256 demos process a continuous stream from /dev/zero and discard output. They run only during a task. Start with a 75% CPU ceiling, 256 MiB memory target and 5 MiB/s minimum input. Switch to **I stop monitoring** to keep the selected workload under supervision. Stop the task from the dashboard before closing the server.

To opt in another app, start it in a new dedicated scope in the same Linux distribution and user session. Replace `my-app` with your command and any arguments. Use a unique name with the prefix `forkos-optin-` and 1–32 lowercase letters, digits or hyphens.

```sh
systemd-run --user --scope --unit=forkos-optin-demo.scope -p CPUWeight=100 -p MemoryAccounting=yes -- my-app
```

Refresh the application list and choose that scope as the tuning target. All members share the resource settings. Only scopes starting with default settings qualify. Normal stop restores the limits and leaves your app running. A forced shutdown can leave transient settings in effect until the scope exits. Avoid concurrent manual changes. The browser and the model cannot submit shell commands.

**How a trial works**

1. The controller calls `start_linux_lab` and `observe_linux` for a baseline. Each fresh window spans at least two seconds. CPU and sampled peak memory cover the scope. The optional input floor uses the selected process's [rchar](https://man7.org/linux/man-pages/man5/proc_pid_io.5.html) delta, including cached reads. Set this floor to zero for workloads where reads do not represent progress. Resource compliance alone cannot certify output correctness or latency.
2. On a miss, the planner receives the goal, measurements, diagnostic indicators, prior outcomes, [indexed guidance](runbooks/linux.md) and optional Linux documentation. Live mode sends this context, including the selected scope name and numeric identifiers, to the configured model. The model can propose CPU quota, CPU weight, a soft memory.high threshold and I/O weight where supported. A zero memory threshold in the tool means unlimited. The quota uses one core as 100%. Weights influence competing work. The kernel may exceed the memory threshold.
3. The guest applies temporary scope settings and reads back kernel values. Two fresh windows must meet every target. Failed proposals roll back. After verification, two missed windows trigger another check in monitor mode. Trial exhaustion switches to observation. Review the activity timeline or export the task log. One-time tasks release the scope even after success.

The inspector uses `GET /api/linux/apps` and `GET /api/linux/apps/{key}` through `discover_linux_apps` and `diagnose_linux_app`. The first inspection establishes a baseline. A later inspection returns deltas. Example offline `POST /api/performance` body

```json
{"workload":"linux","target":"gzip","mode":"demo","monitor":false,"web":false,"max_cpu":75,"max_mib":256,"min_read":5}
```

## Godot TPS on Linux x86-64

Start the console with Ubuntu WSL or a native Linux guest. The Linux version needs a graphical desktop or WSLg, a systemd user session, delegated cgroup v2 CPU and memory controllers, curl, tar and unzip. Run `bash godot/setup_linux.sh` in Linux from the ForkOS root with the existing TPS project under `.forkos/tps-demo`. Setup checks the Godot 4.7 archive against its SHA-512 checksum and copies local sources once without the Windows import cache. The Linux installation, import log and game log live in `~/.local/share/forkos-tps`.

Open [Godot TPS · Linux](http://127.0.0.1:8766/performance?workload=game-linux). The setup indicator checks files and the environment through `GET /api/linux/game`. This check never launches the game and cannot certify the renderer. Choose **Launch & monitor TPS** to start, **F8** to toggle mouse capture, and **Stop** to exit. Closing the tab leaves monitoring active. Live LLM monitoring can incur further API costs.

The Linux game uses the same graphics protocol as Windows. The agent sees both runbooks and can request a combined change using `configure_linux_game`. The controller confirms the scope identity and kernel settings, then waits for a matching graphics receipt and measures two fresh windows. Trials that miss a goal restore the previous combination. Only the launched game scope is affected.

For both TPS platforms, game CPU and the game quota are percentages of total logical capacity. On four logical CPUs a 40% game budget corresponds to a 160% systemd quota. The Linux game panel measures cgroup memory.current, including charged file cache. A zero CPU limit or MemoryHigh leaves that control off. MemoryHigh is a soft reclaim threshold. The dashboard shows live renderer identification after receiving frames. If it reports llvmpipe, CPU software rendering may limit FPS. The Windows and Linux graphics paths can perform differently.

For API use set `"workload":"game","host":"linux"`. Omitting host preserves the Windows launcher. `PYTHONPATH=. python3 tests/linux_scope_probe.py` in Linux checks a synthetic frame stream, kernel settings and rollback with a temporary Python executable.

## Godot TPS on Windows x64

Run `python godot/setup.py` once with Git and curl available. It verifies the [Godot 4.7 archive](https://godotengine.org/download/windows/), downloads the [TPS demo](https://github.com/godotengine/tps-demo) and imports its assets under the ignored `.forkos` directory. Rerun setup after changing the bridge scene. The game runs on the Windows host even when the Linux pipeline runs inside WSL.

1. Select **Godot TPS · Windows**, **Live LLM** and **Quality**. Choose an FPS floor, a CPU ceiling and a RAM ceiling. **Targets are met** ends the game after verification or the trial budget. **I stop monitoring** keeps it open. Select **Stop** in the dashboard when done. Closing the browser tab leaves the monitor running and may incur further API costs.
2. Keep the window visible. Press **F8** to switch between mouse capture and the dashboard. The overlay shows the current settings, measurements and targets. Look under **Activity timeline** for measurements, model decisions, MCP tools and rollbacks.
3. The host starts the level in a 960 × 540 window with the compatibility renderer and audio muted. After a miss, the planner receives the [graphics runbook](runbooks/game.md), optional Godot documentation and recent outcomes. It can propose a render scale, shadow setting, MSAA level and FPS cap. The bridge applies these settings in the same game process. The controller waits for a matching receipt, allows 2.5 seconds for settling and checks two fresh windows of at least three seconds each. Failed trials revert to the starting settings for that check. After verification, two consecutive misses trigger another check.

FPS counts rendered frames over elapsed time. CPU measures game process CPU time as a percentage of total logical processor capacity. RAM is the highest sampled working set during each window, excluding dedicated GPU memory. These goals guide experiments. They impose no OS quotas. Textures remain loaded, so lowering resolution may leave RAM unchanged. Level position, camera motion and other workloads affect results. A successful check applies only to the measured windows.

The MCP tools are `start_game`, `observe_game`, `search_game_runbook`, `browse_performance_docs`, `configure_game` and `stop_game`. For diagnostics, inspect `.forkos/godot/import.log` and `.forkos/godot/game.log`. Use `python -m pytest -q tests/test_game.py` to test the controller with a simulated game.

## Search replica

In a Linux guest, the supervisor snapshots the current, healthy output of Index Worker. Without a guest, the console uses a built-in sample. The replica runs in a separate Python process. It keeps the same input for the whole task, including workload switches. It does not alter the original Search Service, user files or OS settings.

The worker sends 20 or 60 queries over one second. It repeats four queries, including a negative control, against 64 padded copies of the index. A thread pool uses a private page buffer per worker. The benchmark simulates upstream service and page fetch delays. It measures real elapsed time, peak process memory, CPU time, queueing and search results. Each setting change restarts only the replica, so peak memory belongs to one configuration.

| Metric | What the controller checks |
| --- | --- |
| Peak RAM | The process high water mark stays at or below the selected MiB limit. This target guides trials. It does not impose an OS memory cap. |
| p95 latency | At least 95% of searches finish within the selected time from their scheduled arrival. |
| Throughput | Correct replies divided by elapsed time, including queue drain, reach at least 90% of the offered rate. |
| Waiting | All scheduled searches have started by the end of the one-second intake period. |
| Output | All hit counts match the reference. Two fresh windows on the same process and snapshot must agree. |

The Linux worker reads peak RSS with `getrusage`. Windows uses the process peak working set. Memory measurements cover the replica only. Host load and interpreter overhead affect results.

## Decision loop

1. **Measure.** The controller pins a snapshot through `start_search_lab`. It checks the process ID, configuration, generation, input digest and window number on every `observe_search` receipt. A healthy baseline requires no model call.
2. **Retrieve.** After a missed target, `search_performance_runbook` ranks local passages from [the performance runbook](runbooks/performance.md) using SQLite FTS5. When enabled, `browse_performance_docs` searches the [Python library index](https://docs.python.org/3/library/index.html) and [Linux administrator guide](https://docs.kernel.org/admin-guide/index.html) plus built-in topic aliases. It ranks links locally, reads up to two pages per lookup, and returns excerpts with source links, timestamps and cache flags. Index and page reads have size limits, timeouts and a 30-minute cache. Missing sources appear in the log. Local guidance remains available.
3. **Choose.** The live model gets the goal, latest evidence, allowed settings, guidance, recent outcomes and the current check's past attempts. It can request one additional documentation lookup per check. It proposes a worker count of 2, 4, 6 or 8 and a page batch of 8, 16, 32 or 64, with a short reason. The scripted planner instead ranks untried pairs using the workload model and earlier results.
4. **Test.** The controller rejects repeated or invalid proposals. It uses `configure_search` to apply an allowed change to the replica. Unsuccessful trials trigger rollback and a fresh measurement of the restored settings. The next proposal receives both the failed trial and the restored measurement. A correctness error stops further changes for review.
5. **Finish or monitor.** A one-time task stops its replica after success or exhaustion of the trial limit. The result describes a tested configuration. Continuous monitoring leaves the worker running and measures locally. Two consecutive misses trigger a new check. An operator load switch starts a fresh check immediately after the current window. Press **Stop** to release the replica.

Each check has a limit of one to eight proposals. A monitor that exhausts this limit or loses its planner keeps taking measurements in **Watching only**. A load change or two healthy windows start a fresh check. A broken replica or invalid measurement ends the task for review. Closing the tab leaves the backend running. Stopping ForkOS ends the replica. A restart keeps the history and marks an unfinished task as interrupted.

## Context and history

The console stores checkpoints in the `performance_tasks` table in its SQLite database. The dashboard lists 15 recent tasks. Each task retains its latest 96 timeline events, 36 measurement windows, 24 outcomes and current planning context. A new check can recall up to four recent outcomes for the same platform and rate, plus a result from the previous load in this session. Earlier outcomes guide the next proposal. They cannot satisfy a fresh verification.

**Agent context** shows the retrieved passages and structured state. **Activity timeline** records proposals, their short justifications, tool receipts and checks. **Export task log** downloads the retained task data as JSON.

**Live LLM** sends the planning context to OpenAI. It includes measurements, an input digest and retrieved excerpts. The search index contents and local API key are excluded from that context. With monitoring, new incidents can trigger further paid calls over time. **Scripted reference** makes no model calls. **Read web docs** controls separate, read-only HTTPS fetches in either mode. Page text is untrusted. The model cannot supply a URL, run a shell command, change the request rate or select a process.

## HTTP interface

| Endpoint | Purpose |
| --- | --- |
| `GET /api/performance` | Latest task, history and source |
| `POST /api/performance` | Start one task with JSON settings |
| `GET /api/performance/{id}` | Read the saved task and retained context |
| `POST /api/performance/{id}/load` | Switch a running monitor with `{"rate":60}` or `{"rate":20}` |
| `POST /api/performance/{id}/stop` | Stop the selected replica with `{}` |

Example request for an offline monitor

```json
{
  "mode": "demo",
  "monitor": true,
  "profile": "balanced",
  "rate": 20,
  "max_mib": 56,
  "max_p95_ms": 200,
  "max_trials": 4,
  "web": false
}
```

The other profiles are `memory` and `queue`. Use `"mode": "live"` with a configured key for model decisions. Set `"web": true` to enable documentation retrieval.

## Code

- [Harness](forkos/harness.py) runs the task and enforces verification.
- [Planner](forkos/performance_agent.py) chooses the next experiment.
- [MCP tools](forkos/mcp_server.py) expose the owned search worker and retrieval services.
- [Search replica](forkos/search_lab.py) runs the benchmark.
- [Web retrieval](forkos/guidance.py) reads and ranks documents.
- [Task log](forkos/task_log.py) stores checkpoints and retrieves past outcomes.

Run `python -m pytest -q tests/test_harness.py tests/test_performance.py` for the control loop and integration tests. Set `FORKOS_TEST_WSL=Ubuntu` on Windows to include the Linux guest. Tests use a scripted planner or test double and do not require an API key.
