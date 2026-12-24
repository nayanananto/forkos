# Competing hypotheses on the extended blind workload

This is a follow-up on a known benchmark. The experimenter knows the previous outcome. The inference endpoint receives neither the scenario nor earlier runs. The new decision procedure is generic and includes no service-specific recommendations.

## Protocol fixed before the run

- Repeat the extended protocol in BLIND.md on one fresh private Kaggle VM. Use the same model digest, neutral generation warmup, limits, worker, application code, adaptive controller and starting configuration. Retain 44 full windows per arm, paired streams 32, 182 and 683, reversed order in pair 2 and the healthy stream 0 after pair 2. Do not run the earlier investigator intervention or include its code.
- Start fresh each session. Allow four corrective experiments per incident. Escalate after two unsuccessful adaptive corrections. The conventional arm retains all four corrections. Continue sampling through inference and keep the same two-pass verification and two-miss rollback rules. Keep all failures, holds and timeouts.
- Both planner calls see the existing reference and observations plus up to four preceding windows of the same measurement fields. The model proposes two falsifiable explanations, then selects a test and a signed prediction. Every untried single-field action and hold remains available before safety screening. Never rank or prescribe actions on behalf of the model.
- Compare the prediction with the mean of the two decisive post-change windows relative to the last pre-change window. A matching direction alone does not establish causality or success. On failure return the claim, prediction, action, measured change and remaining violations to the next review. No model weights, prompts or thresholds change during the run.
- Primary outcome is a paired rescue as defined in BLIND.md. Require two sustained failures after adaptive corrections in the assisted arm, an applied model change and all five limits met in each of the final five windows while the baseline fails the final-five test. Report the healthy control separately. Report first-attempt and retry outcomes separately. A first-attempt success provides no direct evidence of learning from failed model trials.
- Compare to the earlier extended job descriptively only. This is a small repeat on one task family. The model is blind to the answer, but the workload is known to the experimenter. This cannot isolate the effect of the individual planner changes or demonstrate generalization to new tasks.

Build with `python -m benchmarks.parallel_job --hypotheses /path/to/private-job/trial.py` from a committed revision. The benchmark uses the `hypothesis` strategy of the production Director.

## Separate structured replication

The free-text job at 519ff09 failed all three pairs. The first stage allowed a label to pass as a sentence. This follow-up is exploratory and keeps the first result. It fixes the response contract before dispatch. Both candidates must specify a service (or uncertainty), a distinct executable action and a direction of change for a common metric. The model chooses the metric and both candidates from the original menus. The second call chooses between the model's proposals or holds. No free-form observation can report an unobserved measurement. A malformed response counts as a failure to propose.

The worker, adaptive algorithm, controls, measurements, experiment history, timing, model, streams, replication count and success rule remain unchanged. There are no workload-specific suggestions, exclusions, rankings or worked examples. No output of the earlier job is transmitted. This replication is reported separately regardless of outcome. There will be no further prompt changes or selection of runs based on performance.

## Independent selection follow-up

A new follow-up tests selection and exploration separately from changing the first diagnosis. Freeze the following design before submission. Retain the structured replication's diagnosis prompt, full first-stage action menu, worker and load, thresholds, matched streams, warmup, model, two calls per review, four-change budget and primary outcome. Record the result even if the model fails. No earlier log, intervention, workload-specific prompt, seed, expected action or example goes to the model.

The second call starts fresh. Present the two model-generated service and action pairs without their roles or forecasts. Present recent measurements, limits, the same field manual, setting history and the local evidence from prior attempts grouped by control. Ask the model to assess the required direction, likely contributor and each action's effect, then choose either action or hold. Preserve its actual decision including direction errors. Encourage exploration after failure without disabling a control, assigning a score, or substituting an action.

Present the candidates in generation order for pairs 1 and 3 and reverse the order for pair 2, following the existing arm crossover. Keep that order for retries. No pair identifier appears in the prompt. This checks for first-position choices. The design cannot estimate a causal effect of order. Compare the verified rescue count with the prior structured replication descriptively. Separate first tries from retries. Report whether the tested control changes after a failed attempt. A first-try success cannot demonstrate learning from a failed trial.

## Post-run position check

The live selection run is complete. It chose the first displayed option on all five decisions. The only success came in pair 2, where both display and output schema orders were reversed. To separate those two factors, repeat all five review inputs on the same model and generation settings on a fresh Kaggle VM. Include four variants per input in rotated order. Keep both orders unchanged, reverse both, reverse only the JSON schema's enum, or reverse only the displayed candidates. Keep hold last. Do not alter the text, telemetry, manual, available actions or earlier trial evidence. Transmit the exact review inputs without the previous answers or subsequent results.

Report unchanged-choice reproducibility, decision flips and agreement with the first listed action in each order. These are post-run decision probes with no Linux actions. They cannot add to the recovery count. Generate this job from the audited raw selection run with `python -m benchmarks.parallel_job --check-order RAW /path/to/private-job/trial.py`.
