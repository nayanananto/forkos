# Qwen3 14B on a Tesla T4

**The model saved one configuration update. Traditional feedback verified the result 1.80 seconds sooner at the median.** Both controllers met every limit in all 15 follow-up windows per mode.

## What the operator asked for

“Prioritize the API and maintain 140 FPS.” The API had to respond within 28 ms at p95, with zero request errors. Workload CPU had to stay at or below 80% and PSS at or below 540 MiB. Each session started from the same profile and allowed four corrective updates. We timed the accepted priority change through two consecutive passing samples.

| Trial | First mode | Traditional (s) | Hybrid (s) | Hybrid minus traditional (s) | Model review (s) | Updates, traditional / hybrid |
|---|---|---:|---:|---:|---:|---:|
| 1 | Traditional | 23.14 | 24.94 | +1.80 | 6.23 | 4 / 3 |
| 2 | Hybrid | 23.15 | 27.15 | +4.00 | 8.22 | 4 / 3 |
| 3 | Traditional | 23.11 | 24.84 | +1.73 | 6.18 | 4 / 3 |

The traditional controller raised the input ceiling from 35 to 55, 85, 120 and finally 180 FPS. In hybrid mode the agent read the observations and chose 180 directly after 85. The controller normally waits for two missed samples before trying another change. The skipped step saved roughly one such interval. The median review took 6.23 seconds, including waiting for the next supervisor sample. Hybrid changed nine individual fields across three updates. Feedback alone changed twelve across four.

## Model performance

| Metric | Earlier GitHub CPU | Kaggle T4 |
|---|---:|---:|
| Median prompt processing per call | 22.87 s | 0.58 s |
| Median generated tokens per second | 2.15 | 15.88 |
| Median output generation per call | 7.10 s | 0.63 s |
| Median verification time for 140 FPS | 89.05 s | 24.94 s |
| Model supplied the verified settings at 100 / 140 / 150 FPS | 3 / 3 / 3 | 3 / 3 / 3 |

Each goal had three attempts. In the separate changing-priority scenario, the model supplied the verified settings for all three manual 150 FPS and three automatic 100 FPS trials. At 600 FPS the supervisor reported the goal as unreachable. All three sessions recovered after a request to balance the workloads.

All nine sessions together recorded 12,793 completed HTTP requests and zero reported request errors. The 27 model calls all completed. Median time to verify the manual 150 FPS request was 14.47 seconds on this VM and 107.19 seconds in the earlier CPU experiment. That manual test did not include a matched baseline.

The first GPU activation took **102.07 seconds**, excluding download. The first language call after activation still took 89.50 seconds, including 6.38 seconds reported for loading and 61.21 seconds for processing the prompt. The 140 FPS comparisons used an already loaded model. Per-call statistics include the first language request, subsequent diagnoses and ranking calls. Medians are independent. Refer to [the call log](gpu-calls.csv) for individual load, prompt and generation times.

## Scope and checks

One private Ubuntu 24.04 runtime hosted the Ollama service on a single Tesla T4 and the Linux worker on four CPUs. Traffic went over loopback. A separate network host would introduce different costs. The worker ran a real web API, PostgreSQL and FFmpeg against synthetic inputs. The three repetitions shared the VM and model service. The dashboard and model were outside workload CPU and PSS accounting.

The model digest and the controller code match the [earlier CPU run](../README.md). The GPU job used the same requests through the HTTP API, without the browser checks. Hosts and environments differ across experiments. The matched controller comparison on this VM is stronger evidence than comparing times across hosts. No claim about overall machine cost or energy use follows from these measurements.

Ollama reported all model bytes in GPU memory at all seven checkpoints. We sampled GPU use once per second and observed a peak of 100% during model calls. The audit recomputed outcomes from the nine session logs, compared proposals to applied settings and rejected eight corrupted copies.

## Reproduction

Run [the script](../../../benchmarks/gpu_trial.py) in a private, disposable Kaggle Ubuntu GPU notebook with internet enabled. It downloads pinned code and Ollama, checks the Qwen digest, and runs the workload as an unprivileged user. It installs packages into the disposable notebook. Save the output directory. From the ForkOS repository root, run these commands with the downloaded output as RAW.

```bash
python -m benchmarks.gpu_report RAW REPORT
python -m benchmarks.audit_checks RAW
```

[Detailed results](gpu.json) include all three pairs and their time breakdowns.
