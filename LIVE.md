# Live priorities

The live dashboard runs a private PostgreSQL database, a web API and a video encoder on Linux. You can change goals during a run, add load, watch the controller switch and inspect measured results. This is a local performance lab. It never accepts a shell command, a database URL, a file path or a target PID from the browser or the model.

## Explore a recorded session

Download the [recorded dashboard](submission/ForkOS-demo.html) and open the HTML file locally. Choose **Auto intervention**, **Model response**, **Trial result** and **Dual target** to follow one review. Then try **600 fps**, **Unmet** and **Recovery**. The input rate is capped at 180 FPS, so the first target cannot be met. The operator then restores balanced performance.

In [three paired Linux trials](https://github.com/nayanananto/forkos/actions/runs/51437474665), hybrid control needed a median of three updates and feedback alone needed four. Verification took 35.61 seconds with the model and 23.10 seconds with feedback alone. Both held their targets through all 15 follow-up windows per mode. The [controlled trials](submission/controlled/README.md) use a different workload and measure a separate question.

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

On a low-memory PC, run `ollama pull qwen2.5:0.5b` and append `--model qwen2.5:0.5b` to the last command. The small model may make different decisions. On Windows the supervisor checks free memory before starting a cold model. The thresholds are 1.05 GB for 0.5B, 2.6 GB for 3B and 10.5 GB for 14B. The dashboard reports readiness. If memory is limited, the recorded demo works offline. If the model is unavailable, named priorities and feedback still work. Requests needing model interpretation are declined.

Windows with WSL defaults to the light workload. This runs a 480×270 video stream, 80,000 sales rows, 4,000 rows per query and 10 requests per second (42 in a surge). Native Linux defaults to 960×540 video, 800,000 rows, 40,000 per query and 18 requests per second (110 in a surge). Set the dashboard environment variable `FORKOS_LIVE_LIGHT` to `1` or `0` to choose explicitly. Compare results only within the same workload size.

## Demonstration

1. Select **Hybrid** and press **Start session**. Wait for two consecutive samples to meet the goals. The display says **On target**. Each session creates a temporary database and starts real processes.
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

The database profile starts with four SQL concurrency slots and prioritizes end-to-end API latency. SQL p95 is diagnostic. Only the API p95 is a target. CPU and memory limits are measured objectives. The kernel does not enforce them as quotas. Brief overshoots are possible. CPU is normalized across Linux logical CPUs. PSS is peak sampled proportional memory. These metrics cover the API worker, its database backends, encoder and added pressure processes. The model, dashboard and remaining host processes are excluded. Model inference can still affect measured performance through resource contention.

## Control and evidence

- The single supervisor calls typed MCP tools for inventory, local field reference, service measurements, allowed changes and shutdown. The API and database stay up across policy changes. If encoder settings change, a replacement encoder starts before the previous process stops. This is a synthetic video stream. Encoded bytes are discarded.
- The feedback loop takes approximately two-second samples. Two misses trigger a correction. The strategy determines when to request a model review. The model sees current targets, available actions, measurements, reference text and recent trials. The internal pacing parameter appears as `input_ceiling_fps` to the model. It cannot change targets or issue shell commands. Sampling continues during inference. Priority and workload changes invalidate pending proposals.
- A failed model trial rolls back after two missed samples. The remaining trial budget can be used by the feedback controller. Two consecutive good measurements verify a configuration. Only verified settings are reused for matching goals and loads within the same session. They are measured again. Once the bounded search is exhausted the supervisor monitors and reports unmet goals. A new priority, load or manual review allows another attempt.
- The chart shows up to 60 recent sampling windows. The decision strip marks who held control in each window. Purple includes time spent awaiting a decision. **Settings applied** records actual changes. **Verified** identifies whose settings passed. **Model returned** alone does not imply a change.
- The worker serves HTTP on loopback and connects to its own temporary PostgreSQL cluster over a private Unix socket. The pressure buttons run actual CPU or compression jobs and can slow other work. Use a test machine. No production workload is attached.


## Controller options

Select a mode before pressing **Start session**.

- **Traditional only** uses numerical feedback for tuning.
- **Hybrid** starts a model review after two unsuccessful corrections and waits for its result while sampling continues.
- **Parallel** starts a review after the first two consecutive misses. Feedback can continue making corrections while the model works. Both lights turn on and striped windows mark the overlap. Select **LLM** in the event filter to see the review, its original settings and its outcome.
- **Adaptive** uses numerical feedback with the target FPS and measurements of CPU, memory, cache hits and SQL service time. It can skip input rates below the request, select a faster encoder preset and change several controls at once.
- **Adaptive + LLM** runs the same Adaptive controller with parallel model review. The proposal checks and timing rules are identical to Parallel.
- **Hypotheses** asks the model to predict the effect of two changes before selecting a live test.
- **Live trials** runs both model proposals on the disposable services. Amber windows show temporary testing and restoration. Each test clears the response cache and restarts the request sequence. The model separately reviews two measured windows per change. A single approval allows deployment. Two approvals or two rejections leave the original settings in place. Expand **Trial measured** to inspect readings and **Model returned** to see the votes. See the [controlled protocol](benchmarks/CONTROLLED.md) and [Kaggle results](submission/controlled/README.md).

**Pipeline** combines a surge of HTTP requests with gzip and one CPU worker. Under the full Linux settings, the generator offers 110 requests per second, using a working set of 128 recurring keys plus colder queries. This mode can briefly overload the service and record failed requests. Use it on a test host. The [contention protocol](benchmarks/CONTENTION.md) defines the four changes used in the Kaggle comparison. The [results](submission/contention/README.md) include the exact limits and a window-by-window view.

In parallel mode only the supervisor can apply a change. It checks the current request, load, missed targets, correction budget and latest settings before acting. It carries over only the proposed field. It discards conflicting or redundant changes, cancels pending reviews on new requests and can finish on feedback alone. The **Verified** event identifies the source of the settings that passed. See the [Kaggle measurements and replay](submission/parallel/README.md) for a comparison.

All modes accept the same validated targets. The dashboard shows the modes advertised by the running supervisor. Restart an idle older version to load newly installed controllers. Mixed or indirect language may still use the local model to identify the requested priority. The paired benchmark uses a single explicit priority parsed without a model in both arms.

The controller can try four corrections, excluding the initial profile and safety rollbacks. In Live trials, the two temporary changes count toward this budget. Restores and reapplying the selected setting require extra writes. In other modes, an applied model suggestion counts toward the four. The controller stops early if no new choice is available. Targets above the maximum video input rate get only two diagnostic corrections. If the model or resources are unavailable, the supervisor logs the reason and continues with numerical feedback. **Review unavailable** is distinct from an actual model response.

Both feedback-only modes tune without model calls. The model-assisted modes can request a review. A review gets the measured settings, recent results, the last episode from the same load with its outcome and relevant parts of the MCP reference. The worker reads the installed FFmpeg help and gzip options. In Hybrid and the parallel modes, the local model first identifies a potential binding control. A second call ranks up to three untried settings of that control. The model sees every untried value on its chosen control, including values that would fail a feasibility check. It can also report uncertainty to explore all controls or decline a trial. The diagnosis is stored with the proposal. It sees the options without their expected outcomes. The supervisor checks them in the model's order. If a proposed setting leaves the input capped below the requested rate, the model can see that rejection and revise once. The supervisor never chooses an unproposed setting on the model's behalf. A review has a 150-second total deadline. A new priority or load invalidates the review. The model cannot change the goal or call a shell.

**Traditional** may be active immediately after an LLM success because the supervisor returns to monitoring. Use the **Verified** event for attribution. The model response contains an observation supplied by the model. Confirm settings and performance with the worker readback and telemetry. The profile memory lasts for the current session.

For a standalone command-line comparison, see [Hybrid controller and benchmark](HYBRID.md). The mixed workload reports cover [paired exploration and experience reuse](EXPLORATION_RESULTS.md) and the [earlier benchmark](MIXED_RESULTS.md).

## Reproduce

Run the commands below from the project root. The first suite uses the development dependencies. The two live experiments require a separate idle dashboard, local Ollama with the selected model, Linux prerequisites, Playwright and Google Chrome. For one local comparison start the server with `python -m forkos.director --logs results` in a separate terminal from the same directory. The browser and paired tests write checkpoints and measurements there. The workflow also records the revision and model identity, groups the session logs and reverses the order on the second runner. They create real CPU and database load. Run them on a test machine. Save the results folder before repeating an experiment.

```bash
python -m pip install -r requirements.txt -r requirements-dev.txt numpy playwright
python -m pytest -q
python -m benchmarks.live_canary --browser
python -m benchmarks.live_pair
```

On Linux, set `export FORKOS_PARALLEL=1` before the two benchmark commands to select parallel control for the canary and the model-assisted side of the pair. Use a new log folder for each comparison. The files retain the legacy `hybrid` result key with `parallel: true` for compatibility. The other side always uses traditional control.

The [GitHub Actions workflow](.github/workflows/live.yml) runs three Ubuntu jobs and a separate regression job. An independent fifth job checks all nine logs, runs eight tests on corrupted copies and exports a standalone recording from the second runner. See the **ForkOS-review** artifact for the HTML and summary. It uses the [Ollama installation script](benchmarks/ci/integration.sh) with the model tag and digest overridden in the workflow for `qwen2.5:3b`. The Linux setup above uses that tag. Compare the full digest in each artifact's `models.json` when reproducing a run. The workflow keeps dashboard logs under `main/` and two independent sessions in each artifact root. It also saves UI screenshots, model identity, revision, checkpoints and paired summaries.

The pair runs in fresh sessions on the same runner. Each starts at balanced operation and receives **Prioritize the API and maintain 140 FPS**. The timing interval includes review and starts at the accepted priority event. It ends at the first verification or unresolved status. The benchmark then samples five more windows. The second runner reverses the order. The measured number of updates excludes applying the initial profile. A setting change counts each individual field that changed after initialization. A reduction in settings changed does not by itself imply lower CPU use or faster convergence.

To audit a downloaded run, extract the three artifact folders as `live-1/`, `live-2/` and `live-3/` under a single directory. Run the following commands, replacing the placeholders with the directory and the numeric Actions run ID. Only use public test logs when exporting a demo. They include the exact operator input.

```bash
python -m benchmarks.live_report ARTIFACTS --output summary.json
python -m benchmarks.audit_checks ARTIFACTS
python -m benchmarks.export_demo ARTIFACTS/live-2 RUN_ID --output review.html
```

The audit recalculates target misses, checks the two samples behind every success, compares the recorded service PIDs, matches model changes to actual proposals, and verifies elapsed times and counts. A sample already in progress when a priority changes is discarded. Sequence numbers must be consecutive inside each revision. At a revision boundary one discarded in-flight sample is permitted.

See [Qwen 3B and 14B results](submission/qwen/README.md) for the separate five-minute inference experiment.

The [Tesla T4 trial](submission/qwen/gpu/README.md) compares feedback and GPU-assisted Qwen3 14B in the same private Linux runtime. The report includes the startup cost, call timings and raw-log verification steps.
