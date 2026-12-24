"""Build a self-contained private Kaggle script from the committed lab source."""

import argparse
import base64
import hashlib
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


def build(output):
    rev = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    source = subprocess.check_output(
        ["git", "archive", "--format=zip", f"--prefix=forkos-{rev}/", rev, "--", *FILES]
    )
    script = subprocess.check_output(
        ["git", "show", rev + ":benchmarks/gpu_trial.py"]
    ).decode()
    header = f'REV = "{rev}"\nARCHIVE = "{hashlib.sha256(source).hexdigest()}"\nBUNDLE = "{base64.b64encode(source).decode()}"\n'
    script = (
        script[: script.index("REV = ")] + header + script[script.index("OLLAMA = ") :]
    )
    compile(script, "trial.py", "exec")
    output.write_text(script, encoding="utf8")
    print(rev, len(script))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    build(parser.parse_args().output)
