"""Verify paired measurements and export a portable report with no network dependencies."""
from html import escape
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / ".forkos"


def load(name):
    raw = (ROOT / f"encoding-{name}.jsonl").read_text(encoding="utf-8-sig")
    return [json.loads(line) for line in raw.splitlines()]


def verify(base, agent):
    if len(base) != 10 or len(agent) != 10:
        raise ValueError("Expected ten paired segments")
    for i, (a, b) in enumerate(zip(base, agent)):
        for row in (a, b):
            if (row["index"], row["offset"], row["busy"], row["frames"], row["cores"]) != (
                    i, i % 5 * 60, 3 <= i <= 6, 1500, a["cores"]):
                raise ValueError("Unmatched segments")
            cpu = 100 * row["cpu_seconds"] / row["seconds"] / row["cores"]
            fps = row["frames"] / row["seconds"]
            if abs(cpu - row["cpu_pct"]) > .05 or abs(fps - row["fps"]) > .05:
                raise ValueError("Inconsistent CPU or throughput")
            ok = cpu <= 60 and fps >= 25 and row["peak_mib"] <= 1024 and row["ssim"] >= .98
            if ok != row["passed"]:
                raise ValueError("Target mismatch")
        if (b["limits"]["quota"] != b["config"]["cpu"] * b["cores"]
                or b["limits"]["weight"] != b["config"]["weight"] or b["limits"]["high"] != 1024
                or a["limits"]["quota"] != 0 or a["limits"]["high"] != 0):
            raise ValueError("Linux control readback mismatch")
        if bool(b["decision"]) != (i in (0, 4, 8)):
            raise ValueError("Missing model decision")
        if b["decision"]:
            cfg = {k: v for k, v in b["decision"]["args"].items() if k != "reason"}
        if cfg != b["config"]:
            raise ValueError("Applied configuration does not match the decision")


def summarize(rows):
    def total(key):
        return sum(r[key] for r in rows)
    elapsed = total("seconds")
    return dict(passed=sum(r["passed"] for r in rows), count=len(rows), fps=round(total("frames") / elapsed, 2),
                cpu_pct=round(100 * total("cpu_seconds") / (elapsed * rows[0]["cores"]), 2),
                peak_mib=max(r["peak_mib"] for r in rows), min_ssim=min(r["ssim"] for r in rows),
                size_mib=round(total("bytes") / 1048576, 2), seconds=round(elapsed, 2),
                cpu_seconds=round(total("cpu_seconds"), 2))


def table(rows):
    return "".join("<tr><th>" + escape(title) + "</th>" + "".join(f"<td>{v}</td>" for v in vals)
                   + "</tr>" for title, vals in rows)


def report(base, agent, manual=None):
    verify(base, agent)
    control = ""
    if manual:
        m, a = manual[0], agent[5]
        if (len(manual) != 1 or m["config"] != dict(a["config"], preset="veryfast")
                or any(a[k] != m[k] for k in ("index", "busy", "offset", "cores", "frames", "limits"))):
            raise ValueError("Manual check does not match agent segment 6")
        control = f"""<h2>Separate preset check</h2>
        <p>One extra run of busy segment 6 changed only the requested preset, from medium to veryfast.
        This manual check is excluded from the agent score. The two runs were sequential and background
        conditions can vary. The output size is for this one minute of video.</p>
        <section><table><thead><tr><th>Preset</th><th>CPU %</th><th>FPS</th><th>Peak MiB</th><th>SSIM</th>
        <th>File MiB</th><th>Result</th></tr></thead><tbody>"""
        control += table((r["config"]["preset"], [r["cpu_pct"], r["fps"], r["peak_mib"], r["ssim"],
                         round(r["bytes"] / 1048576, 2), "Pass" if r["passed"] else "Miss"]) for r in (a, m))
        control += "</tbody></table></section>"
    groups = {}
    for title, part in (("Default", base), ("Agent", agent)):
        groups[title] = summarize(part)
        groups[title + " under load"] = summarize([r for r in part if r["busy"]])
    decisions = [r for r in agent if r["decision"]]
    latency = round(sum(r["decision"]["seconds"] for r in decisions), 2)
    tools_time = round(sum(r["tool_seconds"] for r in agent), 2)
    tokens = sum(r["decision"]["tokens"] for r in decisions)
    print(json.dumps(groups, indent=2))
    print(f"Model time {latency}s, {tokens} tokens")
    totals = table((name, [f"{g['passed']}/{g['count']}", g["cpu_pct"], g["fps"], g["peak_mib"],
                           g["min_ssim"], g["seconds"], g["cpu_seconds"], g["size_mib"]]) for name, g in groups.items())
    detail = table((f"{i + 1} · " + ("Busy" if b["busy"] else "Quiet"),
                    [f"{r[k]:.{places}f}" for k, places in (("cpu_pct", 2), ("fps", 2),
                     ("peak_mib", 1), ("ssim", 5)) for r in (a, b)] +
                    ["Pass" if r["passed"] else "Miss" for r in (a, b)])
                   for i, (a, b) in enumerate(zip(base, agent)))
    notes = ""
    for row in decisions:
        cfg, d = row["config"], row["decision"]
        notes += f"""<article><b>Segment {row['index'] + 1} · {escape(cfg['preset'])} · {cfg['threads']} threads
        · CRF {cfg['crf']}</b><p>CPU cap {cfg['cpu']}% · weight {cfg['weight']} · memory.high 1024 MiB</p>
        <p>{escape(d['args']['reason'])}</p></article>"""
    values = {k: [[r[k] for r in rows] for rows in (base, agent)] for k in ("cpu_pct", "fps", "peak_mib", "ssim")}
    return (PAGE.replace("{{totals}}", totals).replace("{{detail}}", detail)
            .replace("{{data}}", json.dumps(values)).replace("{{calls}}", f"{latency}s · {tokens} tokens")
            .replace("{{model}}", escape(decisions[0]["decision"]["model"]))
            .replace("{{tools}}", str(tools_time))
            .replace("{{pass}}", str(groups["Agent"]["passed"])).replace("{{cores}}", str(base[0]["cores"]))
            .replace("{{control}}", control).replace("{{notes}}", notes))


