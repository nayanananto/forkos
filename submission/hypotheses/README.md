# Hypothesis test with free-text explanations

Private Kaggle run 8 used commit `519ff09`, Qwen3 14B on a Tesla T4 and seven independent 44-window sessions. The paired baseline and assisted controller both passed zero of three trials. The healthy control passed all 44 windows without calling Qwen. All 12 inference calls completed.

| Seed | Adaptive final PSS | Assisted final PSS | Trial 1 change in PSS | Trial 2 change in PSS |
| --- | ---: | ---: | ---: | ---: |
| 32 | 590 | 593 | +14 | +6.5 |
| 182 | 590 | 592 | +21.5 | +5 |
| 683 | 590 | 590 | +19.5 | +5 |

All values are MiB. Final values are medians of the last five windows. Changes compare the two decisive post-change windows with the last pre-change sample. The workload was changing, so these differences alone cannot establish a causal effect.

Qwen selected video in all six diagnoses. It tried three encoder threads, then four after rollback to two. All six predictions called for a decrease in PSS and all six measured increases. The second review in every run received the first failed experiment. Qwen listed cache as an alternative on retry but never tested it. In trial 1 the first review already showed API PSS of 354.04 MiB and video PSS of 37.18 MiB against a total cap of 310 MiB.

The free-text fields accepted single labels such as `pss_mib`. These do not specify testable explanations. One generated note even claimed an improvement before execution. Only worker readbacks and telemetry count. The report preserves the original replies. A separate follow-up changes the output contract to require measurable predictions for both candidates. This run remains a failure.

Open [the interactive replay](ForkOS-Blind.html), [the exact messages](prompts.json) or [the measurements](summary.json). The [protocol](../../benchmarks/HYPOTHESES.md) was fixed before launch. This small study cannot establish whether a different workload or a different model would benefit.
