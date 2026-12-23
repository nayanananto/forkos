# Selective inference for Linux encoding

This experiment asks whether a local model can help a feedback controller meet changing constraints and how much waiting for inference costs. The work is an FFmpeg benchmark. It does not change the scheduling policy of other applications.

## What runs

Each arm gets a fresh SQLite journal and a separate MCP session. The harness requests an encode, measures a complete output and reads back the cgroup settings. To accept a configuration it needs two successive successful probes. Every scheduled score is another real encode, including after a failed search. A failed trial restores the entry configuration before the next proposal. One phase can spend at most three proposals and one schedule at most eight. A rejected proposal consumes a slot.

* **Classic** uses the original `classic_feedback.choose` code. It searches CRF from file size and SSIM, estimates threads from CPU availability, and adjusts the preset, thread count or cap on a miss.
* **Assisted** runs the existing Qwen planner, local runbook search, constrained numerical feedback and verified profile memory. This arm already includes deterministic logic.
* **Coordinated** uses the same classical controller with a numerical correction for FPS, memory or stalled progress. It estimates a preset jump from the throughput ratio and a CRF change from the size ratio, then measures the joint change. The 30% speed increment and six CRF levels per doubling are heuristic starting points. This arm isolates the value of the extra rules without a model.
* **Hybrid** uses the same coordinated controller and memory. It may consult Qwen when the search interval is empty, size and quality conflict, speed falls below 75% of target, speed conflicts with quality or memory, or a trial reduces normalized violations by less than 10%. The progress calculation ignores rollback samples. At most one planning episode per phase can consult the model. A normal episode has two calls, one for retrieval and one for an experiment. Model responses are typed hypotheses. The controller runs no model-written commands. On timeout, invalid proposal or unavailable model, it tries the numerical candidate if one exists. The trace records the trigger and the alternative that the controller had before the call.

A cached profile applies only to matching input, platform and job requirements. Each policy's replay receives its own verified profiles, excluding phases where any score missed. Jobs are interleaved in a common order. The first job after a setting change counts. An observed miss evicts a stale profile and can start a new episode. There is no fine-tuning of model weights.

## Setup

The overnight validation fixes both schedules before the run. Seeds 0 through 2 are development only. Five independent VM jobs each test two distinct repeat indices, pairing 3 with 8 through 7 with 12. Policies execute in rotating order within each repetition. Each VM loads the same Qwen3 14B digest. The final gate attempts a numerical correction before invoking Qwen for a persistent speed deficit. Opposing quality and file size constraints or an exhausted interval can trigger an immediate consultation. The coordinated correction now uses the center of the size band when both speed and oversize are problems and brackets presets if a speed gain violates the size ceiling.

The primary comparison is ordinary job pass count and total elapsed time, with impossible jobs reported separately. Verify that every negative control fails, the entry configuration is restored, and the subsequent job is measured. Compare the hybrid against the coordinated arm before attributing any improvement to inference. The two runs per machine share hardware, so use five machine clusters when interpreting variability.

Use an isolated Ubuntu x86-64 VM with four CPUs, 16 GiB RAM, an active systemd user manager, delegated CPU and memory controllers, and cgroup v2. The GitHub workflow stages synthetic video and a pinned Ollama runtime on the disposable VM. No API key, private recordings, billing credentials or external inference service are used. The workflow only runs on pushes touching its own file or the fixture directory on the experiment branch. Review its matrix before triggering it.

For a local run, use a clean Linux account with an existing Ollama server on loopback and `qwen3:14b` available. Keep the home directory and output folders private for any non-synthetic workload. A trace can contain full prompts and measurements.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt -r requirements-dev.txt
python -m pip install --no-deps imageio-ffmpeg==0.6.0 --target "$HOME/.local/share/forkos-ffmpeg/vendor"
export XDG_RUNTIME_DIR=/run/user/$(id -u)
mkdir results
python -m benchmarks.ci.fixture
python -m forkos.hybrid_bench benchmarks/ci/pilot.json results/switch --repeat 0 --replay
python -m forkos.hybrid_bench benchmarks/ci/recovery.json results/recovery --repeat 0
python -m forkos.hybrid_audit results/switch results/recovery
python -m forkos.hybrid_report results --out results/report
```

The fixture refuses to replace an existing source video. Use fresh output paths. Use the same repeat index for both schedules. Rotate the arm order and model seed by increasing the repeat index. The classical arm alone can be exercised with `--arms classic`. The report requires the full matched set of arms and both suites.

## Conflict and timeout handling

Run `python -m benchmarks.handoff` after fixture setup in an unused results directory for a targeted test. It restores a speed-oriented profile, then requests a smaller file and higher SSIM at the same time. Simply moving CRF in one direction cannot resolve that conflict under the controller's local model. The hybrid restricts its experiment to the remaining presets and asks Qwen to choose. Its numerical counterpart estimates an affordable preset from throughput headroom. Both keep the last trial's measured evidence after rollback, then adjust compression on a promising new preset. Two independent feasibility measurements run only after all five paired tests. This logic was developed after the main comparison.

The current harness treats an encoding or quality deadline reported by an exited worker during an exploratory trial as a failed attempt. It records the timeout separately, rejects that setting, restores and remeasures the entry configuration, and keeps the same trial budget. It never creates a synthetic measurement for a timeout. A deadline on a scored job, unknown worker state or inconsistent scope telemetry still stops the run. A regression test injects the error reported by the Linux worker. The original interrupted cloud comparison and its recheck both use the source revision from before this patch.

## Measurement

The follow-up uses `--max-crf 30` for every arm and both schedules. Omitting this flag keeps the 24 ceiling. The console still enforces 24. In the follow-up, coordinated and hybrid control also retain a measured configuration when file size alone is too high and estimate a CRF correction toward 94% of the upper size bound, clamped to the lower size bound. They try this only with quality headroom, a legal untested setting and a previously capped encoder. This follow-up changes both the search space and the correction rule. Treat it as a separate experiment. All delivery limits and trial budgets remain unchanged.

Each clip has 250 1080p frames. The speed target is encode throughput, including staging overhead. Each score must simultaneously meet the minimum FPS and SSIM, size interval, CPU cap as a percentage of all cores, and 1,024 MiB peak memory. The configured CPU quota and memory.high are read back from Linux. The latter is a soft limit, so a measured excess fails the score even when Linux lets the encode finish.

The switch suite alternates file delivery requirements, then returns to the original request. The two size bands for the same frames are disjoint. The recovery suite introduces different frame blocks, gives an impossible one-byte output request and then a normal job. It checks failure handling, not mathematical proofs of infeasibility. Two extra CPU workers run on busy clips. The resident profile holds an extra 600 MiB in the measured scope. The I/O profile writes 32 MiB with synchronous flushes to a temporary file before encoding. These are bounded tests, not host-wide memory exhaustion or guaranteed disk saturation.

The audit rechecks scores, limits, budget, fresh scopes, parentage and model accounting from the exported JSON. Model calls count completed model responses. Planner errors are also reported. Overall time includes failed attempts and inference delays. Wall time starts with session construction and excludes machine setup, staged downloads and output packaging. The controller sees current targets and measured history, with no calibration answers or future schedule in the prompt.

Report ordinary and impossible jobs separately as well as the full denominator. Count timeouts and regressions. Distinguish a profile selection from a new LLM decision. A planning trigger is evidence that the model was consulted, not proof it was necessary. Comparisons should be paired by repeat. Shared runners have variable CPU performance and jobs within one trial are correlated.
