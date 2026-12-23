# ForkOS

The [Live priorities dashboard](LIVE.md) runs FFmpeg, PostgreSQL and a web API on Linux. Change goals in natural language, add load, and watch traditional feedback and a local LLM take turns. Run `python -m forkos.director` after setup.

ForkOS also runs six Linux workers and provides two other local consoles. **Incident console** investigates missing outputs and verifies recovery after operator approval. **Performance lab** tests configuration changes on Linux applications, a search workload or a running Godot TPS game.

For the Linux CLI experiment with local Qwen3, verified configuration reuse and the numerical comparison, see [Hybrid controller and benchmark](HYBRID.md). The CLI runs independently of the web consoles.

The [concurrent Linux experiment](MIXED.md) compares independent Qwen, traditional feedback, hybrid control, Bayesian search and fixed settings on FFmpeg, PostgreSQL and an HTTP API. See the [paired exploration and memory results](EXPLORATION_RESULTS.md) and the [previous benchmark](MIXED_RESULTS.md).

## Run

From this folder, using Python 3.10 or newer:

```powershell
python -m pip install -r requirements.txt
```

Follow the [Linux guest setup](GUEST_DESIGN.md) to start the report pipeline with WireMock. Open [the local dashboard](http://127.0.0.1:8766/).

Live LLM uses the OpenAI Responses API. Configure `OPENAI_API_KEY` in the environment or pass a local env file with `--env-file`. Use `--scripted-only` to run the reference engine without API calls, `--model` to select a tool-calling model, or `--db` to place run history elsewhere.

## Try the performance lab

Start the console from the repository root. The WSL example takes the input from the six-worker pipeline. It can also use the WireMock option from the guest setup.

```powershell
python -m forkos --wsl-distro Ubuntu --port 8766
```

On Linux, use `--guest-local`. Without either guest option, the lab runs a real local Python process on a built-in report sample. To run without a model key, select **Scripted reference**. Uncheck **Read web docs** for a fully offline performance test.

1. Open [Performance lab](http://127.0.0.1:8766/performance) or follow the link from the incident console. Wait for the guest index to be ready.
2. Select **Live LLM**, **Targets are met** and **High RAM**. Start the task. The lab measures the initial configuration, retrieves local and web guidance if needed, and tests proposals until two windows pass or the trial budget runs out.
3. Open **Agent context** for the goal, earlier trials, source links and latest results. Filter **Activity timeline** by decisions, measurements or MCP tools. **Export task log** saves JSON.
4. To test continuous operation, start a new task with **I stop monitoring**, **Balanced** and **20** requests/s. Once monitoring begins, select **Switch to 60 req/s**. The controller rechecks the current settings and requests a change only if needed. Press **Stop** to end the replica.

For [Linux resources](http://127.0.0.1:8766/performance?workload=linux), inspect a running app or select **gzip** and **Run Linux trial** to see how a CPU quota affects throughput. See [Linux setup and measurements](PERFORMANCE.md#linux-resources) for other applications.

For the 3D workload on Windows x64, run `python godot/setup.py` once from the repository root. Choose **Godot TPS · Windows** in the [performance lab](http://127.0.0.1:8766/performance?workload=game). Set your targets and choose **Launch & monitor TPS**. Press **F8** to toggle mouse capture and **Stop** in the lab to close the game.

To run the same TPS level inside Ubuntu, use `wsl.exe -d Ubuntu --exec bash godot/setup_linux.sh` from the repository root. It reuses the local game sources and imports them into a separate Linux cache. Open [Godot TPS on Linux](http://127.0.0.1:8766/performance?workload=game-linux) to control graphics and Linux resources together. The game starts only when you select the launch button.

The [harness guide](PERFORMANCE.md) covers the workloads, measurements, MCP boundary, LLM usage, rollback and history.

## Hackathon demo

1. In **Live workspace**, confirm the six job counters are advancing. Select **Live LLM** and click **Run blind test**. Expand **Named report tests** for a specific report validation fault.
2. Follow the run status, diagnosis, and evidence in **Activity timeline**. Use **Inspect data** to review a tool call and its result.
3. Review the proposed changes in **Recovery plan**. Approve file or service restoration when offered, then confirm the downstream and Search receipts. **Files & quarantine** shows the isolated versions, and **History & export** opens earlier runs and saves the selected log.

ForkOS saves a readable `forkos-<run-id>.txt` in the `incident-logs` folder beside its SQLite database when a run is finished. The report includes the recorded findings, tool results, agent rationales, and any verified recovery. Use `--incident-log-dir` to choose another folder.

## How the workflow is wired

- **FastAPI** serves the console and starts one asynchronous investigation at a time.
- The **MCP Python SDK** runs a separate local stdio server. Its tools inspect the virtual workspace, advance event windows, retrieve runbook passages, pause processes, quarantine a fixture, and stage recovery.
- **SQLite** stores each run and its decision log. FTS5 retrieves ranked excerpts from the Markdown runbooks. The runtime checks the protected directories and approved scopes in `runbooks/policy.json`.
- A **live model** chooses tools from observed evidence. The deterministic reference uses the same MCP tools. Operator approval applies the selective recovery transaction and verifies restored and preserved digests.

The report exercise uses synthetic data in an isolated Linux guest workspace. SQLite stores the audit records and history. The documented API also supports the earlier synthetic replay cases.

## Tests

```powershell
python -m pip install pytest
python -m pytest -q
```

The suite exercises the local MCP transport, retrieval, normal and ambiguous classification, incident containment, scanner handoff, and verified selective recovery.
