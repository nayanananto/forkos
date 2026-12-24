"""Check that the independent auditor catches damaged copies of real test logs."""

import json
import shutil
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from .live_report import report


def run(src):
    with TemporaryDirectory() as d:
        root = Path(d)
        for name in ["live-1", "live-2", "live-3"]:
            shutil.copytree(
                src / name,
                root / name,
                ignore=shutil.ignore_patterns("*.png", "*.txt.log", "server.txt"),
            )
        report(root)

        def check(path, mutate, why):
            original = path.read_bytes()
            rows = (
                [json.loads(l) for l in original.splitlines()]
                if path.suffix == ".jsonl"
                else json.loads(original)
            )
            mutate(rows)
            path.write_bytes(
                (
                    "\n".join(json.dumps(r) for r in rows)
                    if path.suffix == ".jsonl"
                    else json.dumps(rows)
                ).encode()
            )
            try:
                report(root)
            except ValueError as e:
                print(why, "rejected:", str(e))
            else:
                raise AssertionError(why + " not caught")
            finally:
                path.write_bytes(original)

        q = root / "live-2" / "paired.json"
        p = next((root / "live-1" / "main").glob("*.jsonl"))

        def samples(rows):
            return [r["sample"] for r in rows if r["kind"] == "measurement"]

        check(p, lambda x: samples(x)[2]["metrics"].update(errors=5), "error")
        check(p, lambda x: samples(x)[4]["pids"].update(api=-1), "PID change")
        check(p, lambda x: samples(x)[1].update(seq=8), "sampling gap")
        check(p, lambda x: x.pop(), "truncated log")
        check(q, lambda x: x[0].update(seconds=0), "time")
        check(q, lambda x: x[0].update(verified_by="other"), "credit")
        assisted = next(
            x for x in json.loads(q.read_text()) if x["strategy"] == "hybrid"
        )
        if assisted.get("parallel"):
            log = q.parent / (assisted["session"] + ".jsonl")

            def remove_overlap(rows):
                for sample in samples(rows):
                    sample["parallel_review"] = False

            def incorrect_origin(rows):
                for row in rows:
                    event = row.get("event", {})
                    if event.get("title") == "Model returned":
                        event["detail"]["origin"]["pace"] = -1

            check(log, remove_overlap, "missing parallel sampling")
            if assisted["verified_by"] == "llm":
                check(log, incorrect_origin, "incorrect model snapshot")
        check(q, lambda x: x[0]["follow_up"]["median"].update(fps=9999), "FPS")
        check(
            q, lambda x: x[0].update(model_choices=[["invented"]]), "made-up decision"
        )


if __name__ == "__main__":
    run(Path(sys.argv[1]))
