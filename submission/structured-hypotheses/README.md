# Could Qwen diagnose an unfamiliar Linux workload?

**No paired recovery in three trials.** The adaptive controller and the assisted controller both missed the 310 MiB workload memory cap. Qwen generated a plausible alternative on every review but never tested it. All three retries received the first experiment's actual result.

[Open the interactive replay](ForkOS-Blind.html) to compare the controllers, select a trial and jump to the readings before and after each change. The [exact model messages](prompts.json), [measurements](summary.json), [inference timings](calls.csv) and [protocol](../../benchmarks/HYPOTHESES.md) are available separately.

## What was measured

Private Kaggle run 9 used commit `bb48b0f` and Qwen3 14B on Tesla T4 hardware. An HTTP API served binary PostgreSQL reports while FFmpeg encoded video. The model saw the current objective, the same control manual as before, recent measurements and the outcomes of its own trials. It received no trace IDs, workload name, earlier runs, reference fix or recommended settings. The experimenter knew the workload. The previous investigator intervention was excluded from the job.

Each controller had four corrections per incident. Qwen intervened after two failed adaptive corrections. In each review, it proposed two service-level predictions and selected one experiment. Two consecutive misses triggered rollback. We required all five targets in the last five of 44 windows. Sessions started independently. The second pair ran in the reverse order. The separate healthy stream passed 44 of 44 windows with zero reviews.

| Stream | Adaptive final PSS | Assisted final PSS | First experiment | Second experiment |
| --- | ---: | ---: | --- | --- |
| 32 | 591 | 591 | 529 to 542, 551 | 562 to 567, 567 |
| 182 | 591 | 592 | 523 to 539, 551 | 565 to 570, 570 |
| 683 | 589 | 595 | 532 to 545, 558 | 563 to 571, 571 |

All figures are MiB. Final values are medians of the final five windows. Each experiment shows the last pre-change sample and two subsequent samples. The workload kept changing during inference. The differences alone cannot establish causality. Memory was the only missed target in all six sessions. The 28 FPS minimum, 125 ms API p95 maximum, 85% CPU ceiling and zero-error requirement held. The CPU and memory metrics exclude inference and supervision.

## What the agent did

- In the first review of trial 1, the API alone used 357.87 MiB. Video used 36.42 MiB. The model predicted that three encoder threads would increase memory and disabling the API cache would decrease it. It chose three threads despite the memory ceiling.
- In every trial, Qwen selected three threads, rolled back to two under supervision and tried four. All six changes rolled back. One of six predicted directions matched the measurement. The model proposed disabling the cache in all six reviews, but it predicted an increase in memory for that alternative in five reviews. The actual effect of disabling the cache was never measured here.
- A [separate prior experiment](../blind-exports/extended/summary.json) varied capacity from 256 to 16 and back to 256. Median workload PSS was 480, 178 and 488 MiB, respectively. This supports testing cache capacity. It does not establish that disabling the cache would pass all targets here.
- The 12 model calls completed. The median wall time per call was 5.43 seconds. A review used two calls. The initial model activation took 108.19 seconds outside the measurement windows. No timeout explains the result.

The [free-text version](../hypotheses/README.md) also achieved zero recoveries. The structured replication fixed a validation problem where a label could pass as a testable explanation. The output contract now requires two distinct experiments with predicted effects. The model still favored the first proposal in all six reviews. These observations suggest testing order sensitivity and how the model handles failed predictions. They cannot establish why it chose the first option.

This is a known task family with three streams on one VM. The comparison is descriptive. The harness passes outcomes to the next review within an incident and does not update weights or transfer experience between independent trials.
