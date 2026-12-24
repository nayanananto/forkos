# Independent hypothesis scoring with probability estimates

Private Kaggle version 12 used Qwen3 14B on Tesla T4 hardware and commit `da21015`. [Replay the measurements](ForkOS-Blind.html) or inspect [the exact messages](prompts.json) and [results](summary.json).

**All eight order checks agreed. All eight were holds.** This includes three fresh pairs and the five prior decision inputs, each tested with fresh calls in both orders. Both scores and all individual estimates matched across orders. No position-based tiebreaker was used. All nine live model calls and 32 additional calls completed.

| Trial | Baseline final PSS | Assisted final PSS | Forecast for three threads | Forecast for disabled caching |
| --- | ---: | ---: | ---: | ---: |
| 1 | 594 | 592 | 442 | 361 |
| 2 | 592 | 593 | 444 | 355 |
| 3 | 594 | 591 | 441 | 370 |

Units are MiB. The final columns show Qwen's independent estimates at diagnosis. Final PSS is the median of the last five windows. The limit was 310 MiB. All three forecasts for disabling caching suggested some improvement. Every evaluation estimated zero probability of meeting all limits and 100 percent risk of a new violation, with 50 percent confidence. This produced two scores of -100 per decision. Under the predeclared rule a tie or a nonpositive maximum gives hold. The adaptive controller used the remaining attempts, and neither arm recovered in any stream. The healthy control passed all 44 windows without asking Qwen to intervene.

The stable estimates provide evidence about order sensitivity of these calls. A hold in every case leaves the order sensitivity of an actionable choice untested. The result motivated a separate follow-up to forecast each metric in its native units and compare the predicted normalized violation, using the existing workload objective. The first run is preserved regardless of the follow-up outcome.
