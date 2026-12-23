# ForkOS mixed Linux workload

Can a controller adapt when an encoder, HTTP API and database share one machine? This is a separate CLI experiment. It does not start or change the ForkOS dashboard. Use disposable GitHub Actions Ubuntu runners. The setup script creates a private, temporary PostgreSQL cluster. Never point the fixture at an existing database.

## What actually runs

Each 4-vCPU VM runs six policies, including both the original and the revised independent agent. The two planners are adjacent in the schedule and alternate which one goes first. The other five policies retain their relative order from the original benchmark. See the [paired exploration results](EXPLORATION_RESULTS.md). A Python aiohttp server on loopback answers range-sum requests from a scheduled client. On each miss it queries a private PostgreSQL table with 800,000 synthetic sales records. The client checks the answer analytically. A wrong sum aborts the test. At least every 25th measured request uses a fresh key. The test also runs a real FFmpeg x264 encoder on a generated 1280 × 720 input with CRF 23. The encoded stream goes to /dev/null. Size is estimated from FFmpeg progress counters. This measures throughput and bytes, without a perceptual quality score.

For each trial the evaluator starts the services, warms up for one second, then schedules four seconds of requests. PostgreSQL remains up across trials. The pool, response cache, video process, client, temporary files and synthetic pressure processes are fresh each time. Measurements use the central FFmpeg progress interval. API time includes queuing from the scheduled arrival through receiving the answer. CPU and sampled proportional memory cover the client/API, active DB connections, video and pressure workers. They exclude unrelated processes, idle DB infrastructure and model inference. CPU accounting extends through draining outstanding requests. The total time column includes inference, probes, shutdown and checks. Model downloads and VM provisioning are excluded.

The workload pauses between probes, including during inference. This experiment measures configuration selection between batches. It does not measure service availability during continuous online inference.

## Matched schedules

| Phase | Scheduled requests/s | Live pressure | Min encode fps | Max HTTP p95 ms | Max CPU % | Max PSS MiB | Max KiB/frame |
|---|---:|---|---:|---:|---:|---:|---:|
| CPU contention | 35 | Two CPU workers | 95 | 20 | 86 | 420 | 23 |
| Database traffic | 120 | Large range sums on recurring report keys | 160 | 12 | 82 | 415 | 16 |
| Memory and writes | 65 | One CPU worker, 280 MiB resident and a synchronous writer | 115 | 17 | 78 | 505 | 23 |
| Combined load | 95 | One CPU worker, 225 MiB resident, writes and larger sums | 110 | 15 | 82 | 475 | 23 |
| Light load | 30 | No extra workers | 75 | 20 | 94 | 420 | 24 |

No HTTP timeouts are allowed. Pressure is bounded to the test VM. The memory allocation and writes do not demonstrate system-wide exhaustion or disk saturation. The first four phases are shuffled by seed and the light phase is last. The combined phase was held out of the development pilot. The applications and actuator interfaces are known. The demand sequence, load labels and generator inputs are hidden from decision makers. Limits were chosen after the single-VM instrumentation pilot. These are synthetic targets, not production service commitments.

Every policy starts with 3 threads, fast preset, a database pool of 2, caching off and nice 0. The evaluator carries a selected profile into the next phase only when both independent checks pass. Otherwise the entry profile is retained. Each policy has separate state. Order rotates by phase and runner. A seed fixes request keys, schedule and model sampling seeds. Hardware noise and changing entry profiles mean two policies can observe different measurements on matched inputs.

## Decision rules

- **Fixed** keeps the shared initial application settings under the standard Linux scheduler. This is a fixed control, not a claim about every application's defaults.
- **Traditional** is a hand-written feedback controller. It estimates CPU headroom, adjusts threads and preset, reacts to latency with cache or pool changes, and searches adjacent legal values after repeats.
- **Bayesian** explores a discrete grid, starting with a seeded random candidate. It then fits a Gaussian process to normalized violation loss and minimizes a lower confidence bound. Its search budget here is very small.
- **Original Qwen** makes every proposed change. Qwen3 14B runs locally via the pinned Ollama runtime. It receives current goals, legal values, field definitions and the measured history of the present phase. The field lookup reads local descriptions and FFmpeg help through MCP. It receives no scenario names, reference outputs, future phases, examples, feedback rules, target settings or other controllers' trajectories. The evaluator calls the MCP actuator only after schema and bounds validation. There is no automatic repair of a model decision.
- **New Qwen** also selects every actuator itself. The move map exposes the value of every choice. Each legal combination is reachable. It can use up to two of its own earlier episodes.
- **Hybrid** starts with the same feedback rule. It may call Qwen once after the first correction makes less than 10% progress or two corrections have failed. Qwen gets that policy's own measured trials with no labels for the proposer or suggested next move.

