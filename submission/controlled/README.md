# Can Qwen select a working configuration from real measurements?

Qwen proposed a working change in all three incidents. With separate votes it approved that change once and rejected it twice. A second test presented both anonymous results together. Qwen then picked the working configuration in all six replays. Only the live votes could affect Linux.

[Interactive results](ForkOS-Blind.html) · [Exact live prompts and responses](prompts.json) · [Measurements and replays](summary.json) · [Live timings](calls.csv) · [Protocol](../../benchmarks/CONTROLLED.md)

## What ran

Private Kaggle version 14 ran commit `aafcc405d648262f7234d058dfdbf5667d9ccc71` on a Tesla T4. The model was Qwen3 14B with temperature 0 and thinking disabled. It took 104.11 seconds to activate. All 9 live calls and 18 replay calls completed. We used the [previous workload](../../benchmarks/BLIND.md), the same adaptive controller and three seeded request streams. We gave each controller 44 windows per stream. The paired tests and one healthy run produced 308 windows on one VM.

A private PostgreSQL database served 40,000-row reports through an HTTP API while FFmpeg encoded video. The targets were at least 28 FPS, API p95 at most 125 ms, CPU at most 85%, workload memory at most 310 MiB and zero request errors. CPU and memory cover the services and exclude inference and the supervisor.

The adaptive controller first tried two corrections. Qwen then saw recent measurements, the control reference and the available actions. It nominated both changes without a scenario label, earlier benchmark results or a suggested remedy. Linux tested each change from the same settings, clearing the API response cache and restarting the same request sequence. Four warmup windows preceded two measured windows. The API and PostgreSQL stayed live, so their internal state could still vary. The trials and two adaptive corrections used four exploratory changes. Restoring settings and deploying a winner required additional writes.

After both tests ForkOS restored the original settings and confirmed that the problem persisted. Qwen assessed each result in a separate call using just the limits and raw readings. It received no setting name, pass label or score. A single approval triggered deployment. An ambiguous vote kept the current settings at that decision. Linux continued sampling throughout. A recovery required all five final windows to pass on the verified model configuration.

## Live results

Memory is the median sampled PSS across the final five windows. The cache setting controls the API response cache. It does not disable PostgreSQL or Linux caching.

| Seed | Temporary settings in execution order | Qwen's choice | Adaptive | With Qwen | Final passes with Qwen |
|---|---|---|---:|---:|---:|
| 32 | `threads=3`, `cache=0` | Hold | 590 MiB | 586 MiB | 0/5 |
| 182 | `cache=0`, `threads=3` | `cache=0` | 591 MiB | 153 MiB | 5/5 |
| 683 | `preset=veryfast`, `cache=0` | Hold | 591 MiB | 583 MiB | 0/5 |

Adaptive recovered in 0 of 3 incidents. The assisted controller recovered in 1 of 3. In the successful pair, CPU rose from 12.9% to 27.8% and API p95 rose from 34.28 ms to 47.23 ms. The assisted arm still delivered 35.0 FPS with no request errors. It requested help 21.76 seconds into the session, deployed the change at 63.38 seconds and verified it at 67.46 seconds. The healthy control met every limit in all 44 windows and never requested a model review.

## Where the model went wrong

The only tested setting to pass every limit in both measured windows was `cache=0`. Qwen correctly rejected every failing setting. Twice it rejected the working setting because it reported an API p95 violation. The observed values were 47.31 and 45.96 ms for seed 32 and 44.43 and 49.73 ms for seed 683. All four values were below 125 ms. The supervisor preserved both mistakes.

## Does order matter?

After the live runs, Qwen reviewed the three measurement pairs in both orders. Separate votes selected the working configuration in 2 of 6 replays. A direct choice between anonymous X and Y with a hold option selected it in 6 of 6. Both methods kept the same choice when order reversed in each of the three pairs. These were decision replays on three fixed examples. The direct choices made no live changes.

These results show a difference between two decision formats on this workload. They do not establish global optimality, an advantage over a numerical check of the same measurements, or reliable recovery on other workloads. The comparison also gives the assisted arm extra resets and writes. A follow-up could run the direct choice live on new seeds and compare it with a numerical selector using the same proposals and measurement budget.
