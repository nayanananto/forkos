# Does Qwen benefit from exploring more settings and retrieving past trials?

The revised independent agent tried 34 distinct configurations across five VMs. Original Qwen tried 17. The revised agent passed 6 of 25 matched phases and the original passed 7. Both passed the same six phases. Their only disagreement was a database traffic phase on VM 19, where the original succeeded.

## Paired experiment

[Run with explicit target values](https://github.com/nayanananto/forkos/actions/runs/51255961792) used revision 0c06df6. Each VM ran the original independent agent, the revised independent agent, the hybrid and three numerical controls. All received the same workload order, limits, replay seeds and three-proposal budget for each adaptive phase. The original and new agents alternated which went first. Per-policy state was private. The comparison involves five machines with repeated measurements. It is too small to establish superiority from a one-phase difference.

| Policy | All phases | Under load | Light load | Model calls | Median elapsed per VM |
|---|---:|---:|---:|---:|---:|
| Original Qwen | 7/25 | 2/20 | 5/5 | 57 | 996.7 s |
| New Qwen | 6/25 | 1/20 | 5/5 | 58 | 1,290.7 s |
| Hybrid with new planner | 19/25 | 14/20 | 5/5 | 6 | 212.6 s |
| Traditional feedback | 18/25 | 13/20 | 5/5 | 0 | 123.1 s |
| Bayesian search | 7/25 | 2/20 | 5/5 | 0 | 147.0 s |
| Fixed | 5/25 | 0/20 | 5/5 | 0 | 84.3 s |

Each phase required two successful verification windows. All light phases passed with no model calls. The 684 live replays served 199,880 measured requests with zero HTTP timeouts. Inference runs between batches. Time includes the wait for inference. The experiment does not measure continuous availability while the agent thinks.

## Exploration and previous experience

- The median number of distinct configurations actually proposed and measured per VM rose from 8 to 11. The original and revised agents made nearly the same number of calls. The new agent used 88,824 reported input and output tokens versus 51,902 for the original.
- The new agent received its own prior experience on 43 of 58 calls. Seven proposals exactly matched retrieved settings. One of those seven passed verification. Access or an exact match alone cannot prove a memory effect. Both memory and the action representation changed.
- The new agent selected one encoder thread just once and used two or four threads on 43 of 58 proposals. In 15 of the 19 failed phases it exceeded the CPU limit on at least one check. Expanding the set of configurations did not resolve this recurring bottleneck.
- Hybrid made six calls. None of the six proposals became the final checked profile. Hybrid passed twice where traditional feedback failed, on VM 17 under memory and write load and VM 20 under combined pressure. Neither phase used a model call. Traditional feedback passed once where hybrid failed. Earlier choices and timing differences can affect later phases. The evidence does not establish an extra success from Qwen.

### Example from VM 18

During CPU contention the new agent tried 4 encoder threads, veryfast, 4 database connections, 64 cache entries and nice 5. CPU consumption exceeded the ceiling. Under a later database load the same settings appeared in memory. The model chose them on its first proposal. The entry state had HTTP p95 of 900.75 ms and 68.82 fps. Verification produced 6.12 and 6.34 ms with 218.61 and 214.30 fps, satisfying the full contract. The original Qwen also succeeded, after two proposals. The revised agent took 199.8 s on this phase and the original took 188.7 s. Fewer probes did not guarantee faster completion.

## Earlier run and limitations

[Relative move labels](https://github.com/nayanananto/forkos/actions/runs/51254198003) used revision 03e7e05. Each move had an explicit mapping in the prompt, but a prediction described moving from three threads to two while the selected lower action meant one. The revised protocol encodes the target in the structured token itself. Predictions are short, sometimes truncated or inconsistent captions. The validated action and measured result determine the score.

This first run is retained separately. Original Qwen passed 10/25, new Qwen 5/25, traditional feedback 22/25, hybrid 20/25, Bayesian search and fixed settings 5/25 each. One HTTP timeout occurred during a traditional search trial. The two runs used different machines with the same seeds. No experience transferred between them. The comparison uses bounded synthetic workloads and a small search budget. See [measurement and audit details](MIXED.md).
