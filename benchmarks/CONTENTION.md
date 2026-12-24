# Contention trial protocol

We compare the existing parallel Qwen3 14B controller with constraint-aware feedback alone. A third arm adds parallel Qwen review to the new controller to measure the incremental effect of inference. Model prompts, allowed actions, sampling rules and the four-correction budget remain fixed. Both feedback algorithms can change multiple controls at a time. A model proposal can change one validated field. There is no model-driven priority parsing in this comparison.

Each of the three rounds rotates the starting arm by one position. Each arm gets a new Linux session, three warm-up samples and the same four phases. A phase runs for 12 full sampling windows of approximately two seconds. Changing a phase applies a new profile and goal together. The HTTP client repeats the seeded key stream from an empty application cache. It remains active during changes, so counts can differ. All sessions share one host and a loaded model. There is no training across arms.

| Load | Focus | Min FPS | Max API p95 (ms) | Max CPU (%) | Max PSS (MiB) | Offered requests/s | Extra workers |
|---|---|---:|---:|---:|---:|---:|---|
| Reference | API | 140 | 28 | 80 | 540 | 18 | None |
| Pipeline | Balanced | 92 | 40 | 84 | 215 | 110 | gzip and one CPU job |
| API surge | Video | 72 | 22 | 30 | 195 | 110 | None |
| CPU pressure | Video | 44 | 45 | 66 | 205 | 18 | Two CPU jobs |

The request error limit is zero in every phase. CPU and PSS cover the measured services, encoder and load workers. Model and supervisor costs are outside these limits. A pipeline request draws from 128 recurring keys with a colder key every ninth request. The API surge uses 36 recurring keys. The full workload uses 960 by 540 video, 800,000 sales rows and 40,000 rows per SQL range.

## Scoring defined before execution

The primary comparison uses the three new loads and reports the reference separately. For each phase measure time from acceptance through the second passing sample of the final uninterrupted passing sequence. Require at least three passing windows at the end. Charge 30 seconds if the controller does not settle within 12 windows or exceeds that deadline. Report failures and paired wins separately. Compute the mean charged time over all nine new-load episodes per controller. Lower is better. Report first verification time, count of passing windows, and applied model decisions separately. The final three windows also count toward the 12. A brief early success followed by instability must not win the comparison.

We will report all completed rounds, including misses, model cancellations and regressions. Running the same host repeatedly does not measure variation across machines.
