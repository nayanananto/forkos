# Does reversing the hypotheses change the decision?

**All eight pairs produced the same decision in both orders. Every decision was a hold.** The run provides no evidence that the model can choose the same effective intervention after an order reversal.

[Interactive replay and order check](ForkOS-Blind.html) · [Exact model calls](prompts.json) · [Measurements and all replay estimates](summary.json) · [Live timings](calls.csv)

## Design

Private Kaggle version 13 used commit `d71eb17` and Qwen3 14B on Tesla T4 hardware. PostgreSQL served large reports through a web API while FFmpeg encoded video. The two controllers saw the same streams, starting settings, constraints, 44 windows and budget of four corrective changes per incident. The assisted arm escalated after two failed adaptive changes. CPU and memory are measured for managed services only. The earlier [probability evaluation](../pointwise/README.md) is a separate experiment.

Qwen nominated two actions from the existing menu. It then forecast all five metrics for each action in a separate, stateless call. Neither evaluation included a position label, the competing action, its forecast, a reference fix or a recommended setting. The model saw the current objective, control manual, past observations and available evidence from this incident. No weights were updated.

ForkOS used the existing mixed-workload violation function to compare the forecasts. Each missed limit contributes the distance from the target divided by the larger of the target or one. The score is the predicted reduction in the sum. Only a unique positive winner can be tried. Equal scores and a lack of predicted improvement both yield a hold. This is a deterministic comparison of model forecasts. The model does not choose from an ordered menu during evaluation.

## Live sessions

All memory figures are workload PSS in MiB. The ceiling was 310 MiB. Final figures are medians of the final five windows. A recovery required all five constraints to pass in every one of those windows.

| Stream | At diagnosis | Qwen forecast for three threads | Qwen forecast for disabled caching | Adaptive final | Assisted final |
| --- | ---: | ---: | ---: | ---: | ---: |
| 32 | 437 | 437 | 437 | 589 | 590 |
| 182 | 439 | 439 | 439 | 590 | 592 |
| 683 | 439 | 439 | 439 | 589 | 589 |

All six live forecasts reproduced the five current measurements exactly. The two scores were zero in every review. The adaptive controller continued after each hold. Neither controller recovered in any of the three trials. No model action was applied, so learning from a failed model action could not be measured. The healthy control passed 44 of 44 windows without a review. All nine live model calls completed.

## Matched order checks

After all live work, the same model evaluated both candidates again in A-B and B-A order using four fresh calls per case. Five of the eight inputs came from the earlier position test. Those inputs carried no answer, later result or case identifier. The other three came from this live job. The replays did not change any Linux setting.

| Inputs | Same final decision | Same two scores | Same full forecasts | Holds in both orders |
| --- | ---: | ---: | ---: | ---: |
| Current sessions | 3/3 | 2/3 | 2/3 | 3/3 |
| Previous reviews | 5/5 | 5/5 | 4/5 | 5/5 |
| Total | 8/8 | 7/8 | 6/8 | 8/8 |

All 32 replay calls completed. Thirty returned the current values unchanged. One forecast changed memory from 439 to 465 MiB for three threads, which made the predicted violation worse. One changed FPS from 34.8 to 35, remaining above the minimum. Neither forecast made a positive intervention win. Repeating inference can vary, so the two differences alone do not show that order caused them.

This is a small test of one workload family. The earlier joint reviewer had changed all five choices when proposals swapped positions. Both new scoring methods avoided that behavior on these inputs by abstaining. A stronger test needs cases with positive decisions, alongside explicit reporting of the abstention rate.

## Reproduce the report

The archive includes the executed script and source, the seven live logs, replay log, inference timing records and previous inputs. From the extracted folder run the following command with Python 3.10 or newer.

```sh
python -m benchmarks.blind_report RAW REPORT --frozen-reviews frozen.json
```

The verifier checks the model, input order, identical evidence across candidates, numeric scores, applied configurations and measured targets. See the [protocol](../../benchmarks/HYPOTHESES.md).
