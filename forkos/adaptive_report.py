"""Generate an offline inspection report from audited FFmpeg experiments."""
import argparse
from html import escape
import json
from pathlib import Path
from statistics import median

from .adaptive_audit import audit, check, misses


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def config(c):
    return f'{c["preset"]} · {c["threads"] or "auto"}T · CRF {c["crf"]} · {str(c["cpu"])+"%" if c["cpu"] else "uncapped"}'


def table(columns, rows):
    def tr(tag, row):
        return "<tr>" + "".join(f"<{tag}>{escape(str(x))}</{tag}>" for x in row) + "</tr>"
    return ('<div class="wrap"><table><thead>' + tr("th", columns.split("|")) +
            "</thead><tbody>" + "".join(tr("td", r) for r in rows) + "</tbody></table></div>")


def compare(cold, pair):
    fixed, active = pair["fixed"], pair["adaptive"]
    records = []
    scopes = set()
    first = next(p["config"] for p in cold["phases"] if p["verified"] and p["config"]["cpu"]
                 and p["config"]["cpu"] <= p["goal"]["max_cpu"]
                 and all(not r["failed"] for r in cold["segments"] if r["phase_id"] == p["phase_id"]))
    for policy in (fixed, active):
        check(policy["parent"] == cold["id"], "wrong experience")
        check(len(cold["segments"]) == len(policy["jobs"]) == len(policy["segments"]), "job count")
        inputs = []
        for job, row in zip(policy["jobs"], policy["segments"]):
            m = row["sample"]
            c = row["config"]
            index = m["index"]
            inputs.append((index, sorted(row["goal"].items())))
            check(job["number"] == row["phase_id"] == len(inputs) and job["index"] == index, "job id")
            check(job["config"] == c and (policy is not fixed or c == first), "configuration")
            check(m["scope"] not in scopes and m["frames"] == 250 and m["clip_seconds"] == 10, "fresh work")
            scopes.add(m["scope"])
            check(m["busy"] == (3 <= index <= 6) and m["offset"] == index % 5 * 60, "wrong load")
            check(m["limits"]["quota"] == c["cpu"] * m["cores"] and m["limits"]["weight"] == c["weight"]
                  and m["limits"]["high"] == (1024 if c["cpu"] else 0), "scope readback")
            check(misses(m, row["goal"]) == row["failed"] == job["failed"], "incorrect score")
        check(sorted(inputs) == sorted((r["sample"]["index"], sorted(r["goal"].items()))
                                       for r in cold["segments"]), "different jobs")
        records.append(inputs)
    check(records[0] == records[1], "order mismatch")
    return [(sum(not j["failed"] for j in a["jobs"]), len(a["jobs"])) for a in (fixed, active)]


def bar(name, jobs):
    marks = "".join('<span class="{}" title="Job {}">{}</span>'.format(
        "bad" if j["failed"] else "ok", n, "×" if j["failed"] else "✓") for n, j in enumerate(jobs, 1))
    return (f'<div class="bar"><b>{name}</b><div>{marks}</div>'
            f'<strong>{sum(not j["failed"] for j in jobs)}/{len(jobs)}</strong></div>')


def outcome(r):
    return ", ".join(r["failed"]).replace("_", " ") or "Pass"


