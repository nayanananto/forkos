# Can Qwen3 14B recover when adaptive feedback fails?

**No recovery in either experiment.** With extra time and warmed text generation, Qwen completed all 12 inference calls across three assisted sessions. Every diagnosis picked the encoder preset. The API process alone exceeded the entire workload memory limit at the first review in trial 1.

- [Extended comparison with control experiment](extended/ForkOS-Blind.html)
- [Initial comparison](ForkOS-Blind.html)
- [Extended model inputs and structured replies](extended/prompts.json)
- [Initial model inputs and structured replies](prompts.json)
- [Method and success criteria](../../benchmarks/BLIND.md)

## The workload

The old API kept small sales totals in its cache. In this trial, a request returned a real binary PostgreSQL export of 40,000 rows and five integers per row. Each exported body occupied 1,680,021 bytes. The HTTP client checked its length, framing and endpoint records. At capacity, 256 distinct payloads occupied about 410 MiB before counting other memory. The workload PSS limit was 310 MiB.

The existing adaptive controller always chooses the largest allowed cache during corrections. The experiment deliberately tests this assumption. It does not estimate performance on random Linux problems.

FFmpeg encoded 960 by 540 video while the client offered 18 requests per second. In each scored sample, the service needed at least 28 FPS, API p95 at most 125 ms, measured CPU at most 85%, PSS at most 310 MiB and no request errors. PSS includes the measured HTTP worker, database backends and encoder. The supervisor and local model are outside those limits.

## What was blind

Both arms used the same initial profile and the existing adaptive algorithm. After two unsuccessful feedback changes, the assisted arm could replace the remaining two corrections with independent model decisions. The supervisor checked one change at a time. After two failed samples, it rolled the change back. A second diagnosis could use the previous failed trial. All sessions began with empty application caches and separate histories.

The controller code in adaptive.py and the model client and prompts in model.py match the pre-experiment revision bf97992. The new telemetry exposed per-service PSS, CPU, report count, response bytes, cache hits, entries and SQL counts. Qwen received the limits, recent observations, standard local control reference, available actions and its own history. It did not receive the scenario name, experimenter diagnosis, baseline result or a recommended setting. Both model calls were structured. Diagnosis named a control and ranking selected a value for that control. Choosing the wrong control restricted the choices in the second call.

## Initial trial

The 26-window experiment used revision aa6c562. Both arms failed all three high-cardinality streams. The first assisted run ended with the initial diagnosis still pending. In the second, the proposed input cap of 55 was applied just as the session ended, so there was no post-change sample. In the third, Qwen chose input caps of 55 and 85 FPS in turn. Both were measured, failed and rolled back. The short observation limit made the first two runs inconclusive about the decisions themselves.

## Longer replication

The replication used revision 8ee87f2, on another Kaggle T4 session with the same three seeds and the same scoring limits. We increased the observation period to 44 windows and warmed the first generation with a generic request to reply with OK. Model activation took 104.38 seconds and generation warmup took 77.11 seconds. Both preceded the timed trials.

| Seed | Adaptive final PSS | Assisted final PSS | Model changes attempted | Verified recovery |
|---|---:|---:|---|---|
| 32 | 594 MiB | 592 MiB | medium, fast | No |
| 182 | 591 MiB | 592 MiB | medium, fast | No |
| 683 | 589 MiB | 592 MiB | medium, fast | No |

PSS values are medians of the final five windows. Each of the six model-selected changes was applied, measured and rolled back. All six stressed sessions ended with zero passing samples out of the final five. No HTTP errors were recorded. The eight-key control stayed healthy at a final median of 193 MiB and triggered no model call.

At the first intervention in trial 1 the model saw 439 MiB of workload PSS. The per-service snapshot showed 356.65 MiB for the API, 45.38 MiB for PostgreSQL and 37.37 MiB for video. Even removing all video memory at that instant would have left the system over budget. Qwen selected the encoder preset on both attempts. These are observed choices, with no claim about private reasoning.

## Independent check after the model trials

Only after the final blind session, a separate controller-free process replayed seed 683 on the same VM. The operator script changed one field and then reversed it. The processes, video settings and SQL pool stayed fixed throughout.

| Cache capacity | PSS | CPU | API p95 | SQL queries per window | FPS | Final windows passing |
|---|---:|---:|---:|---:|---:|---:|
| 256 | 480 MiB | 10.5% | 45.44 ms | 9 | 35.0 | 0/5 |
| 16 | 178 MiB | 26.5% | 51.09 ms | 35 | 35.0 | 5/5 |
| 256 again | 488 MiB | 10.7% | 43.34 ms | 10 | 34.9 | 0/5 |

Results are medians of the last five samples in each stage. The shorter control stages ended before the cache filled completely. Reducing capacity traded additional SQL work and CPU for lower memory use. The intervention identifies a feasible setting in this workload. It does not count as an agent success or establish the optimal capacity.

## Verification

The evidence package includes the two source bundles, exact private job scripts, 14 session logs, post-test measurements, generation timings and GPU samples. From the extracted package with Python 3.10 or newer, run

```bash
python -m benchmarks.blind_report INITIAL SHORT
python -m benchmarks.blind_report RAW REPORT
```

The auditor checks the model digest, hashes of both system prompts, observed inputs, application of the model's actual proposals, stable services, final windows, and the single-field post-test control. See [extended metrics](extended/summary.json) and [per-call timing](extended/calls.csv). From the repository, build new private Kaggle scripts with `python -m benchmarks.parallel_job --blind-exports trial.py` or `python -m benchmarks.parallel_job --blind-extended trial.py`.
