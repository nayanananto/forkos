"""Standalone Linux check with a synthetic telemetry producer. No game or display required."""
import os
import secrets
import tempfile
import time
from pathlib import Path

from forkos.linux_game import LinuxGame

PRODUCER = """#!/usr/bin/python3 -u
import json,sys,time
generation=0
while True:
    with open(sys.argv[-1]) as f:
        command=json.load(f)
    if command["stop"]:
        break
    if generation != command["generation"]:
        generation=command["generation"]
        print("FORKOS "+json.dumps(dict(command,gpu="synthetic")))
    print("FRAME",generation,time.monotonic_ns()//1000,3,1)
    time.sleep(.1)
"""


def test_scope():
    os.environ.setdefault("DISPLAY", ":0")
    host = LinuxGame()
    key = secrets.token_hex(6)
    with tempfile.TemporaryDirectory() as folder:
        host.demo = Path(folder)
        (host.demo / "forkos_lab.tscn").touch()
        host.engine = host.demo / "telemetry-test"
        host.engine.write_text(PRODUCER)
        host.engine.chmod(0o700)
        initial = host.start(key, "quality", 14, 55, 1024)
        try:
            assert initial["config"]["cpu_limit"] == 0
            result = host.configure(key, 75, 0, False, 25, 40, 150, 1024)
            assert result["pid"] == initial["pid"]
            assert result["kernel"]["quota"] == 40 * initial["logical_cpus"]
            for _ in range(40):
                time.sleep(.25)
                result = host.observe(key)
                if result["sample"]:
                    break
            sample = result["sample"]
            assert sample and sample["renderer"]["scale"] == 75 and sample["linux"]["scope"]
            assert sample["renderer"]["generation"] == result["generation"]
            restored = host.configure(key, **initial["config"])
            assert restored["kernel"] == initial["kernel"] and restored["sample"] is None
            print("Synthetic telemetry, scope readback and rollback passed", result["kernel"])
        finally:
            host.stop(key)
        assert not host.owner


if __name__ == "__main__":
    test_scope()