def cold_detail(path, summary, state):
    decisions = {"unchanged": "No change", "feedback": "Model + search", "model": "Model",
                 "verified_memory": "Reused", "unresolved": "Unresolved"}
    phases = []
    for p, result in zip(state["phases"], summary["phases"]):
        g = p["goal"]
        phases.append([p["phase_id"], f'{g["min_bytes"]/1e6:g}–{g["max_bytes"]/1e6:g}',
                       f'{g["min_fps"]} / {g["max_cpu"]}%', g["min_ssim"], config(p["config"]),
                       decisions[p["source"]], f'{p["elapsed"]:.1f} s', f'{result["passed"]}/{result["n"]}'])
    rows = []
    plans = []
    for e in map(json.loads, (path / "trace.jsonl").read_text(encoding="utf8").splitlines()):
        if e["kind"] == "reading":
            rows.append([e["sequence"], e["phase"], e["stage"], config(e["config"]),
                         f'{e["bytes"]:,}', e["ssim"], e["fps"], e["cpu"], e["peak_mib"], outcome(e)])
        elif e["kind"] == "hypothesis":
            plans.append([e["phase"], "Model", config(e), f'{e["adjust"]} · {e["effect_of_increasing_adjust"]} · {e["metric"]}'])
        elif e["kind"] == "duplicate":
            plans.append([e["phase"], "Duplicate blocked", "—", "No repeated trial"])
        elif e["kind"] == "proposal":
            plans.append([e["phase"], "Tested", config(e["config"]), decisions[e["source"]]])
    return (table("Phase|Size MB|FPS / CPU|Min SSIM|End settings|Source|Tune time|Pass", phases)
            + '<details><summary>Inspect the proposals and applied settings</summary>'
            + table("Phase|Event|Encoder|Hypothesis or source", plans) + '</details>'
            + '<details><summary>Inspect every cold measurement, including failures</summary>'
            + table("#|Phase|Stage|Encoder|Bytes|SSIM|FPS|CPU %|MiB|Result", rows) + '</details>')


def delivery_plot(fixed, active):
    """Draw comparable file sizes on a single linear axis for all jobs."""
    rows = list(zip(fixed["segments"], active["segments"]))
    maximum = max(max(a["sample"]["bytes"], b["sample"]["bytes"], b["goal"]["max_bytes"])
                  for a, b in rows)
    dots = []
    def y(value):
        return 180 - 155 * value / maximum
    for i, (a, b) in enumerate(rows):
        x = 66 + i * 76
        g = b["goal"]
        upper, lower = y(g["max_bytes"]), y(g["min_bytes"])
        x1, x2 = a["sample"]["bytes"], b["sample"]["bytes"]
        dots.append(f'<g><title>Job {i+1} · fixed {x1:,} bytes · adaptive {x2:,} bytes</title>'
                    f'<rect x="{x-24}" y="{upper}" width="48" height="{max(lower-upper,1)}" rx="3" fill="#c0ecde"/>'
                    f'<rect x="{x-12}" y="{y(x1)-4}" width="8" height="8" fill="#984523"/>'
                    f'<circle cx="{x+8}" cy="{y(x2)}" r="5" fill="#005249"/>'
                    f'<text x="{x}" y="201" text-anchor="middle">{i+1}</text></g>')
    width = 40 + len(rows)*76
    return (f'<div class="wrap"><svg role="img" aria-label="File sizes in megabytes by job" '
            f'style="min-width:{width*0.76:.0f}px;width:100%;display:block" viewBox="0 0 {width} 213" '
            f'font-size="12" fill="#364f5f"><text x="2" y="12">MB</text>'
            + ''.join(f'<text x="2" y="{y(v)+4}">{v/1e6:.2f}</text>'
                      f'<path d="M39 {y(v)} H{width}" stroke="#dbe4e7"/>'
                      for v in (0, maximum/2, maximum)) + ''.join(dots) + '</svg></div>')


