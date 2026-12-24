# ForkOS parallel review on a Tesla T4

[Open the offline replay](ForkOS-Parallel.html) and press **Replay**. The striped interval shows how long the supervisor waited for the model while feedback kept tuning. The solid purple segment shows the setting chosen by Qwen3 14B. The numbers in the bars are input caps in FPS.

## What changed

**Parallel review reached the target in 19.11 seconds at the median. Traditional feedback took 23.16 seconds.** This saved 4.05 seconds, or 17.5% of the traditional median. The median of the three within-pair savings was 4.03 seconds. Both modes passed all 15 follow-up windows.

| Trial | First mode | Traditional | Parallel | Time saved | Review interval |
|---|---|---:|---:|---:|---:|
| 1 | Traditional | 23.16 s | 19.13 s | 4.03 s | 8.74 s |
| 2 | Parallel | 23.03 s | 19.11 s | 3.93 s | 8.58 s |
| 3 | Traditional | 23.33 s | 18.76 s | 4.57 s | 8.57 s |

We calculated time saved from event timestamps before rounding each displayed duration. Each fresh session started balanced. The same explicit instruction, “Prioritize the API and maintain 140 FPS,” set a minimum of 140 FPS, maximum API p95 of 28 ms, maximum workload CPU of 80%, maximum PSS of 540 MiB and zero request errors. The timer ran from the accepted request until two consecutive passing samples. Each mode could make up to four corrections after applying the initial profile. We measured five more windows per session.

## Why this worked

The traditional controller raised the FFmpeg input cap in steps, from 35 to 55, 85, 120 and 180 FPS. After two missed samples, the parallel controller started a review of the 35 FPS configuration. While Qwen diagnosed the problem and ranked settings, feedback continued to 55 and then 85. The agent proposed 180. The supervisor checked that the same targets were still failing and applied only the proposed field to the latest configuration. This preserved other feedback changes and skipped the 120 FPS trial. The model-assisted runs used three corrections instead of four.

The model received the limits, telemetry, recent experience, the relevant local documentation and available controls. It received no target configuration, baseline trace or winning example. The supervisor checks feasibility, rejects stale actions and performs all Linux writes through tools. The replay shows the review interval through the next eligible supervisor check. Individual inference calls appear in [gpu-calls.csv](gpu-calls.csv).

## What the logs show

On trial 1, the model diagnosed the slowdown from 6.17 to 8.21 seconds and ranked changes from 8.21 to 12.61 seconds. The controller applied feedback changes at 6.51 and 10.78 seconds, one during each call. At 14.87 seconds the supervisor checked the response against fresh evidence. At 15.04 seconds it changed only the cap, from 85 to 180. The second passing sample arrived at 19.13 seconds. All three runs ranked 180 first.

In the separate changing-priority tests, Qwen supplied the verified settings for all three automatic 100 FPS requests. For all three manual 150 FPS requests, feedback solved the problem first. Two pending ranking calls were cancelled and the remaining response required no change. At 600 FPS the system reported the goal as unreachable in all three trials, then recovered when asked to balance the workloads. The nine sessions recorded 11,815 requests across all logged measurement windows with zero errors. The per-episode summaries exclude baseline windows in the timed pairs.

The first model activation took 114.66 seconds and was measured separately. All 41 layers were offloaded to the GPU. Across the six calls in the timed pairs, median prompt processing took 0.58 seconds, median output generation took 2.27 seconds and median generation speed was 13.10 tokens per second. Across all sessions 25 of 27 calls completed. The two cancellations described above were expected.

## Scope

These are three pairs on a single Kaggle Linux VM with FFmpeg, PostgreSQL, a web API and a warm Qwen3 14B model running in a separate Ollama process on one T4. Each model request had a 300-second timeout. The model, supervisor and unrelated host activity are outside the workload CPU and PSS metrics. GPU resource use matters when comparing costs.

The [earlier sequential run](../qwen/gpu/README.md) reached the same goal in 24.94 seconds against 23.14 for feedback on a separate VM. It waited for two unsuccessful corrections before starting review. The parallel policy starts earlier and continues feedback. These experiments do not isolate the effect of either change alone.

All six timed sessions reached roughly 180 FPS after settling. The gain here is shorter time to meet the constraints. A deterministic controller that jumps directly to a feasible cap could also skip the same step. A stronger comparison would test that controller on different workloads and fresh hosts before drawing a general conclusion about the value of an LLM.

## Verification

The private job used commit `4a0bc79435d708b697d0869a9b751981f14c9dec`. The [report](gpu.json) records the exact archive hash. The paired data retain the `hybrid` key with `parallel: true`. Both controllers use the same supervisor, sampling rules and budget. The second pair reverses the run order.

To verify the evidence archive, extract it and run the commands below from the extracted directory with Python 3.10 or later. No network or model is required.

```bash
python -m benchmarks.parallel_report RAW REPORT
python -m benchmarks.audit_checks RAW
```

The first command rebuilds the replay, timing table and JSON from the nine session logs and device measurements. The second uses temporary copies to check that corrupted evidence is rejected. The archive includes the exact script in `executed/trial.py` and its embedded source in `executed/source.zip`. To build a new private job from a committed checkout, run `python -m benchmarks.parallel_job trial.py` in the repository. The generated script installs packages and runs workloads inside a disposable Kaggle GPU environment.
