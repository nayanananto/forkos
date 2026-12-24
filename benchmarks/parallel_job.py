"""Build a self-contained private Kaggle script from the committed lab source."""

import argparse
import base64
import hashlib
import json
import subprocess
from pathlib import Path

FILES = [
    "requirements.txt",
    "forkos/__init__.py",
    "forkos/director",
    "benchmarks/mixed",
    "benchmarks/live_canary.py",
    "benchmarks/live_pair.py",
    "benchmarks/live_report.py",
    "benchmarks/audit_checks.py",
    "web/control.html",
    "web/control.js",
    "web/control.css",
]


def build(
    output,
    contention=False,
    blind_exports=False,
    extended=False,
    hypotheses=False,
    check_order=None,
    pointwise_prior=None,
    controlled=False,
):
    hypotheses = hypotheses or check_order is not None or pointwise_prior is not None
    extended = extended or hypotheses or controlled
    blind_exports = blind_exports or extended
    rev = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    files = FILES.copy()
    if controlled:
        files.append("benchmarks/measured_probe.py")
    if hypotheses and check_order is None:
        files.append("benchmarks/point_probe.py")
    if check_order is not None:
        files.extend(["benchmarks/selection_probe.py", "benchmarks/gpu_trial.py"])
    if blind_exports:
        files.append("benchmarks/blind_exports.py")
        if extended and not (hypotheses or controlled):
            files.append("benchmarks/export_check.py")
    elif contention:
        files.append("benchmarks/contention.py")
    source = subprocess.check_output(
        ["git", "archive", "--format=zip", f"--prefix=forkos-{rev}/", rev, "--", *files]
    )
    script = subprocess.check_output(
        ["git", "show", rev + ":benchmarks/gpu_trial.py"]
    ).decode()
    header = f'REV = "{rev}"\nARCHIVE = "{hashlib.sha256(source).hexdigest()}"\nBUNDLE = "{base64.b64encode(source).decode()}"\n'
    script = (
        script[: script.index("REV = ")] + header + script[script.index("OLLAMA = ") :]
    )
    if blind_exports:
        if "BLIND_EXPORTS = False" not in script:
            raise ValueError("Commit the blind harness before building")
        script = script.replace("BLIND_EXPORTS = False", "BLIND_EXPORTS = True", 1)
    if extended:
        if "EXTENDED = False" not in script:
            raise ValueError("Commit the replication before building")
        script = script.replace("EXTENDED = False", "EXTENDED = True", 1)
    if hypotheses:
        if "HYPOTHESES = False" not in script:
            raise ValueError("Commit the hypothesis harness before building")
        script = script.replace("HYPOTHESES = False", "HYPOTHESES = True", 1)
    if controlled:
        if "CONTROLLED = False" not in script:
            raise ValueError("Commit the controlled harness before building")
        script = script.replace("CONTROLLED = False", "CONTROLLED = True", 1)
    if contention or blind_exports:
        if "CONTENTION = False" not in script:
            raise ValueError("Commit the contention harness before building")
        script = script.replace("CONTENTION = False", "CONTENTION = True", 1)
    if check_order is not None:
        from .selection_probe import originals

        requests = originals(check_order)
        if not requests or 'ORDER_DATA = ""' not in script:
            raise ValueError("Missing committed order check or inputs")
        payload = base64.b64encode(
            json.dumps(requests, ensure_ascii=False).encode()
        ).decode()
        script = script.replace('ORDER_DATA = ""', f'ORDER_DATA = "{payload}"', 1)
    if pointwise_prior is not None:
        from .selection_probe import originals

        contexts = [row["input"] for row in originals(pointwise_prior)]
        if not contexts or 'PRIOR_INPUTS = ""' not in script:
            raise ValueError("Missing committed replay support or prior contexts")
        payload = base64.b64encode(
            json.dumps(contexts, ensure_ascii=False).encode()
        ).decode()
        script = script.replace('PRIOR_INPUTS = ""', f'PRIOR_INPUTS = "{payload}"', 1)
    compile(script, "trial.py", "exec")
    output.write_text(script, encoding="utf8")
    print(rev, len(script))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--contention", action="store_true")
    mode.add_argument("--blind-exports", action="store_true")
    mode.add_argument("--blind-extended", action="store_true")
    mode.add_argument("--hypotheses", action="store_true")
    mode.add_argument("--check-order", type=Path)
    mode.add_argument("--pointwise-prior", type=Path)
    mode.add_argument("--controlled", action="store_true")
    args = parser.parse_args()
    build(
        args.output,
        args.contention,
        args.blind_exports,
        args.blind_extended,
        args.hypotheses,
        args.check_order,
        args.pointwise_prior,
        args.controlled,
    )
