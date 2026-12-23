# ForkOS · Live priorities for Linux

**One-line pitch**

Tell ForkOS which service matters most. It tunes a running Linux workload, shows when a local AI model intervenes and checks whether the change helped.

## Why we built it

Imagine a small video platform. People are browsing its website while the same machine encodes their videos. The operator wants the site to stay responsive and the videos to finish on time. Both jobs share the CPU. A fixed profile describes one trade-off, but the operator's priorities can change while a job runs.

We built a dashboard where an operator can change that trade-off in everyday language. Every decision has a visible source and a measured outcome.

## A two-minute walkthrough

1. [Open the recorded session](submission/ForkOS-demo.html) in a browser after downloading it. It uses a real GitHub Actions trace and works offline. The playback compresses time. To run your own workload, follow [the live setup](LIVE.md).
2. Select **Start**, then **Combined load**. Watch the web API, PostgreSQL and FFmpeg. The chart shows what the services delivered. The targets come from the active request.
3. Select **Auto intervention**. The operator asked to put the API first and maintain 100 FPS. Teal marks traditional control. After two unsuccessful corrections, purple marks the local model's review. Sampling continues while it works.
4. Select **Model response**, **Trial result** and **Dual target**. Expand the decision entries to compare the proposed action with the setting the worker actually read back. The **Verified** entry identifies whose settings passed twice.
5. Select **600 fps**, then **Unmet**. The lab can supply at most 180 frames per second. ForkOS reports the unmet goal. Select **Recovery** to see the result after the operator requested balanced performance again.

## How the system makes decisions

A FastAPI dashboard accepts English, Bangla and Banglish requests. A small parser handles explicit priorities and limits. A local Ollama model can classify ambiguous combinations of known priorities. The dashboard shows the interpreted targets. Operators can switch priorities during a session.

The supervisor calls a Linux worker over MCP. It uses a private PostgreSQL database, a web API and a synthetic FFmpeg video stream. Feedback runs first. Two missed samples trigger a correction. In hybrid mode, two unsuccessful corrections can trigger an automatic model review. The operator can also request one manually.

The model gets measurements, recent trials, retrieved reference text and the available settings. It first picks a control that may be limiting performance. A second model call ranks up to three untried changes. It sees all untried values for that control. The supervisor gives it no preferred value. The supervisor checks the proposals in order, explains any rejected preflight check and allows one revision. It can execute only an allowed setting. A failing trial rolls back after two misses. A priority change invalidates a pending review. Two consecutive good samples verify a configuration before the session can reuse it.

## Trial results

The [GitHub Actions test](https://github.com/nayanananto/forkos/actions/runs/51437474665) used [revision 9f61dd48](https://github.com/nayanananto/forkos/commit/9f61dd489d321e71d88b3ae95266c64d3b728b8f) and local Qwen2.5 3B. Three Ubuntu runners each ran an interactive workload and two fresh comparison sessions. This gave nine sessions in total. The worker recorded 405 sampling windows with 17,191 completed HTTP requests and 0 reported errors. The database and API processes kept their original IDs in each session.

In the comparison, the operator requested **Prioritize the API and maintain 140 FPS**. Both modes started from the same settings and had up to four corrective trials. The remaining goals were API p95 at most 28 ms, workload CPU at most 80%, workload PSS at most 540 MiB and zero HTTP errors. Runner 2 reversed the order. Each run continued for five windows after verification.

| Runner | Mode | Verified by | Seconds | Updates | Fields changed | Follow-up windows on target |
|---|---|---|---:|---:|---:|---:|
| live-1 | Traditional | Traditional | 23.34 | 4 | 12 | 5/5 |
| live-1 | Hybrid | LLM | 35.61 | 3 | 9 | 5/5 |
| live-2 | Hybrid | LLM | 60.55 | 3 | 9 | 5/5 |
| live-2 | Traditional | Traditional | 23.10 | 4 | 12 | 5/5 |
| live-3 | Traditional | Traditional | 23.02 | 4 | 12 | 5/5 |
| live-3 | Hybrid | LLM | 33.32 | 3 | 9 | 5/5 |

Median time to verification was **23.10 seconds** with traditional control and **35.61 seconds** with hybrid control. The medians were **4 and 3** corrective updates, respectively. Each update can change several fields. We count every changed field on every update after applying the initial profile. The timing includes model inference.

In the 140 FPS comparison, a model proposal led to the verified configuration in **3/3** hybrid sessions. In the separate interactive tests the model supplied the verified settings for **3/3** automatic 100 FPS reviews and **0/3** manual 150 FPS reviews. The traditional controller supplied the other verified configurations. All three sessions marked 600 FPS as unmet and recovered when the operator returned to balanced goals.

## How to interpret the result

**In all three pairs the model reached the target in one fewer update.** The median number of updates fell from four to three. The median number of fields changed fell from twelve to nine. Both dropped by 25%. Both modes met every target in all 15 follow-up windows per mode. Hybrid took 12.51 seconds longer at the median. For time-sensitive work, the traditional mode was faster in this experiment.

On runner 1, feedback had raised the input rate to 85 FPS. The model selected the input limit and proposed 180 FPS. The worker changed only that field. Traditional control used two more updates, first moving to 120 and then to 180. The difference is useful when reconfiguring a live encoder has a cost. This experiment counts changes. It does not measure encoder interruption costs.

The model also made errors. In the manual 150 FPS review on runner 1, it claimed a 55 FPS input could meet the target. The supervisor rejected that proposal before execution. The log preserves the error, the reason for the rejection and the subsequent feedback recovery.

The conventional controller already handles this workload well. Hybrid mode adds model inference time. The model's observation is a hypothesis. The safety check, measured trial and fallback are important because even a plausible suggestion can leave a goal out of reach.

The comparison uses our stepwise feedback controller. Linux scheduling is active in both arms. These measurements cover one synthetic workload on three hosted runners. The workload CPU and PSS readings exclude the dashboard and model. They cannot establish total machine cost, energy savings or a general speed advantage. A useful next test would compare a controller that understands the input ceiling directly, then repeat on unseen service combinations and measure inference CPU and memory.

## Evidence and reproduction

- [Measured summary for all nine sessions](submission/summary.json)
- [Live setup, example prompts and independent audit](LIVE.md)
- [Workflow that runs the services, comparison and log checks](.github/workflows/live.yml)
- [Earlier single-call diagnosis test](https://github.com/nayanananto/forkos/actions/runs/51435617297). The model supplied the verified configuration in one of three 140 FPS comparisons. The final version separates diagnosis and value selection.
- [Earlier three-run experiment](https://github.com/nayanananto/forkos/actions/runs/51433048059) and [recorded example from its second runner](web/recorded.html). The model contributed to two automatic 100 FPS outcomes. Feedback handled all three 140 FPS comparisons.
- [Earlier 14B CPU test](https://github.com/nayanananto/forkos/actions/runs/51430373901). The model timed out during live review, which is why we use the smaller model for the CPU demo.

Use the **ForkOS-review** artifact to download the report and a standalone dashboard. The **live-1**, **live-2** and **live-3** artifacts contain measurements, settings, model evidence and screenshots. The audit recomputes target violations and the two samples required for verification, checks the observed process IDs and compares the model proposals to the applied settings. It also tries eight deliberately corrupted copies of the data. The logs are for this private lab. Keep user instructions and personal data out of public recordings.
