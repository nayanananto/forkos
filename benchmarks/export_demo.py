"""Export one completed dashboard run into a self-contained, read-only HTML demo."""

import argparse
import json
import re
from pathlib import Path


def export(folder: Path, run_id: str, destination: Path):
    if not run_id.isdecimal() or not re.fullmatch(r"live-[0-9]+", folder.name):
        raise ValueError(
            "Expected the run number and its extracted live-N artifact folder"
        )
    rid = run_id
    runner = folder.name
    src = folder / "main" if (folder / "main").is_dir() else folder
    (source,) = src.glob("*.jsonl")
    rows = [json.loads(s) for s in source.read_text(encoding="utf-8").splitlines()]
    required = {
        "Priority changed",
        "Model returned",
        "LLM intervention",
        "Limits unresolved",
        "Session stopped",
    }
    if not required.issubset(
        {r["event"]["title"] for r in rows if r["kind"] == "event"}
    ):
        raise ValueError("Use a completed live canary run")
    records = [r for r in rows if r["kind"] in ("event", "measurement")]
    f = Path(__file__).resolve().parents[1] / "web"
    page = (
        (f / "control.html")
        .read_text(encoding="utf-8-sig")
        .replace("Live priorities", "Recorded session")
    )
    css = (f / "control.css").read_text(encoding="utf-8-sig")
    js = (
        (f / "control.js")
        .read_text(encoding="utf-8-sig")
        .split("async function request(")[0]
    )
    page = page.replace(
        '<link rel="stylesheet" href="/control.css"><script src="/control.js" defer></script>',
        "<style>"
        + css
        + """
    .modebar,#toggle,#review,#examples,form,#downloadLog,.loads,#scope,#expiry,.policy .line label{display:none !important}
    #scrub{min-width:80px;accent-color:#315ed0;padding:0;height:30px}
    #timeline{min-height:425px;flex:1 1 0px}#events{min-height:0;flex:1 1 0px}aside.stack{min-height:0}
    @media(min-width:801px){#timeline{height:490px;max-height:600px}}
    #replay{margin:0 0 18px;padding:12px 18px}
    #replay div{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
    #replay button{padding:0 10px;height:32px}
    #replay small{font:12px var(--mono);color:var(--sub)}
    #jumps{margin-top:9px}
    #replay .purple{color:#643cb8;border-color:#c7b8f4}
    #replay .selected{background:#eaf0ff;color:var(--blue);border-color:#7b93d9}
    #recorded{font-size:14px;color:#405876;line-height:1.6;margin-top:9px;overflow-wrap:anywhere}
    #loadname{font-size:13px;color:#50667f;margin-top:7px}
    .policy{padding:16px 20px}
    #replay a{color:var(--blue);font-size:13px}
    #health{max-width:55%}
    @media(max-width:560px){#replay div{gap:5px}#replay button{font-size:12px;padding:0 6px}h1{font-size:19px}}
    </style>""",
    )
    page = (
        page.replace("<body>", '<body class="archive">')
        .replace("Performance lab", "GitHub Actions · Read only")
        .replace(
            '<div class="grid">',
            """
    <section id="replay"><div><button id="play" class="primary">Play</button><input aria-label="Recorded sample" id="scrub" type="range" min="0" value="0"><small id="position"></small><a href="https://github.com/nayanananto/forkos/actions/runs/"""
            + rid
            + """" target="_blank" rel="noreferrer">Source · """
            + runner
            + """</a></div><div id="jumps"></div></section>
    <div class="grid">""",
        )
        .replace(
            '<label for="instruction">',
            '<h2>Recorded priority</h2><label for="instruction">',
        )
        .replace('<form id="command">', '<p id="recorded"></p><form id="command">')
        .replace('<div id="services">', '<p id="loadname"></p><div id="services">')
        .replace(
            "Live Linux lab",
            "Recorded Linux session · One step per sample · Playback time is compressed",
        )
    )
    page = page.replace(
        "</body>",
        "<script>"
        + js
        + "\nconst rows="
        + json.dumps(records, ensure_ascii=False, separators=(",", ":")).replace(
            "<", r"\u003c"
        )
        + ";\n"
        + (f / "recording.js").read_text(encoding="utf8")
        + "</script></body>",
    )
    destination.write_text(page, encoding="utf8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("run_id")
    parser.add_argument("--output", type=Path, default=Path("web/recorded.html"))
    args = parser.parse_args()
    export(args.folder, args.run_id, args.output)
