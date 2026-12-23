# Live priorities

The live dashboard runs a private PostgreSQL database, a web API and a video encoder on Linux. You can change goals during a run, add load, watch the controller switch and inspect measured results. This is a local performance lab. It never accepts a shell command, a database URL, a file path or a target PID from the browser or the model.

## Start on Linux

Use an ordinary user account, Python 3.10 or newer, PostgreSQL server binaries under `/usr/lib/postgresql`, GNU coreutils and gzip. Install PostgreSQL and python3-venv through your package manager if missing. No existing database is needed. Start Ollama on the dashboard host at the default loopback address. From the repository root run

```bash
python3 -m venv .venv-live
source .venv-live/bin/activate
python -m pip install -r requirements-live.txt
ollama pull qwen2.5:3b
python -m forkos.director
```

Open [Live priorities](http://127.0.0.1:8770/control). The standalone dashboard binds to loopback. The main ForkOS application also links to the page at `/control`. Run only one session for a clean demo. The director uses Ollama locally and does not require a cloud API key.

## Windows with Ubuntu on WSL

Install the same Linux prerequisites in Ubuntu. In a WSL shell, from the repository root, prepare the Linux worker once

```bash
python3 -m venv ~/.local/share/forkos-live/venv
~/.local/share/forkos-live/venv/bin/python -m pip install -r requirements-live.txt
```

Run Ollama on Windows. In PowerShell, from the same project folder, run

```powershell
python -m pip install -r requirements.txt
ollama pull qwen2.5:3b
python -m forkos.director --wsl-distro Ubuntu
```

On a low-memory PC, run `ollama pull qwen2.5:0.5b` and append `--model qwen2.5:0.5b` to the last command. The small model may make different decisions. On Windows a cold model load is skipped below 2.6 GB of available physical memory for 3B or 1.05 GB for 0.5B. If the model is unavailable, named priorities and feedback still work. Requests needing model interpretation are declined.

Windows with WSL defaults to the light workload. This runs a 480×270 video stream, 80,000 sales rows, 4,000 rows per query and 10 requests per second (42 in a surge). Native Linux defaults to 960×540 video, 800,000 rows, 40,000 per query and 18 requests per second (110 in a surge). Set the dashboard environment variable `FORKOS_LIVE_LIGHT` to `1` or `0` to choose explicitly. Compare results only within the same workload size.

## Demonstration

1. Press **Start session**. Wait for two consecutive samples to meet the goals. The display says **On target**. Each session creates a temporary database and starts real processes.
2. Enter **Prioritize the API and keep CPU below 82%** and press **Apply**. Observe the new targets and the traditional controller in teal. Try **API surge** or **Combined**. Return to **Normal** when ready. Pressure resets after approximately 90 seconds.
3. Try **My priority is video encoding. The web API is secondary.** Expand **Priority changed** to see which parser read it. A language classification is separate from an intervention. Named requests use a local parser. Mixed priorities and indirect wording go to the local model. Only explicit numeric values and preset defaults can set targets.
4. Try **Prioritize video at 150 FPS** and immediately click **Request LLM review** to invite a review before feedback settles. The purple indicator marks the review and any follow-up trial. A model can hold or propose a single change. Expand the LLM entries to read the observation and proposed action. Check which controller actually applied and verified the change.
5. Enter **Prioritize the API and maintain 100 FPS**. Let the controller work without a manual review. On a capable machine this can meet both targets. The decision log identifies the actor responsible for the verified settings.
6. Try **Prioritize video at 600 FPS** and wait. The lab's highest input pacing setting is 180 fps. Automatic intervention follows unsuccessful feedback. The request stays unmet. Select **Balance everything**, click **Apply**, and check the recovery measurements.
7. Download **Session log** for a JSONL audit trail, then press **Stop session**. Wait for **Offline** before closing the server with Ctrl+C. Logs include your instructions, model context, decisions and measurements. Use demo data only.

Try **ভিডিও আগে, CPU ৭৫%** or **API ke priority dao, CPU 80% er niche**. A new named priority loads its defaults. A numeric-only request such as **CPU below 70%** edits the current policy. Use minimum FPS, maximum API p95 in ms, CPU in percent and memory in MiB. The display treats ceilings as inclusive. Each goal also requires zero observed request errors.

| Profile | Minimum FPS | Maximum API p95 | Maximum CPU | Maximum PSS |
|---|---:|---:|---:|---:|
| Balanced | 32 | 85 ms | 85% | 540 MiB |
| API | 16 | 28 ms | 80% | 540 MiB |
| Video | 76 | 160 ms | 92% | 600 MiB |
| Database | 18 | 40 ms | 80% | 540 MiB |

The database profile starts with four SQL concurrency slots and prioritizes end-to-end API latency. SQL p95 is diagnostic. Only the API p95 is a target. CPU and memory are measured objectives, not kernel-enforced quotas. Brief overshoots are possible. CPU is normalized across Linux logical CPUs. PSS is peak sampled proportional memory. These metrics cover the API worker, its database backends, encoder and added pressure processes. The model, dashboard and remaining host processes are excluded. Model inference can still affect measured performance through resource contention.

## Control and evidence

- The single supervisor calls typed MCP tools for inventory, local field reference, service measurements, allowed changes and shutdown. The API and database stay up across policy changes. If encoder settings change, a replacement encoder starts before the previous process stops. This is a synthetic video stream. Encoded bytes are discarded.
- The feedback loop takes approximately two-second samples. Two misses trigger a correction. After up to two failed corrections, it asks the LLM. The model sees current targets, available actions, measurements, reference text and recent trials. The internal pacing parameter appears as `input_ceiling_fps` to the model. It cannot change targets or issue shell commands. Sampling continues during inference. Priority and workload changes invalidate pending proposals.
- A failed model trial rolls back after two missed samples. After a review the controller can make one extra feedback correction when the requested rate is within the pacing range. Two consecutive good measurements verify a configuration. Only verified settings are reused for matching goals and loads within the same session. They are measured again. Once the bounded search is exhausted the supervisor monitors and reports unmet goals. A new priority, load or manual review allows another attempt.
- The chart shows up to 60 recent sampling windows. The decision strip marks who held control in each window. Purple includes time spent awaiting a decision. **Settings applied** records actual changes. **Verified** identifies whose settings passed. **Model returned** alone does not imply a change.
- The worker serves HTTP on loopback and connects to its own temporary PostgreSQL cluster over a private Unix socket. The pressure buttons run actual CPU or compression jobs and can slow other work. Use a test machine. No production workload is attached.

## Reproduce

The GitHub Actions workflow [Live policy handoff](.github/workflows/live.yml) runs three separate Ubuntu jobs. Each job runs controller tests and a real browser, Linux services and Ollama. The artifacts include desktop and mobile screenshots, controller handoff, checks, log and exact revision. The 150 fps request uses manual review. The 100 fps API request and unreachable 600 fps request use automatic review. A separate job runs the application test suite. Neither test establishes a speed advantage over traditional control.

With the standalone server idle on a separate Linux test machine, the same integration test can run with `python -m benchmarks.live_canary --browser` after installing Playwright and Google Chrome. It writes into `results/`. For the fast controller suite, install `requirements-dev.txt` and run `python -m pytest -q tests/test_director.py`.
