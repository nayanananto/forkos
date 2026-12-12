"""Render a finished incident from the recorded actions and receipts."""

from pathlib import Path
from tempfile import NamedTemporaryFile


def plain(value):
    return " ".join(str(value).split()).replace("\x1b", "")


def tool_lines(event):
    data = event["data"]
    arguments = data.get("arguments", {})
    result = data.get("result", {})
    lines = []
    for key, label in (
        ("path", "Input"), ("process_id", "Process"), ("query", "Runbook query"),
        ("evidence_id", "Evidence cited"), ("quarantine_id", "Quarantine ID"),
    ):
        if key in arguments:
            lines.append(f"{label}: {plain(arguments[key])}")
    if "rationale" in arguments:
        lines.append(f"Agent's reason: {plain(arguments['rationale'])}")
    if result.get("ok") is False:
        return lines + [f"Tool refused: {plain(result.get('error', event['detail']))}"]
    for key, label in (
        ("name", "Worker inspected"), ("path", "File"), ("endpoint", "Endpoint"),
        ("evidence_id", "Evidence returned"), ("reason", "Finding"),
        ("verdict", "Verdict"), ("status", "Status"), ("blocked_writes", "Blocked writes"),
    ):
        if key in result:
            lines.append(f"{label}: {plain(result[key])}")
    for key, succeeded, failed in (
        ("valid", "Input passed validation.", "Input failed validation."),
        ("available", "Service answered.", "Service was unavailable."),
    ):
        if key in result:
            lines.append(succeeded if result[key] else failed)
    if "matches" in result:
        matches = result["matches"]
        lines.extend(f"Runbook: {plain(match['source'])} / {plain(match['heading'])}" for match in matches)
        if not matches:
            lines.append("No matching runbook passage.")
    if "evidence" in result:
        evidence_ids = ", ".join(item["id"] for item in result["evidence"])
        lines.append(f"Evidence returned: {evidence_ids or 'none'}")
    return lines or [plain(event["detail"])]


def render_incident_log(state):
    mode = f"Live LLM ({plain(state['model'])})" if state["mode"] == "live" else "Scripted demo"
    status = plain(state["status"]).replace("_", " ").capitalize()
    lines = [
        "ForkOS incident report",
        f"Run: {state['id']}",
        f"Started: {state['created_at']}",
        f"Engine: {mode}",
        f"Status: {status}",
        f"Outcome: {plain(state['outcome']).capitalize() if state['outcome'] else status}",
        f"Summary: {plain(state['summary'])}",
        "",
        "Incident timeline",
    ]
    healthy_workers = set()
    step = 0
    for event in state["timeline"]:
        kind = event["kind"]
        data = event.get("data", {})
        if kind == "evidence" and data.get("kind") == "healthy_job" and data.get("process_id"):
            worker = data["process_id"]
            if worker in healthy_workers:
                continue
            healthy_workers.add(worker)
        step += 1
        label = "Tool result" if kind == "tool" else kind.capitalize()
        detail = tool_lines(event) if kind == "tool" else [plain(event["detail"])]
        lines.append(f"{step:02d}. [Tick {event['tick']}] {label} — {plain(event['title'])}")
        lines.extend(f"    {item}" for item in detail if item)

    plan = state.get("recovery") or {}
    if plan.get("verified"):
        lines.extend(("", "Verified recovery"))
        if plan.get("service"):
            lines.append(f"Service restored: {plain(plan['service'])}")
        lines.extend(f"Restored file: {plain(item['path'])}" for item in plan.get("changes", []))
        lines.extend(f"Preserved edit: {plain(item['path'])}" for item in plan.get("preserved", []))
        incident = state.get("file_incident") or {}
        for field, label in (
            ("fresh_cycles", "Fresh cycles per downstream worker"),
            ("healthy_jobs", "Healthy workers"), ("search_matches", "Search matches"),
        ):
            if field in incident:
                lines.append(f"{label}: {incident[field]}")
    return "\n".join(lines) + "\n"


def save_incident_log(path, state):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                dir=path.parent, prefix=".incident-", suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(render_incident_log(state))
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
