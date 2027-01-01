# Linux guest response design

ForkOS runs the dashboard, LLM tool loop, RAG and audit log on the host. A Linux guest supervisor runs six demo workers as separate processes. It owns a temporary guest workspace and reports its kernel, process IDs, states and completed job cycles. WSL2 uses a local stdio connection between the MCP runtime and the supervisor.

| Console stage | Agent action | Evidence the runtime records |
| --- | --- | --- |
| Investigate | Observe the events, inspect the writer if needed, and look up the protected-folder policy. | Evidence ID, process attribution, tool arguments, results and retrieved runbook. |
| Contain | Request a pause for the attributed guest fixture worker. Observe the next event window. | Linux process ID and stopped state from the kernel, a blocked synthetic write, and continued normal worker cycles. |
| Remove artifact | Quarantine and scan the identified inert fixture. Stage recovery and request approval. | The launch record, quarantine ID and a matching fixture digest. The operator approves removal and recovery together. |
| Verify recovery | The runtime applies the approved plan and checks the result. | Fixture process exited, inert sample absent, guest file digests match the staged snapshot, and all six healthy workers progressed. |

## How the demo is scoped

- Report Source retrieves the demo payload, Snapshot Sync copies it to intake, Validator publishes approved report content, Index Worker builds an index from that report and the seeded project filenames, and Search Service queries the index. Notes Editor saves drafts independently. Each worker writes only its own output in the guest workspace.
- A JSON profile describes simulated file changes or missing files. The fixture worker is a benign heartbeat process. The file monitor represents incident impact as records in the ForkOS workspace model.
- The supervisor accepts fixed operations for its own children. Incident data identifies a registered exercise, and the controller validates the evidence before acting. Linux applies the process pause and removal to that exercise.
- Approval restores the affected demo paths in Linux from known-good content, verifies each digest, then ends the stopped fixture and removes its own quarantined sample. Recent approved job updates are preserved in the incident view. **Activity timeline** and **Recovery plan** show the collected receipts.

## Run the guest demo

This console shares its server with the [Performance Lab](PERFORMANCE.md#start-the-performance-lab). From the repository root, install the dependencies and start the scripted version with a built-in report source.

```bash
python -m pip install -r requirements.txt
python -m forkos --guest-local --port 8766 --scripted-only
```

On Windows, replace `--guest-local` with `--wsl-distro Ubuntu`. For live model calls, omit `--scripted-only` and provide `OPENAI_API_KEY` in the environment or pass a local file with `--env-file`. Use `--model` to select a tool-calling model and `--db` to set the SQLite history path.

### Optional WireMock source

Use an existing Linux guest with Python 3.10 or newer and Java for the WireMock demo. Download the standalone JAR into the scratch work folder, then start from the ForkOS folder. The Windows host reads the JAR path and resolves it in the guest. [WireMock standalone documentation](https://wiremock.org/docs/standalone/java-jar/)

```powershell
curl.exe --fail --location "https://repo.maven.apache.org/maven2/org/wiremock/wiremock-standalone/3.13.2/wiremock-standalone-3.13.2.jar" --output ../../work/wiremock-standalone-3.13.2.jar
python -m forkos --wsl-distro Ubuntu --wiremock-jar ../../work/wiremock-standalone-3.13.2.jar --port 8766 --env-file ../../work/.env --db ../../work/forkos-linux-console.sqlite3
```

On Linux, use `--guest-local` to launch the workers. The guest creates a fresh workspace at startup. The dashboard shows **WireMock** when the JAR is configured. Omitting the JAR selects the built-in local fixture source.

Open [ForkOS Linux guest console](http://127.0.0.1:8766/). Verify the Linux kernel, the six worker PIDs, and the simulator name in **Live workspace**. Select **Live LLM** to let the model investigate, or **Scripted reference** to run the same exercise without API calls.

If the guest restarts during an unfinished exercise, ForkOS keeps its audit log and marks the exercise for review. A fresh injection creates a new owned worker in the new guest session.

### Review an incident

Once the six job counters advance, use **Run blind test** or choose a named report fault. Open **Inspect data** in **Activity timeline** for the evidence behind a tool call. Check the proposed repairs under **Recovery plan** and approve restoration when appropriate. Inspect **Files & quarantine** and **History & export** after the run.

The console saves a readable `forkos-<run-id>.txt` in the `incident-logs` directory beside its SQLite database. Set `--incident-log-dir` to change the destination. Each report records findings, tool results, decisions and recovery checks.

## File-first report exercise

Expand **Named report tests** in **Live workspace**, then choose **Missing report field**, **Wrong field type**, or **Stale report version**. When WireMock is configured, the button changes the mock `GET /report` response for this workspace only. Report Source fetches it just as it fetches a healthy report. The experiment only supplies toy JSON data to the worker-owned report input.

1. **Snapshot Sync** copies the report into intake. **Validator** detects the invalid report and stops publishing approved report output. Index Worker and Search Service wait for that output. Notes Editor continues writing drafts.
2. The monitor records two failed output cycles. That evidence wakes the selected agent. It can inspect the report validation failure, consult the recovery runbook, isolate the exact invalid version, and stage a known-good copy using MCP.
3. Click **Restore input and verify**. The guest resets the source to its good response and checks actual output files. Sync, Validator, Index and Search must each produce two fresh cycles. Search must match the expected report from the recovered input. The invalid report stays in quarantine and the newest draft is preserved.
4. Open **Activity timeline** and select **Inspect data** on the monitor alert and tool calls to review the recorded evidence. Use **Export log** to save the audit log.

## Blind test

In **Live workspace**, choose **Live LLM** and click **Run blind test**. Six successive runs draw a valid update, a missing field, a stale version, a wrong field type, a two-file integrity incident, and a service outage in random order. WireMock supplies the source updates and the outage returns HTTP 503 from the owned report endpoint. The integrity incident puts different invalid records in the source and intake. Notes Editor continues saving in every case.

The planner receives worker evidence and selects the two file paths to inspect. The valid update passes when the agent closes it as normal without quarantine. File incidents require isolation of the exact bad inputs and verified Search output after approval. The service outage requires both input files to pass validation and a failed endpoint probe. Approve **Restore service and verify** to check fresh Search output without quarantine. The expected scenario and action appear after the test ends.

The Linux guest integration tests exercise all three named cases and the full blind deck. The optional Hypothesis test generates valid and invalid report variants:

```powershell
python -m pip install -r requirements-dev.txt
$env:FORKOS_TEST_WSL = 'Ubuntu'
$env:FORKOS_TEST_WIREMOCK = (Resolve-Path ../../work/wiremock-standalone-3.13.2.jar).Path
python -m pytest -q
```
