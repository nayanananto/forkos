# Qwen on the ForkOS live Linux workload

[Live runs and independent audits](https://github.com/nayanananto/forkos/actions/runs/51510909224) · [First activation tests](https://github.com/nayanananto/forkos/actions/runs/51511833321) · [All 60 calls](calls.csv) · [Detailed results](comparison.json)

**Qwen3 14B made better proposals on the manual 150 FPS task. Qwen2.5 3B reached verified performance sooner.** Each model ran on three fresh Ubuntu runners. Both used four CPU threads, a 4,096-token inference context and the same two-stage review and workload. The models belong to different generations. Hardware varied across hosted runners. These six trials do not isolate the effect of parameter count.

| Median or count | Qwen2.5 3B | Qwen3 14B |
|---|---:|---:|
| First activation on a separate runner, excluding download | 2.56 s | 10.08 s |
| First live chat load, reported by Ollama | 2.44 s | 19.57 s |
| Prompt evaluation per call | 5.93 s | 22.87 s |
| Output generation per call | 3.18 s | 7.10 s |
| Generated tokens per second | 9.11 | 2.15 |
| Completed calls | 33/33 | 27/27 |
| Verified model proposals for the manual 150 FPS goal | 0/3 | 3/3 |
| Time to verify 150 FPS, including fallback | 74.37 s | 107.19 s |
| Verified model proposals for the automatic 100 FPS goal | 3/3 | 3/3 |
| Verified model proposals for the automatic 140 FPS goal | 3/3 | 3/3 |
| Time to verify 140 FPS with hybrid control | 44.34 s | 89.05 s |
| Time to verify 140 FPS with feedback alone | 23.05 s | 22.98 s |
| Follow-up windows meeting every target in 140 FPS hybrid trials | 15/15 | 15/15 |

In the manual test 14B selected the 180 FPS input ceiling on its first attempt every time. The smaller model suggested caps below the target, revised once on each runner and needed feedback control. This explains the six extra inference calls. At 140 FPS both models selected the same 180 FPS ceiling. Each hybrid run needed three corrective updates. Feedback alone used four. At 600 FPS both models offered inadequate changes. The supervisor enforced the lab ceiling and reported the target as unmet. All six sessions recovered when the operator restored balanced goals.

## Timing and limitations

The 300-second deadline applies per call. A review may use separate diagnosis and ranking calls with a 600-second overall deadline including revisions. The slowest 14B call was 92.64 seconds. One two-call review lasted 174.31 seconds, exceeding the earlier 150-second review deadline. The older timed-out experiment used a different prompt and controller. The result cannot establish that the longer call timeout alone fixed the issue.

The empty warmup response contained no Ollama duration fields. A separate six-run check measured wall time from the first local activation request to its response after downloading the model. The live chat load row uses the first chat's load_duration after warmup. The live configuration differs from the warmup configuration. These are separate measurements. Per-call medians include language classification, diagnosis, ranking and retries. Generation speed is eval_count divided by eval_duration in seconds. Independent medians do not add up to total latency. The two model sizes received different numbers of retries and generated different response lengths. The CSV preserves the individual counts and timings.

## Reproduce the summary

Extract the six live artifacts into LIVE and the six activation artifacts into COLD, preserving folder names such as 14b-live-1 and 3b-cold-2. From the repository root run

```bash
python -m benchmarks.model_comparison LIVE REPORT COLD
```

The comparison workflow is separate from routine dashboard CI. Its longer deadlines and four-thread setting are enabled only for the experiment. The interactive app keeps its previous defaults.
