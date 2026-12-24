# Blind escalation test

Question. Can Qwen3 14B diagnose a failure on an unfamiliar Linux workload after the existing adaptive controller has tried two corrections?

The API previously cached scalar totals. In this test it serves real PostgreSQL binary exports of 40,000 rows through the loopback HTTP service. Each request also competes with the 960 by 540 FFmpeg encoder. The database is a private 800,000-row sales table. The request generator offers 18 requests per second. A request returns five integer fields per row. Every response is checked for the expected length, binary framing, and first and last records.

This is a deliberately targeted stress test. The current adaptive controller maximizes cache capacity, a reasonable preference for tiny values. Keeping many large query results resident can violate a memory budget. The controller and the model both have access to the existing cache control. Neither receives any rule for this workload.

## Method

- Keep the existing Adaptive algorithm and the model's two system messages, temperature, field definitions, allowed controls and safety checks unchanged. The same measurements, including service PSS, request volume and cache counters, are recorded for both arms. The model gets the standard local reference and evidence from its own session only. It receives no scenario identifier, example fix, baseline outcome, success label from another session or workload-specific tuning advice.
- Use full-size services, the generic API profile and the same limits throughout. Require at least 28 FPS, API p95 at most 125 ms, workload CPU at most 85%, sampled PSS at most 310 MiB and zero observed request errors in a window. Keep workload CPU and memory metrics separate from the supervisor and inference service.
- Run three pairs with seeded request streams 32, 182 and 683. Reverse the order in the middle pair. Use separate Linux processes, empty caches and fresh histories. Also run a negative control with just eight recurring keys and the same report size, limits and escalation policy in round two.
- Both arms start with adaptive feedback. After two unsuccessful corrections or exhaustion of applicable candidates, the escalation arm can ask the model to diagnose the failure and propose one change. The controller waits for that proposal while sampling continues. A trial that misses twice rolls back. A second model attempt can use the measured failure. Both arms get at most four corrections in total before exhaustion per incident, plus safety rollbacks. A new failure after verification starts a fresh incident.
- Run 26 complete windows per session, roughly 52 seconds. Do not stop at an early success. The primary outcome is meeting every limit in the final five consecutive windows. Count a model rescue only if both arms encountered sustained violations, the paired baseline did not recover, the first two adaptive corrections failed in the assisted run, and a validated model action was the last measured change before sustained recovery. Check the actual process configuration and telemetry. Do not count a model response alone.
- Record model inputs and structured outputs, the exact proposed and applied change, timestamps, CPU, FPS, memory, p95, request errors and GPU timings. Count holds, timeouts, wrong proposals and unsuccessful runs. Do not tune the prompt or goal after seeing outcomes.

## Separate extended replication

The 26-window job ended with one cancelled diagnosis and one model change on the last sample. Keep that job intact. Run the entire design again with 44 windows per session, on a fresh VM, using the same seeds, order, thresholds, model messages and action budget. Before measuring the sessions, warm text generation with a generic request to output OK. The warmup contains no operational data. Report both experiments separately.

After all blind sessions, start a fresh workload on the same VM with seed 683 and no controller or model. Hold the encoder and pool fixed at the first review configuration. Start with 256 cache slots for 13 windows, change only capacity to 16 for eight windows and restore 256 for 13 windows. Keep serving the same stream throughout. Report the final five windows of each stage and check for a reversible effect. This is a post-test intervention chosen by the experimenter. No model receives this control or its outcome.