def section(path, stream):
    s = read(path / "agent.json")
    a = audit(path)
    b = read(stream / "comparison.json")
    totals = compare(s, b)
    active, fixed = b["adaptive"], b["fixed"]
    jobs = active["jobs"]
    switches = [j for x, j in zip(jobs, jobs[1:]) if x["config"] != j["config"]]
    wall = [j["control_ms"] for j in switches]
    delays = (f'{median(wall):.1f} ms median, {max(wall):.1f} ms maximum' if wall else "No changes")
    score = sum(not j["failed"] for j in switches)
    m = s["segments"][0]["sample"]
    limits = {r["goal"]["min_bytes"] for r in s["segments"]}
    attribution = a["proposals"]
    rows = []
    for prev, row, j in zip(fixed["segments"], active["segments"], jobs):
        g, sample = row["goal"], row["sample"]
        rows.append([j["number"], "Busy" if sample["busy"] else "Quiet",
                     f'{g["min_bytes"]/1e6:g}–{g["max_bytes"]/1e6:g}', outcome(prev),
                     config(row["config"]), f'{sample["bytes"]:,}', sample["ssim"], sample["fps"],
                     sample["cpu"], sample["peak_mib"], f'{j["control_ms"]:.1f}', outcome(row)])
    block = f"""<section><header>{escape(path.name)} · {escape(s['model'])}</header>
    <h2>{len(limits)} size targets on the clip starting at {m['offset']} seconds</h2>
    <h3>Learning the settings</h3>
    <p><b>{a['passed']}/{a['total']}</b> scheduled checks passed after tuning.
    Counting every entry, trial and rollback gives <b>{a['all_passed']}/{a['measured']}</b>.
    The model took {a['model_seconds']:.1f} s across {a['model_calls']} calls
    ({a['tokens']:,} tokens). The whole run took {a['elapsed']:.1f} s.</p>
    <p>Settings tested &nbsp;·&nbsp; {attribution.get('model',0)} proposed directly by Qwen
    &nbsp;·&nbsp; {attribution.get('feedback',0)} calculated from its predictions
    &nbsp;·&nbsp; {attribution.get('verified_memory',0)} reused from verified memory</p>
    {cold_detail(path,a,s)}
    <h3>Same requests in a different order</h3>
    <p>Every job counts on its first attempt. The control keeps {escape(config(fixed['jobs'][0]['config']))}.
    Green ticks mark jobs that met all five requirements. Crosses mark misses.</p>
    {bar('Fixed',fixed['jobs'])}{bar('Adaptive',jobs)}
    <h3>File size per job</h3>
    <p>The shaded band shows the required range. <b style="color:#984523">■ Fixed</b>
    and <b style="color:#005249">● adaptive</b> markers show the actual file sizes.</p>
    {delivery_plot(fixed, active)}
    <p><b>{score}/{len(switches)}</b> jobs immediately following a settings change passed.
    Profile selection and application took {delays} on changes.
    The adaptive run used {active['inferences']} new model calls and {active['windows']-len(jobs)} extra probes.
    Total time was {active['elapsed']:.1f} s for adaptive and {fixed['elapsed']:.1f} s for fixed.</p>
    <details><summary>Inspect paired jobs and limits</summary>
    {table('Job|Load|Size MB|Fixed|Adaptive settings|Bytes|SSIM|FPS|CPU %|MiB|Control ms|Adaptive',rows)}
    </details></section>"""
    return block, totals

CSS = """
*{box-sizing:border-box}body{margin:0;background:#f2f5f7;color:#162e3c;font:16px/1.6 system-ui,sans-serif}
main{max-width:1150px;margin:2rem auto;padding:0 16px}section,.hero{background:white;border:1px solid #d7e0e5;
border-radius:16px;padding:clamp(16px,3vw,40px);margin-bottom:20px}.hero{background:#102c3a;color:white}
header{font-size:13px;font-weight:700;text-transform:uppercase;letter-spacing:.13em;color:#087868}
.hero header{color:#8be0ca}.hero strong{font-size:clamp(24px,4vw,38px);line-height:1.25}
h1,h2,h3{letter-spacing:-.03em;line-height:1.22}h1{font-size:clamp(30px,5vw,49px);margin:14px 0 20px}
h2{font-size:27px;margin:8px 0 28px}h3{margin:26px 0 12px;font-size:21px}p{max-width:85ch}
.wrap{overflow:auto;margin:14px 0}table{border-collapse:collapse;font-variant-numeric:tabular-nums;font-size:14px;
width:100%;white-space:nowrap}th,td{text-align:left;border-bottom:1px solid #d8e1e5;padding:9px 12px}
th{background:#eaf0f3}tr:hover{background:#f0fbf8}
summary{cursor:pointer;color:#066355;font-weight:650;padding:10px 0}details{border-bottom:1px solid #dde6ea}
.bar{display:grid;grid-template-columns:85px minmax(0,1fr) 58px;align-items:center;gap:10px;margin:8px 0}
.bar div{display:flex;gap:3px}.bar span{flex:1;text-align:center;border-radius:4px;font-weight:800}
.bad{color:#932917;background:#ffe1d9}.ok{color:#075543;background:#adecd9}
@media(max-width:520px){.bar{font-size:13px;grid-template-columns:57px minmax(0,1fr) 38px;gap:5px}.bar div{gap:1px}}
"""


