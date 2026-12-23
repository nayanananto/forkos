# Mixed Linux experiment results

The traditional controller had the highest pass count on the revised code. Adding Qwen did not produce an extra passing phase in any matched pair in that run. This is a result for the tested workload and proposal budget.

## Revised run

[Five GitHub Actions VMs, seeds 16–20, revision 726a25b](https://github.com/nayanananto/forkos/actions/runs/51245628815) ran FFmpeg, a PostgreSQL sales table and an HTTP API together. Each VM ran every policy. All five light phases passed for every policy. Two independent request streams had to satisfy all six limits. A phase, including both checks, counts once.

| Controller | All phases | Under load | Model calls | Median time for five phases |
|---|---:|---:|---:|---:|
| Fixed | 5/25 | 0/20 | 0 | 92.7 s |
| Traditional | 19/25 | 14/20 | 0 | 124.2 s |
| Bayesian | 7/25 | 2/20 | 0 | 150.8 s |
| Qwen alone | 7/25 | 2/20 | 58 | 1,296.1 s |
| Hybrid | 18/25 | 13/20 | 7 | 246.1 s |

| Demand | Fixed | Traditional | Bayesian | Qwen alone | Hybrid |
|---|---:|---:|---:|---:|---:|
| CPU contention | 0/5 | 5/5 | 1/5 | 0/5 | 4/5 |
| Database traffic | 0/5 | 3/5 | 0/5 | 2/5 | 3/5 |
| Memory and writes | 0/5 | 5/5 | 0/5 | 0/5 | 5/5 |
| Combined load | 0/5 | 1/5 | 1/5 | 0/5 | 1/5 |
| Light load | 5/5 | 5/5 | 5/5 | 5/5 | 5/5 |

**Search behavior.** Independent Qwen selected two or four encoder threads in 50 of 58 proposals. It never chose one. Traditional feedback used one encoder thread for all ten successful CPU and memory/write phases. CPU exceeded the limit in at least one check in 15 of the agent's 18 failed phases. No model calls failed validation. These observations suggest limited exploration. They cannot establish that thread count alone explains the difference.

**A useful correction.** On VM 20 under database traffic, independent Qwen lowered HTTP p95 from 35.99 to 3.47 ms on its first try. The output was 20.29 KiB/frame against a limit of 16. Its second change included switching from superfast to veryfast. Both new checks passed, at 11.0 and 10.9 KiB/frame. Traditional feedback solved the same phase in one proposal. The full phase took 149.5 seconds with Qwen and 21.2 with traditional feedback.

**Hybrid attribution.** Seventeen hybrid successes used no inference in that phase. The remaining success followed a model suggestion on VM 19 under database traffic. The suggestion reached 119.82 fps against a 160 fps goal. A subsequent feedback correction reached 236.0 and 235.52 fps in verification. Of seven consultations only one model proposal went directly to the two final checks, and it failed. Hybrid and traditional agreed on 24 of 25 outcomes, with one additional traditional success. The result does not isolate a causal effect of the model on that one difference.

## Earlier comparison

[Seeds 11–15, revision 5083485](https://github.com/nayanananto/forkos/actions/runs/51245312384) also completed on five VMs. Fixed passed 5/25, traditional 18/25, Bayesian 7/25, independent Qwen 9/25 and hybrid 18/25. A randomized unit test uncovered a possible request for five threads when stepping down from six. Five is absent from the control domain. The revised controller rounds down to a supported value. Offline replay reproduced all earlier recorded numerical decisions with the fix. The two runs used different hosts and seeds. Keep the results separate.

The [instrumentation pilot](https://github.com/nayanananto/forkos/actions/runs/51244518998) was excluded. Across the two full comparisons there were 1,096 workload replays and 319,580 measured HTTP requests, with zero request timeouts. See [design and offline verification](MIXED.md) for the controls and measurement boundaries.

## Scope

The agent saw its measurements, the limits and field definitions. It was given no incident label, solved example, future schedule or candidate from another controller. No model training was involved. The runner measures short, synthetic batches between decisions. It cannot establish how a continuously running service would behave during inference. The policies shared the same search limits and changing inputs, but feedback rules encode domain knowledge and three proposals provide little data for Bayesian exploration. A single matched phase difference on five VMs is too little evidence for a general ranking of hybrid and traditional control.
