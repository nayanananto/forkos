# ForkOS FFmpeg benchmark

Run the commands from the project directory in PowerShell 7. The project Python environment needs the usual ForkOS dependencies and model configuration. The Ubuntu WSL distribution needs systemd user scopes with CPU and memory accounting, Python 3, pip and GNU coreutils.

## Prepare one local source

The test uses the first five minutes of a screen recording twice. Choose a video with at least five minutes of footage. These paths belong to the benchmark. The copy command replaces the staged source on subsequent runs.

~~~powershell
wsl.exe -d Ubuntu --exec sh -c 'dir="$HOME/.local/share/forkos-ffmpeg"; mkdir -p "$dir"; python3 -m pip install --only-binary=:all: --no-deps --target "$dir/vendor" imageio-ffmpeg==0.8.2'
wsl.exe -d Ubuntu --exec sh -c 'cp "../ForkOS Demo (Alt English - Full Screen).mp4" "$HOME/.local/share/forkos-ffmpeg/source.mp4"'
~~~

## Run the integrated Performance Lab

After staging the source, start the console with the encoding task history.

~~~powershell
python -B -m forkos --wsl-distro Ubuntu --port 8766 --db .forkos/encoding-lab.sqlite3
~~~

Open [FFmpeg in Performance Lab](http://127.0.0.1:8766/performance?workload=encoding). Choose **Live LLM** for model decisions or **Scripted reference** for a local preset sweep. Choose a quiet or busy ten-second test for quick checks. Continuous monitoring repeats that clip until stopped. A live monitor can make additional paid calls when performance changes.

**Full benchmark** measures ten one-minute segments. It starts with short probes. A missed scored segment stays in the score and triggers a new diagnosis on that clip before the next segment. The harness reads the FFmpeg and Linux runbooks, optionally retrieves official web documentation, and passes measurements and historical outcomes to the planner. A failed trial rolls back and measures the previous configuration again. Two fresh passing probes verify a candidate. The full run allows up to eight model calls. The task JSON stores scored measurements under segments, separate from the tuning windows. Scores reflect each encoder scope, excluding controller and verification time. Stop releases the current worker.

To export the latest FFmpeg session as an offline HTML report, run this from the project directory.

~~~powershell
python -B -m forkos.encoding_results .forkos/encoding-lab.sqlite3 ..\ForkOS-Harness-Results.html
~~~

## Reproduce the earlier standalone comparison

The commands below reproduce the original fixed review schedule. The integrated route above runs the adaptive harness.

Each command replaces its previous result in the local .forkos folder. Save a copy before repeating a run. Wait for each command to finish before starting the next one.

~~~powershell
New-Item -ItemType Directory -Force .forkos | Out-Null
wsl.exe -d Ubuntu --exec python3 -B -u forkos/encode_worker.py baseline | Tee-Object -FilePath .forkos/encoding-base.jsonl
python -B -u -m forkos.encoding_bench
python -B -m forkos.encoding_report
~~~

Open **.forkos/encoding-report.html** locally. The raw records are **encoding-base.jsonl** and **encoding-agent.jsonl**. Each segment produces a temporary MP4, checks all 1,500 frames against the source with SSIM and removes that MP4. The video stays on the machine. The agent pass sends aggregate measurements, configuration and retrieved Linux runbook excerpts to the configured model in three calls. It can incur API costs.

## What the benchmark measures

- Each pass encodes ten separate 60-second segments without audio. Both use the same input order, decoder settings, scaling and frame rate. Segments 4 through 7 run alongside two temporary SHA-256 jobs. These jobs read from /dev/zero and end before each quality check.
- The default pass uses medium, automatic x264 threads and CRF 23. The agent chooses a preset, encoder threads, CRF, CPU quota and scheduling weight. Its scope also has a fixed 1024 MiB memory.high threshold. Actual cgroup settings are read back and checked in the report.
- The harness schedules reviews before segments 1, 5 and 9. It passes the previous two measurements and the corresponding baseline to the model. It applies the same configuration between reviews. The workload schedule is known. This experiment does not test autonomous detection of an unknown load change.
- All targets apply to each segment. CPU is average encoder-scope utilization divided by available WSL logical CPUs. Peak memory includes charged file cache. FPS is processed frames divided by encode time. SSIM is the mean structural similarity across each segment. A value of 1 means an exact match under this metric.
- For the whole run, FPS and CPU are weighted by encoding time. Quality checks, model latency, controller startup and other processes are excluded. The raw agent results include per-tool elapsed time and per-call model time. Memory and CPU measurements do not represent the whole computer.
- This is a comparison with default x264 settings on one screen recording. To isolate the benefit of repeated model decisions, a further control would run the initial tuned configuration unchanged.

## Local Qwen experiments with changing requirements

Run these commands in the project directory on Linux. This CLI uses a local Ollama model at `127.0.0.1:11434`, the staged video described above and the ForkOS virtual environment. The machine used in these experiments has four CPU cores. The model receives that assumption in the prompt. Only the FFmpeg user scopes get the experimental resource limits. The commands create new result directories and refuse to overwrite a previous run.

~~~bash
ollama list
python -B -m forkos.adaptive benchmarks/switch.json switch-cold
python -B -m forkos.adaptive benchmarks/transfer.json transfer-cold
python -B -m forkos.adaptive_audit switch-cold transfer-cold
python -B -m forkos.adaptive_stream switch-cold switch-stream
python -B -m forkos.adaptive_stream transfer-cold transfer-stream --adaptive-first
python -B -m forkos.adaptive_report --pair switch-cold switch-stream --pair transfer-cold transfer-stream --out adaptive.html
~~~

The default is `qwen3:14b`. Each cold run opens a fresh database. The model sees current requirements, measurements, retrieved text and earlier attempts on the same frames. The controller keeps the future schedule and separate calibration runs out of the prompt. On Dell, the lab MCP server provides `reference_search` over a frozen manual collection and `inspect_encoder_host`. A server without those extensions searches the local encoding runbook. Those retrieval environments can produce different decisions.

1. Each phase starts by measuring the previous configuration on 250 frames. Index modulo five selects the minute offset. Indices 3 through 6 also start two temporary CPU workers. All five measurements must pass together. The file size bands represent simulated delivery requirements, while FPS, SSIM, bytes, process CPU and peak memory are measured on Linux.
2. Qwen chooses a search, proposes encoder and CPU settings and predicts how one numeric control affects a metric. If that metric misses, the controller bisects the remaining untested settings in the predicted direction, holding other controls fixed. It asks Qwen again if the hypothesis cannot narrow the search. The controller rolls back unsuccessful changes. It can reuse settings verified under the same input, load and targets within the run.
3. Two consecutive successful probes verify a change. At most three proposals per phase and eight overall are available. Model searches and proposals are separate inference calls. The scheduled checks always run, including after an unresolved phase. A failed check stays in the score. The audit reports both the post-tuning score and the pass count across all measurements, including failed entries and rollbacks. The fixed ceiling assumes equal output bytes from a fixed encoder on identical frames.
4. The stream test interleaves the same requests. It freezes the first verified capped profile for the control. The adaptive arm selects an audited profile for the current request before each job. Every job counts immediately, including the first after each switch. A miss evicts that profile and can trigger a new local planning episode for subsequent jobs. A cache hit needs no new model inference. The comparison measures reuse on familiar workloads. It cannot establish the advantage of Qwen over another search algorithm.

Each cold directory contains `schedule.json`, `agent.json`, `trace.jsonl` and a SQLite checkpoint. The audit checks the trace against independent thresholds, fresh scopes, cgroup readbacks and unmodified score counts. Each stream directory has `fixed/`, `adaptive/` and `comparison.json`. Control time covers profile selection and MCP configuration after the request arrives. Wall time also includes encoding, quality checks and any in-run model calls. It excludes training or discovery in earlier runs. Protect full traces as they contain prompts and host observations.
