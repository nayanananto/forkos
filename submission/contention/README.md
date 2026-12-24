# ForkOS workload comparison on Kaggle

**Adaptive feedback took 29.2% less time on average than the earlier parallel agent on the three new loads. Adding Qwen3 14B to Adaptive produced no earlier recovery at the sampling resolution.**

Open the [interactive comparison](ForkOS-Contention.html) in a browser. Select a workload, round and measurement to inspect the input cap, FPS, latency, CPU, PSS, request errors and source of the current settings.

## Main result

| Controller | Mean settling time | Settled | Passing windows | Feedback and model updates | Applied model changes | Errors / requests sent |
|---|---:|---:|---:|---:|---:|---:|
| Adaptive feedback | 9.50 s | 9/9 | 87/108 | 9 | 0 | 28 / 18,021 |
| Previous parallel Qwen | 13.43 s | 9/9 | 73/108 | 17 | 0 | 142 / 18,373 |
| Adaptive + parallel Qwen | 9.82 s | 9/9 | 87/108 | 9 | 0 | 97 / 18,234 |

Adaptive settled in an earlier sampling window than the previous parallel agent in six of nine comparisons. They tied in the three API surge trials. Adaptive and Adaptive + Qwen reached the same window in every pair. Their 0.32 s mean difference is smaller than one sampling window. The experiment cannot attribute that difference to model overhead alone.

| Workload | Adaptive | Previous parallel Qwen | Adaptive + Qwen |
|---|---:|---:|---:|
| Pipeline with gzip, CPU load and 110 requests/s | 11.07 s | 18.06 s | 11.49 s |
| API surge with a tighter CPU limit | 8.57 s | 8.69 s | 8.71 s |
| Two CPU workers | 8.86 s | 13.53 s | 9.25 s |
| Separate 140 FPS reference | 8.49 s | 18.53 s | 8.58 s |

These are means of three repetitions each. The primary mean excludes the reference. The schedule and [scoring rules](../../benchmarks/CONTENTION.md) were committed before execution. Each phase ran for 12 samples. The controller had to meet all targets in at least the final three samples. Timing ended at the second pass in the last uninterrupted passing streak. Every phase settled, so none received the 30-second penalty.

## What the controllers did

Adaptive estimates encoder thread demand from observed CPU consumption per frame. It chooses a feasible input cap from the allowed values, considers memory and CPU headroom, and estimates database concurrency from cache misses and SQL service time under latency pressure. It selects the fastest allowed encoder preset and largest cache. It can change several settings together, as can the existing numerical feedback controller. The benchmark does not score video quality, output size or power.

On the pipeline workload the initial input cap was 55 FPS and the goal was at least 92 FPS. Adaptive went directly to 120 in every trial. The previous feedback controller initially stepped to 85, which could not meet that target. Under two CPU workers, Adaptive lowered the cap from 120 to 55 while meeting the 44 FPS floor. On this workload spare CPU mattered more than maximum video throughput.

The Qwen prompt and single-field checks stayed the same. Across the new workloads, each model-assisted mode started nine reviews. With Adaptive, feedback had already met the targets when seven responses arrived. The supervisor cancelled the other two reviews after verification. With the previous controller, four reviews were cancelled, three encountered changed violations and two encountered targets that were already satisfied. One review involved a second model attempt. No model-selected settings were applied in these 18 episodes.

The reference had two real model interventions in the previous parallel mode. In rounds two and three Qwen proposed raising the input cap from 85 to 180. Adaptive reached 180 directly from 35. This run used atomic goal and load transitions at sample boundaries. Elapsed seconds should only be compared within this run.

## Errors and limits of the comparison

All 267 recorded request errors occurred during the pipeline phase. The table uses cumulative worker counters between the last samples of adjacent phases, including configuration transitions. The scored windows alone recorded 164 errors among 56,174 measured requests across all four loads. Zero errors occurred in the final three windows of any phase. The generator can record an error on saturation or request failure. The counts vary by round and do not establish that inference caused them.

One Kaggle Linux VM ran FFmpeg, a private PostgreSQL database and an HTTP service. A separate local Ollama process used one Tesla T4. The 41 model layers were offloaded to the GPU. First activation took 105.90 s before timing. Across all four workloads the model made 45 calls including 10 cancellations. The model and supervisor are outside workload CPU and PSS limits. The order of the three modes rotated each round. Phases received a fresh application cache and a repeatable stream of keys. Service times and total requests varied. These are repeated traces on one machine.

The earlier private attempt stopped after round two when the model expired during feedback-only operation. We excluded that attempt. The complete rerun kept the model resident for 30 minutes and warmed it at the inference context size. All results above come from private job version 5 using commit `0aca76bec2b54875a96d9e322bd2dd6603370155`.

## Reproduce and inspect

- [Phase-level measurements](trials.csv)
- [Per-call timings](inference.csv)
- [Full results and sample data](summary.json)

The evidence ZIP contains raw logs, the exact Kaggle script, its source bundle, the predeclared protocol and an offline report generator. Extract it and run the following commands with Python 3.10 or newer.

```bash
python -m benchmarks.contention_report RAW REPORT
python -m benchmarks.contention_checks RAW
```

The verifier checks sample continuity, limits, actor attribution, actual worker settings, pressure workers, fresh traces, service continuity and GPU evidence. It also rejects ten deliberately corrupted copies. From a committed repository checkout, `python -m benchmarks.parallel_job --contention trial.py` builds a fresh Kaggle job. Run the generated script only in a disposable Kaggle Linux GPU environment.
