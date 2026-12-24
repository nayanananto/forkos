"""Check the contention audit on damaged copies without changing the originals."""

import argparse
import json
import shutil
import tempfile
from pathlib import Path

from .contention_report import analyze
from .model_comparison import ndjson


def run(root):
    analyze(root)
    with tempfile.TemporaryDirectory() as temp:
        clone = Path(temp) / "trial"
        shutil.copytree(root, clone)
        baseline = next((clone / "live-1/adaptive").glob("*.jsonl"))
        agent = next((clone / "live-1/parallel").glob("*.jsonl"))

        def check(path, change, why):
            data = ndjson(path)
            original = path.read_bytes()
            change(data)
            path.write_text(
                "".join(json.dumps(row) + "\n" for row in data), encoding="utf8"
            )
            try:
                analyze(clone)
            except ValueError as exc:
                print(why, "rejected", str(exc))
            else:
                raise AssertionError("Accepted " + why)
            finally:
                path.write_bytes(original)

        def first(rows, title):
            return next(
                row["event"]
                for row in rows
                if row.get("event", {}).get("title") == title
            )

        def sample(rows, n):
            return [row["sample"] for row in rows if row["kind"] == "measurement"][n]

        def trace(rows):
            return next(
                row["event"]["detail"]["readback"]
                for row in rows
                if row.get("event", {})
                .get("detail", {})
                .get("readback", {})
                .get("trace_reset")
            )

        def drop_review(rows):
            for row in rows:
                if row["kind"] == "measurement":
                    row["sample"]["parallel_review"] = False

        check(baseline, lambda rows: rows.pop(), "incomplete session")
        check(
            baseline,
            lambda rows: first(rows, "Starting Linux services")["detail"].update(
                strategy="parallel"
            ),
            "wrong arm",
        )
        check(
            baseline,
            lambda rows: first(rows, "Priority changed")["detail"]["policy"][
                "limits"
            ].update(max_cpu_pct=100),
            "relaxed limits",
        )
        check(
            baseline,
            lambda rows: trace(rows).update(trace_reset=False),
            "unmatched trace",
        )
        check(
            baseline,
            lambda rows: sample(rows, 16)["metrics"]["by_cpu"].update(extra=0),
            "absent pressure",
        )
        check(baseline, lambda rows: sample(rows, 4).update(epoch=-1), "wrong readback")
        check(
            baseline,
            lambda rows: sample(rows, 7)["pids"].update(postgres=-1),
            "restarted database",
        )
        check(
            baseline,
            lambda rows: sample(rows, 6)["metrics"].update(errors=4),
            "unreported errors",
        )
        check(agent, drop_review, "no parallel samples")
        check(
            clone / "live-1/parallel/inference.ndjson",
            lambda rows: rows[0].update(model="different"),
            "wrong model",
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path)
    run(p.parse_args().root)
