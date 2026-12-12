# ForkOS

ForkOS is a local incident-response console with six Linux workers. An agent inspects worker and file evidence, stages targeted recovery, and checks that search returns the report after operator approval.

## Run

From this folder, using Python 3.10 or newer:

```powershell
python -m pip install -r requirements.txt
```

Follow the [Linux guest setup](GUEST_DESIGN.md) to start the report pipeline with WireMock. Open [the local dashboard](http://127.0.0.1:8766/).

Live LLM uses the OpenAI Responses API. Configure `OPENAI_API_KEY` in the environment or pass a local env file with `--env-file`. Use `--scripted-only` to run the reference engine without API calls, `--model` to select a tool-calling model, or `--db` to place run history elsewhere.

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