PAGE = """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>ForkOS · Encoding benchmark</title>
<style>
*{box-sizing:border-box}body{background:#f5f7f9;color:#192d3f;font:16px/1.5 system-ui;margin:auto;max-width:1100px;padding:4vw}
h1,h2,p{margin:.5em 0}h1{font-size:clamp(26px,4vw,46px);line-height:1.15;letter-spacing:-.04em}
h2{margin-top:1.7em;font-size:21px}p{color:#425769;max-width:90ch}small{color:#006d67;font-weight:bold;letter-spacing:.1em}
section,article{background:white;border:1px solid #dce4ea;border-radius:12px;padding:16px;overflow:auto;margin:12px 0}
header{display:flex;justify-content:space-between;gap:20px;align-items:center}strong{font-size:40px;display:block;color:#006d67}
aside{text-align:center;white-space:nowrap}table{border-collapse:collapse;width:100%;font-size:14px;font-variant-numeric:tabular-nums}
td,th{padding:10px;text-align:right;border-bottom:1px solid #e3eaf0;white-space:nowrap}th:first-child{text-align:left}
tbody tr:nth-child(even){background:#f0f7f6}button{cursor:pointer;border:0;background:#edf2f7;color:#173047;border-radius:6px;
padding:9px 14px;font:inherit;margin:2px}button[aria-pressed=true]{background:#163348;color:white}
svg{width:100%;min-width:640px;display:block}text{fill:#405a6e;font-size:13px}
footer{margin:1.5em 0;color:#44576a;font-size:14px}@media(max-width:600px){header{display:block}aside{text-align:left}}
</style>
<header><div><small>FORKOS &nbsp; / &nbsp; PERFORMANCE LAB</small>
<h1>Linux video encoding</h1><p>Ubuntu on WSL · {{cores}} logical CPUs · H.264 · 1080p · 15,000 frames per run</p></div>
<aside><strong>{{pass}}/10</strong>Agent segments passed</aside></header>
<p>Each minute of video must average at least 25 encoding FPS and at most 60% CPU, with peak memory
at or below 1024 MiB and a structural similarity score (SSIM) of at least 0.98.</p>
<h2>Default and agent results</h2><section><table><thead><tr><th>Run</th><th>Passed</th><th>CPU %</th><th>FPS</th>
<th>Peak MiB</th><th>Min SSIM</th><th>Encode s</th><th>CPU s</th><th>File MiB</th></tr></thead><tbody>{{totals}}</tbody></table></section>
<p>The two load rows cover segments 4–7, when two SHA-256 jobs competed for CPU time. They are part of the totals.</p>
<h2>Performance by segment</h2><section><div id="metrics"></div>
<p><b style="color:#6952b0">● Default</b> &nbsp; <b style="color:#00766c">● Agent</b> &nbsp; <span style="color:#994511">– – Target</span> &nbsp; Shading marks extra load.</p>
<svg viewBox="0 0 900 300" role="img" aria-label="Performance for each minute of encoded video"></svg>
<div id="info" aria-live="polite"></div></section>
<h2>Agent decisions</h2><p>{{model}} · 3 calls · {{calls}}. The controller scheduled reviews before segments 1, 5 and 9.
It reused each choice until the next review, even when the encoder missed a target. Each review used the matching default
measurement and up to two preceding agent segments. The model received the load status.
Reasons below are the model's proposals. The chart shows actual measurements.</p>{{notes}}
{{control}}<h2>Paired measurements</h2><p>Each pair shows the default first and the agent second.</p>
<section><table><thead><tr><th>Segment</th><th colspan="2">CPU %</th><th colspan="2">FPS</th>
<th colspan="2">Peak MiB</th><th colspan="2">SSIM</th><th colspan="2">Result</th></tr></thead><tbody>{{detail}}</tbody></table></section>
<footer><b>Method and limits</b><p>The first five minutes of the existing ForkOS screen recording played twice as separate
60-second inputs. Both runs encoded the same segments without audio. The default used x264 medium, automatic encoder threads,
CRF 23 and no CPU quota. The agent used ForkOS runbook retrieval and a dedicated MCP tool.
Linux cgroup readings cover the encoder and wrapper only. The denominator is total WSL CPU capacity.
Memory includes charged cache. The memory.high setting is a soft threshold. Each throughput value covers encoding only.
Model calls, tool startup and offline SSIM checks are excluded. The agent's ten tool runs took {{tools}} seconds including
startup and SSIM checks. CPU seconds add up processor time across cores. CPU and FPS are segment averages and may hide short spikes.
One paired run cannot establish a general advantage over a fixed tuned configuration.</p></footer>
<script>
const data={{data}}, metrics=document.querySelector('#metrics'), svg=document.querySelector('svg');
const defs={cpu_pct:['CPU %',60,'≤'],fps:['FPS',25,'≥'],peak_mib:['Peak MiB',1024,'≤'],ssim:['SSIM',.98,'≥']};
function draw(key){
  const [name,goal,dir]=defs[key], rows=data[key], low=key==='ssim'?Math.min(.975,...rows.flat()):0,
  high=key==='ssim'?1:Math.max(goal,...rows.flat())*1.1, x=i=>78+i*85, y=v=>250-215*(v-low)/(high-low);
  for (const b of metrics.children) b.setAttribute('aria-pressed',b.id===key);
  let g='<rect x="290.5" y="22" width="340" height="235" fill="#edf1f6"/>';
  for(let i=0;i<=4;i++){
    let v=low+(high-low)*i/4;
    g+='<path stroke="#d9e2e7" d="M58 '+y(v)+'H866"/><text x="52" text-anchor="end" y="'+(y(v)+4)+'">'+v.toFixed(key==='ssim'?3:0)+'</text>';
  }
  g+='<path stroke="#b45115" stroke-width="2" stroke-dasharray="6 5" d="M58 '+y(goal)+'H866"/>';
  rows.forEach((series,j)=>{
    const color=j?'#00766c':'#6952b0';
    g+='<polyline stroke-width="3" stroke="'+color+'" fill="none" points="'+series.map((v,i)=>x(i)+','+y(v)).join(' ')+'"/>';
    series.forEach((v,i)=>{
      g+='<circle fill="'+color+'" cx="'+x(i)+'" cy="'+y(v)+'" r="5"><title>Segment '+(i+1)+' · '+(j?'Agent':'Default')+' '+v+'</title></circle>';
      if(!j)g+='<text x="'+x(i)+'" y="280" text-anchor="middle">'+(i+1)+'</text>';
    });
  });
  svg.innerHTML=g;
  const score=a=>a.filter(v=>dir==='≤'?v<=goal:v>=goal).length;
  document.querySelector('#info').textContent=name+' '+dir+' '+goal+' · Default passed '+score(rows[0])+'/10 · Agent passed '+score(rows[1])+'/10';
}
for(const [key,[label]] of Object.entries(defs)){
  const b=document.createElement('button');b.id=key;b.textContent=label;b.onclick=()=>draw(key);metrics.appendChild(b);
}
draw('cpu_pct');
</script></html>"""


if __name__ == "__main__":
    import sys
    html = report(load("base"), load("agent"), load("manual") if "--manual" in sys.argv else None)
    (ROOT / "encoding-report.html").write_text(html, encoding="utf-8")
