# Linux guest response design

ForkOS runs the dashboard, LLM tool loop, RAG and audit log on the host. A Linux guest supervisor runs the three normal demo workers as separate processes. It owns a temporary guest workspace and reports its kernel, process IDs, statuses and completed job cycles. WSL2 uses a local stdio connection between the MCP runtime and the supervisor.

| Console stage | Agent action | Evidence the runtime records |
| --- | --- | --- |
| Investigate | Observe the events, inspect the writer if needed, and look up the protected-folder policy. | Evidence ID, process attribution, tool arguments, results and retrieved runbook. |
| Contain | Request a pause for the attributed guest fixture worker. Observe the next event window. | Linux process ID and stopped state from the kernel, a blocked synthetic write, and continued normal worker cycles. |
| Remove artifact | Quarantine and scan the identified inert fixture. Stage recovery and request approval. | The launch record, quarantine ID and a matching fixture digest. The operator approves removal and recovery together. |
| Verify recovery | The runtime applies the approved plan and checks the result. | Fixture process exited, inert sample absent, guest file digests match the staged snapshot, and each of the three healthy workers progressed. |

## How the demo is scoped

- Snapshot Sync copies a report, Notes Editor saves a draft, and Index Worker indexes filenames. Each worker writes only its own output in the guest workspace.
- A JSON profile describes simulated file changes or missing files. The fixture worker is a benign heartbeat process. The file monitor represents incident impact as records in the ForkOS workspace model.
- The supervisor accepts fixed operations for its own children. Incident data identifies a registered exercise, and the controller validates the evidence before acting. Linux applies the process pause and removal to that exercise.
- Approval restores the affected demo paths in Linux from known-good content, verifies each digest, then ends the stopped fixture and removes its own quarantined sample. Recent approved job updates are preserved in the incident view. The response panel shows the receipts that were actually collected.

## Run the guest demo

Use an existing Linux guest with Python 3.10 or newer. On this Windows machine, the configured guest is Ubuntu on WSL2. Start from the ForkOS folder:

```powershell
python -m forkos --wsl-distro Ubuntu --port 8766 --env-file ../../work/.env --db ../../work/forkos-linux-console.sqlite3
```

If you run the console from within a Linux VM, use `--guest-local` in place of `--wsl-distro Ubuntu`. The guest workspace is created at server startup. The Windows console and API key remain on the host in WSL2 mode.

1. Open [ForkOS Linux guest console](http://127.0.0.1:8766/). Verify the Linux kernel and the PIDs of the three workers in **Live workspace**.
2. Select **Live LLM** and inject **Missing files**. Track the agent's runbook lookup, the stopped guest PID and the quarantine receipt.
3. Click **Remove artifact and recover** when approval is requested. The control panel reports the exited PID, absent fixture, verified file count and healthy-worker progress.
4. Open **Activity timeline** and select **Inspect data** on the relevant tool calls. Export the log if you want a copy of the evidence.

If the guest restarts during an unfinished exercise, ForkOS keeps its audit log and marks the exercise for review. A fresh injection creates a new owned worker in the new guest session.
