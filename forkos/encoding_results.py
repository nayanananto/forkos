"""Export a local report from a Performance Lab encoding task, including failed attempts."""
import argparse
import json
import sqlite3
from contextlib import closing
from html import escape
from pathlib import Path


def render(state):
    if state["request"].get("workload") != "encoding":
        raise ValueError("Select an encoding task.")
    segments = state.get("segments", [])
    goal = state["goal"]
    result = []
    for row in segments:
        m = row["sample"]
        c = row["config"]
        result.append([m["index"] + 1, "Busy" if m["busy"] else "Quiet", c["preset"], c["threads"] or "Auto",
                       m["fps"], m["cpu"], m["peak_mib"], m["ssim"], m["seconds"],
                       ", ".join(row["failed"]) or "Pass"])
    elapsed = sum(row["sample"]["seconds"] for row in segments)
    frames = sum(row["sample"]["frames"] for row in segments)
    score = sum(not row["failed"] for row in segments)
    title = f"{score}/{len(segments)} scored segments passed" if segments else "No full segments measured"
    if state["request"]["profile"] == "benchmark" and len(segments) < 10:
        title = "Incomplete run · " + title
    if elapsed:
        title += f" · {frames / elapsed:.2f} FPS overall"
    records = []
    trials = []
    for event in state["events"]:
        if event["kind"] == "evidence":
            row = event["data"]["measurement"]
            m, c = row["sample"], row["config"]
            if m["clip_seconds"] == 10 and c["cpu"]:
                trials.append([row["sequence"], c["preset"], c["threads"], c["crf"], c["cpu"],
                               m["fps"], m["cpu"], m["peak_mib"], m["ssim"], ", ".join(row["failed"]) or "Pass"])
        if event["kind"] in {"decision", "evidence", "verified", "rollback", "web", "rag", "control"}:
            records.append((event["id"], event["title"], event["detail"]))
    def table(columns, data):
        header = "".join(f"<th>{escape(str(v))}</th>" for v in columns)
        rows = "".join("<tr>" + "".join(f"<td>{escape(str(v))}</td>" for v in row) + "</tr>" for row in data)
        return f"<div><table><thead><tr>{header}</tr></thead><tbody>{rows}</tbody></table></div>"
    detail = table(["Clip", "Load", "Preset", "Threads", "FPS", "CPU %", "MiB", "SSIM", "Seconds", "Missed"], result)
    trace = table(["Step", "Event", "Observation or proposed change"], records)
    probes = table(["Window", "Preset", "Threads", "CRF", "Cap %", "FPS", "CPU %", "MiB", "SSIM", "Missed"], trials)
    return f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ForkOS · FFmpeg results</title><style>
body{{margin:auto;max-width:1080px;padding:4vw;background:#f5f7fa;color:#183048;font:16px/1.55 system-ui}}
h1{{line-height:1.15}}h2{{font-size:21px;margin-top:32px}}b{{color:#056b5f}}p{{max-width:85ch}}
div{{overflow-x:auto;background:white;border:1px solid #dde5eb;border-radius:10px}}
table{{width:100%;border-collapse:collapse;font-size:14px;font-variant-numeric:tabular-nums}}
td,th{{padding:10px;text-align:left;vertical-align:top;border-bottom:1px solid #e6ebef}}
th{{background:#17364b;color:white}}td:nth-child(2){{min-width:65px}}
tr:nth-child(even){{background:#edf4f5}}</style>
<b>FORKOS / PERFORMANCE LAB</b><h1>{escape(title)}</h1>
<p>{escape(state["summary"])} · {escape(state["model"])} · {state["calls"]} calls · {state["tokens"]} tokens</p>
<p>Targets per segment &nbsp; ≥ {goal["min_fps"]} FPS · ≤ {goal["max_cpu"]}% of Linux CPU capacity ·
≤ {goal["max_mib"]} MiB peak · SSIM ≥ {goal["min_ssim"]}</p>
<h2>Tuning probes</h2><p>Ten-second measurements with a candidate CPU cap. A setting must pass twice before
the agent can verify it. Failed trials revert to the previous configuration.</p>{probes}
<h2>Full segments</h2><p>Planned sample size is ten 60-second clips. The first five minutes of the same
screen recording repeat once. Two CPU workers compete during clips 4–7. Failures stay in the score.
The speed calculation excludes short probes, model calls and offline quality checks.</p>
{detail}<h2>How the agent responded</h2>
<p>Short probes help test a setting before the next scored minute. The timeline preserves measurements,
decisions and rollbacks. A successful probe only verifies that clip.</p>{trace}</html>"""


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("db", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    with closing(sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        row = db.execute("SELECT state FROM performance_tasks WHERE "
                         "json_extract(state,'$.request.workload')='encoding' ORDER BY rowid DESC LIMIT 1").fetchone()
    if not row:
        parser.error("No recorded encoding task.")
    args.output.write_text(render(json.loads(row[0])), encoding="utf-8")
