# ForkOS independent selection on Linux

**One paired recovery in three trials.** The adaptive baseline recovered in zero of three. The previous structured Qwen run also recovered in zero of three. The one successful live decision occurred when the cache hypothesis appeared first. The model chose the first displayed proposal in all five live reviews.

[Open the interactive report](ForkOS-Blind.html) and select Trial 2 to inspect the recovery. The buttons under each hypothesis show the actual before and after windows. [Original calls](prompts.json), [measurements](summary.json) and [live inference timings](calls.csv) are included.

## What changed

The first Qwen call proposed two experiments as before. A fresh second call received the same candidates without the original preference labels or predicted directions. It saw the limits, control manual, measurements and previous test results from this incident grouped by control. It identified a likely driver, predicted the effect of each action independently and chose one action or held. The supervisor validated the output and used only the chosen action. It supplied no fix, scenario name, seed, score or past benchmark result.

The review presented the first model's options in their original order for trials 1 and 3, and in reverse order for trial 2. We fixed this schedule before launch. The workload and its earlier results were known to the experimenter. The comparison with the previous run is descriptive.

## Live Linux results

Private Kaggle run 10 used commit `c3d326d`, Qwen3 14B and Tesla T4 hardware. Seven independent sessions ran for 44 windows each. FFmpeg encoded video as a web API served 40,000-row PostgreSQL reports. We retained the same inputs, controls and per-incident budget of four corrections. The assisted controller escalated after two unsuccessful adaptive changes. Verification required all five limits in the last five windows. CPU and proportional memory (PSS) cover the managed workload, excluding supervision and model inference.

| Trial | Adaptive PSS | Assisted PSS | Qwen's applied changes | Final passes |
| --- | ---: | ---: | --- | ---: |
| 1 | 590 MiB | 590 MiB | Threads 2 to 3, rollback, 2 to 4, rollback | 0/5 |
| 2 | 591 MiB | 152 MiB | Cache capacity 256 to 0 | 5/5 |
| 3 | 589 MiB | 590 MiB | Threads 2 to 3, rollback, 2 to 4, rollback | 0/5 |

The PSS figures are medians of each session's final five windows. Memory was the only breached target. The healthy control passed all 44 windows without an LLM review. All 10 live calls completed.

In trial 2, the API alone used 358.42 MiB at diagnosis against the 310 MiB total ceiling. The first call nominated both experiments. The reviewer attributed the problem to the API and chose to disable caching. PSS was 519 MiB in window 14 just before the change, then 151 MiB in windows 15 and 16. All 30 windows from 15 through 44 passed. The first intervention began at 21.83 seconds and verification occurred at 38.43 seconds, about 16.6 seconds later.

| Trial 2 final medians | Adaptive | Assisted | Target |
| --- | ---: | ---: | ---: |
| Workload PSS | 591 MiB | 152 MiB | At most 310 MiB |
| CPU | 11.9% | 25.5% | At most 85% |
| Video FPS | 34.8 | 35.0 | At least 28 |
| API p95 | 46.09 ms | 44.70 ms | At most 125 ms |
| SQL queries per window | 5 | 37 | Observed |
| Errors over session | 0 | 0 | Zero |

Disabling caching saved memory while using more CPU and issuing more queries. Both retries on the other streams received the failed test and tried another thread count. On both retries the reviewer predicted an increase while it identified a decrease as required. Both trials failed. The one recovery happened on the first model attempt, so it provides no evidence of learning from failed attempts.

## Matched order check

Kaggle run 11 used commit `71f35d4` to replay each of the five live reviews four ways. Only the display order of the proposals or the order of allowable actions in the JSON response schema varied. The same two actions were available and hold stayed last. The model received no live answers or subsequent results. No settings were applied in the replay.

| Change from the original review input | Changed decisions |
| --- | ---: |
| Neither order changed | 0/5 |
| Swap candidate presentation only | 5/5 |
| Swap JSON schema options only | 0/5 |
| Swap both | 5/5 |

Qwen chose the first displayed candidate in **20 of 20** calls. The reported driver followed that candidate as well. It identified the API in all ten replays where the cache change appeared first and video in all ten where the thread change appeared first. In the successful trial's replay, the same measured state led to a thread change when the thread proposal appeared first.

This demonstrates position sensitivity on these five inputs. It does not establish that Qwen reliably isolated the cause, learned from failed trials or improved on other workloads. These are repeated measurements of five decisions from three related streams. They cannot be counted as 20 independent workload trials.

## Reproduction

The [protocol](../../benchmarks/HYPOTHESES.md) records the live design and separate post-run check. The evidence archive includes both executed scripts and source bundles, raw logs and an offline verifier. After extraction, run the following command using Python 3.10 or newer.

```sh
python -m benchmarks.blind_report RAW REPORT --order-check ORDER
```