Each adaptive policy has up to three proposals after the entry probe. Invalid and repeated proposals spend a slot. Search ends at the first clean probe. When all attempts miss, the best measured configuration still receives two checks. The common loss sums relative violations plus error count. All checks use fresh streams held out of the search. Both checks must satisfy all six limits. Repeating the initial configuration is allowed as the final choice. A successful phase with no call is not a model success. The independent agent and hybrid are separate comparisons against the same feedback method.

## Exploration and memory

The same search method applies independently to each ordered control. Hold keeps its value. A lower or higher move explores the unmeasured boundary in that direction. Once the boundary is known, the move covers a gap far from tested levels. Other levels remain directly accessible. Every response token includes its actual actuator value in the revised protocol. The model selects a full combination. The actuator validates and decodes that choice without repairing it or choosing a replacement based on application rules.

The first phase starts with empty history. At phase completion, the evaluator stores the measured entry state, limits, and all settings proposed by that planner that actually ran, including unsuccessful attempts. A measured proposal carries its two independent checks if it was selected. No untried ideas enter memory. Each subsequent call receives up to two earlier episodes ranked by distance between measured entry states and goals. The ranking uses the sum of absolute differences divided by the larger absolute value or one, whichever is largest, for each metric and limit. Similarity ignores success, workload labels and phase numbers. The current phase has a separate trial history.

Each VM and policy has its own memory. CI step boundaries reconstruct it only from that VM's previously completed rows. The hybrid policy can observe its own current numerical attempts. Its archive includes only its own executed model choices. No agent can retrieve another policy's history or the previous GitHub run. Only the offline evaluator knows the input index. Both independent agents use the same model digest, temperature, per-slot sampling seeds, field reference, budget and verification rules.

The independent auditor rebuilds the retrieved history from prior measurements and compares it with every recorded prompt. The decision CSV distinguishes access to history, reuse of an exact configuration and selection for verification. An exact match can happen by chance. Neither a match nor a prompt containing an episode establishes that the model learned from it. This paired experiment tests the combined planner changes. Separate ablations would be needed to isolate memory from action encoding.

## Inspect and reproduce

See [.github/workflows/mixed.yml](.github/workflows/mixed.yml) for the hosted setup. The CI workflow runs on the experiment/mixed-memory branch when this workflow or benchmarks/mixed changes. It uses public model weights and no paid API. To repeat independently, choose new seed numbers in that workflow. Use an isolated disposable Ubuntu VM for each complete repetition.

The three checkpoint artifacts per runner contain cumulative traces. Use only the final through-5 folder for scoring. Read plan.json for execution order and trace.jsonl for observations, proposals, complete Ollama requests, predictions, timings, checks and carryover. The independent auditor recomputes scores, routing and request context and checks the measured settings against the original proposals. From the repository root, run the following after extracting one final artifact per folder.

```sh
python -m benchmarks.verify_mixed results/mixed-*-through-5 --out report
python -m pytest -q tests/test_mixed.py tests/test_explore.py tests/test_explore_audit.py
```

The auditor uses the standard library by default. Add --bayes with NumPy installed to replay the Bayesian choices too. Count one VM as one paired repetition. Checks and phases on the same VM share state. Report the difficult phases and the final light phase separately. Compare final reliability alongside wall time and actual calls. Any improvement here is specific to this application, hardware mix, proposal budget and target set.

For the two hosted runs, download each final artifact from GitHub Actions and unpack it into a folder named after the artifact inside the numeric run folder. Then rebuild the browser report and CSV tables.

```sh
python -m benchmarks.mixed_report 51255961792 51254198003 --out report
```

The first menu selects a run group. The VM, workload and controller selectors expose the measured settings, request latency, resource usage and result of each check. Expand a model call to read its original prompt and the model's prediction. The audit checks the pinned field reference, model version, control schema, request history, proposal selection, check streams and carryover. These checks validate recorded consistency. They cannot independently remeasure the original host.
