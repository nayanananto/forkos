# ForkOS

ForkOS is a local incident-response console for a synthetic operating-system workspace. It demonstrates how an agent distinguishes an approved sync from unexpected writes to protected files, then verifies containment and prepares selective recovery.

## Run

From this folder, using Python 3.10 or newer:

```powershell
python -m pip install -r requirements.txt
python -m forkos
```

Open [the console](http://127.0.0.1:8765).

Live LLM uses the OpenAI Responses API. Launch with an existing environment variable named OPENAI_API_KEY or a local env file using the same variable name:

```powershell
python -m forkos --env-file ../../work/.env
```

The workspace copy also checks that path automatically. Use `--model` to select another tool-calling model, `--db` to place run history elsewhere, or `--scripted-only` for the deterministic reference mode. The console labels each engine on its runs. Only the live engine makes OpenAI requests, using synthetic evidence and retrieved runbook passages.

The [Linux guest demo](GUEST_DESIGN.md) runs six worker processes. Use the WireMock report scenarios to trigger a dependency stall, review the agent's quarantine decision, and verify the recovered search result.

## Hackathon demo

### Continuous workspace

1. Open the console and let Snapshot Sync, Notes Editor and Index Worker run. The scheduler starts with the server and updates the virtual files even before an incident.
2. Choose **Live LLM**, select an incident profile, then click **Inject incident**. Watch the live job feed and the incident timeline together. Try file changes first, missing files second, or incomplete attribution to exercise a review decision.
3. Review the recovery fork and click **Apply recovery** when it is offered. The continuous job counters keep advancing while the agent investigates and while recovery awaits approval.

You can load a JSON profile from your computer. A profile is a small data-only description with a supported kind, destination and maximum number of affected paths:

```json
{"kind":"missing","target":"projects","intensity":8}
```

Supported kinds are `changes`, `missing`, and `unattributed`. Targets are `docs`, `projects`, or `mixed`. Intensity is an integer from 3 to 12. Live injection uses SQLite-backed virtual records. With Live LLM, the planner sees observed events and chooses tools as new events arrive.

### Seeded comparison

1. Run **Approved sync** in **Live LLM**. Start the timeline at “20 files changed.” Show the attributed writes, approved scope, and normal outcome.
2. Run **Workspace incident** with the same alert. Show the evidence behind the pause, the next virtual window with blocked writes, and the approved sync that continues.
3. Open **Quarantine** to see the virtual artifact and digest-based fixture verdict. Open **Recovery** to compare affected paths with preserved edits, including meeting notes.
4. Apply the staged fork. Show the verified snapshot hashes and export the decision log. For a third case, replay **Incomplete attribution** and show the review outcome.

The seed makes the scenario's virtual IDs and file order reproducible. Blind replay selects one of the three cases. Fixture events advance with observation calls so that good containment can prevent subsequent virtual writes even when model latency varies.

## How the workflow is wired

- **FastAPI** serves the console and starts one asynchronous investigation at a time.
- The **MCP Python SDK** runs a separate local stdio server. Its tools inspect the virtual workspace, advance event windows, retrieve runbook passages, pause processes, quarantine a fixture, and stage recovery.
- **SQLite** stores each run and its decision log. FTS5 retrieves ranked excerpts from the Markdown runbooks. The runtime checks the protected directories and approved scopes in `runbooks/policy.json`.
- A **live model** chooses tools from observed evidence. The deterministic reference uses the same MCP tools. Operator approval applies the selective recovery transaction and verifies restored and preserved digests.

The simulation uses synthetic records in the SQLite database. Files, processes, launch records, antivirus indicators and quarantine entries all belong to that virtual workspace.

## Tests

```powershell
python -m pip install pytest
python -m pytest -q
```

The suite exercises the local MCP transport, retrieval, normal and ambiguous classification, incident containment, scanner handoff, and verified selective recovery.
