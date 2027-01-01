# ForkOS

**AI Agent for Application Performance Optimization on Linux**

ForkOS helps you tune resource-intensive Linux applications. Set a performance target in plain language, and an LLM agent can propose changes based on measurements and documentation. ForkOS tests each change on the running workload and checks its effect on CPU use, memory and application performance.

[Run on Linux or WSL](LIVE.md) · [Explore the Performance Lab](PERFORMANCE.md) · [View experiment results](submission/controlled/README.md)

> Prioritize the API, keep latency below 125 ms and memory below 310 MiB.

## How it works

![ForkOS measures the workload, proposes a change using the LLM and retrieved documentation, applies validated settings through MCP tools, and uses the outcome to guide the next decision.](docs/tuning-loop.svg)

1. **Measure.** ForkOS records CPU and memory use alongside application metrics such as API response time, video frame rate and throughput.
2. **Propose.** In the Performance Lab, retrieval-augmented generation (RAG) gives the agent relevant passages from [runbooks](runbooks/linux.md) and technical documentation. The live dashboard provides a reference for the available controls and recent trial results.
3. **Apply.** The controller checks the proposed settings. Model Context Protocol (MCP) tools apply allowed changes to the workload and report the active settings.
4. **Verify.** ForkOS checks fresh measurements. It can keep the change, restore the previous settings or try another option within the trial budget.

## What can it tune?

| Interface | Example controls | How to use it |
| --- | --- | --- |
| [Live dashboard](LIVE.md) | FFmpeg threads and presets, API cache size, database query concurrency | Run the video encoder, HTTP API and PostgreSQL together. Change priorities while they run. |
| [Performance Lab](PERFORMANCE.md#linux-resources) | CPU quota, CPU weight, soft memory limit and supported I/O weights | Inspect a process or tune a workload in a dedicated Linux cgroup v2 scope. |

The live dashboard treats CPU and memory limits as targets. The Performance Lab can apply kernel resource controls to workloads you explicitly select. The model cannot run arbitrary shell commands.

## Try it

**Offline demo**

Download the [recorded dashboard](submission/ForkOS-demo.html) using **Download raw file** and open it in a browser. Select **Auto intervention**, **Model response** and **Trial result** to follow a decision.

**Live dashboard on Ubuntu**

Use a regular user account with Python 3.10 or newer, `venv`, PostgreSQL server binaries and gzip. Start Ollama locally, then run the following commands from the repository root.

```bash
python3 -m venv .venv-live
source .venv-live/bin/activate
python -m pip install -r requirements-live.txt
ollama pull qwen2.5:3b
python -m forkos.director
```

Open the [local dashboard](http://127.0.0.1:8770/control), choose **Hybrid** and click **Start session**. Once Linux connects, enter the example above and click **Apply**. If two corrections fail, the numerical controller asks the model for help. Expand **Settings applied** and **Verified** to see what changed and whether it worked.

The dashboard uses a temporary database and synthetic data. It runs locally without a cloud API key. See [Windows with Ubuntu on WSL](LIVE.md#windows-with-ubuntu-on-wsl) for the Windows setup.

<details>
<summary>View the dashboard</summary>

![ForkOS dashboard showing performance targets, controller activity and a model review](submission/handoff.png)

</details>

## Can the agent recover from high memory use?

In a separate experiment on Kaggle, a PostgreSQL-backed API served 40,000-row reports while FFmpeg encoded video. In three paired trials, the adaptive controller alone missed the memory target every time. With Qwen3 14B, it met all targets in **one of three trials**. The model proposed two settings per trial and reviewed their measured results separately.

![Median workload memory over the final five windows. Adaptive versus adaptive with Qwen, in MiB, was 590 vs 586, 591 vs 153 and 591 vs 583. Only the second assisted run met the 310 MiB limit.](docs/linux-trials.svg)

*Median workload memory over the final five measurement windows, excluding the model and controller.*

In trial 2, Qwen chose to disable the API response cache. Median memory use fell from 591 MiB in the baseline to 153 MiB in the assisted run. CPU usage rose from 12.9% to 27.8%, and API p95 latency rose from 34.28 ms to 47.23 ms. Both stayed within their limits.

Qwen proposed the same fix in the other two trials but incorrectly reported a latency violation and rejected it.

[Full results and limitations](submission/controlled/README.md) · [Trial protocol](benchmarks/CONTROLLED.md) · [Interactive replay](submission/controlled/ForkOS-Blind.html) · [Model inputs and decisions](submission/controlled/prompts.json)

## Explore the repository

- **Implementation** · [Live controller](forkos/director/session.py), [Linux worker](forkos/director/worker.py), [performance agent](forkos/performance_agent.py), [retrieval](forkos/guidance.py) and [MCP tools](forkos/mcp_server.py)
- **Experiments** · [Hybrid control](HYBRID.md), [mixed workloads](MIXED.md), [configuration reuse](EXPLORATION_RESULTS.md) and [parallel decisions](submission/parallel/README.md)
- **Earlier work** · [Incident response console](GUEST_DESIGN.md) and [hackathon demo](SUBMISSION.md)

### Tests

Run the test suite in the same Python environment.

```bash
python -m pip install -r requirements-dev.txt numpy
python -m pytest -q
```

The tests use scripted responses and test doubles. On Windows, set `FORKOS_TEST_WSL=Ubuntu` to include the Linux guest tests.