def history_section(paths):
    if not paths:
        return ""
    rows = []
    panels = []
    for path in paths:
        a = audit(path)
        s = read(path / "agent.json")
        rows.append([path.name, f'{a["passed"]}/{a["total"]}', f'{a["all_passed"]}/{a["measured"]}',
                     a["switches"], a["rollbacks"], a["model_calls"], a["tokens"],
                     f'{a["model_seconds"]:.1f}', f'{a["elapsed"]:.1f}'])
        panels.append(f'<details><summary>{escape(path.name)} · measurements</summary>'
                      + cold_detail(path, a, s) + '</details>')
    return ('<section><h2>Experiment history</h2>'
            '<p>Each row starts with empty session memory. The same two schedules were used '
            'during development. The table retains unsuccessful runs. Repeating an input on '
            'the same server can still produce different timing and model decisions.</p>'
            + table('Run|Scheduled|All readings|Switches|Rollbacks|Calls|Tokens|Model s|Wall s', rows)
            + ''.join(panels) + '</section>')


def render(pairs, history=()):
    pairs = list(pairs)
    content, scores = zip(*(section(cold, stream) for cold, stream in pairs))
    trials = [audit(cold) for cold, _ in pairs]
    fixed = sum(t[0][0] for t in scores)
    active = sum(t[1][0] for t in scores)
    n = sum(t[0][1] for t in scores)
    return f"""<!doctype html><html lang="en"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>ForkOS | Changing encoder requirements</title><style>{CSS}</style>
    <main><div class="hero"><header>ForkOS · Linux performance lab</header>
    <h1>Can the encoder adapt when the requirements change?</h1>
    <strong>{active}/{n} adaptive &nbsp;·&nbsp; {fixed}/{n} fixed</strong>
    <p>These scores cover fresh jobs on previously learned requests. Every job counts,
    including the first one after each change.</p>
    <p>Starting with empty memory, {sum(a["all_passed"] for a in trials)}/{sum(a["measured"] for a in trials)}
    measurements passed including trials and rollbacks. After tuning,
    {sum(a["passed"] for a in trials)}/{sum(a["total"] for a in trials)} scheduled checks passed.
    These initial runs took {sum(a["elapsed"] for a in trials)/60:.1f} minutes in total.</p></div>
    {''.join(content)}
    {history_section(history)}
    <section><h2>Reading the measurements</h2>
    <p>Each job encodes 250 frames at 1080p. Busy runs add two temporary CPU workers.
    The output must meet the size band, minimum image similarity (SSIM), minimum encoding
    speed (FPS), maximum CPU percentage and a 1,024 MiB peak memory ceiling together.
    Each size band is an artificial delivery requirement. MB means one million bytes.</p>
    <p>Qwen chooses a documentation query, a setting and a prediction about how one control
    affects a measurement. The controller can use that prediction to test an untried value.
    It rolls back failed changes and requires two passing checks to verify settings.
    The model receives no future schedule or calibration answers.</p>
    <p>CPU and memory are measured inside the encoder scope. Model inference and verification
    take extra time. A quick profile switch does not measure how quickly Qwen can solve
    an unfamiliar request. These small repeated-clip trials compare a fixed configuration
    with a model-assisted controller. They cannot isolate the model's advantage over a
    conventional adaptive optimizer.</p></section></main></html>"""


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--pair", nargs=2, type=Path, action="append", required=True, metavar=("COLD", "STREAM"))
    cli.add_argument("--history", nargs="+", type=Path, default=[])
    cli.add_argument("--out", type=Path, required=True)
    opts = cli.parse_args()
    opts.out.write_text(render(opts.pair, opts.history), encoding="utf8")
