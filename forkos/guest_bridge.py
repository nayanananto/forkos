"""Launch the managed Linux worker supervisor through WSL2 or a native Linux runtime."""

import base64
import json
import subprocess
import sys
from pathlib import Path
from queue import Empty, Queue
from threading import Thread


BOOTSTRAP = """
import base64, json, pathlib, runpy, subprocess, sys, tempfile
with tempfile.TemporaryDirectory(prefix="forkos-agent-") as folder:
    path = pathlib.Path(folder) / "guest_worker.py"
    path.write_bytes(base64.b64decode(sys.stdin.buffer.readline().strip(), validate=True))
    (path.parent / "search_lab.py").write_bytes(base64.b64decode(sys.stdin.buffer.readline().strip(), validate=True))
    (path.parent / "linux_lab.py").write_bytes(base64.b64decode(sys.stdin.buffer.readline().strip(), validate=True))
    for module in ("game_lab.py", "linux_game.py", "encode_worker.py"):
        (path.parent / module).write_bytes(base64.b64decode(sys.stdin.buffer.readline().strip(), validate=True))
    sys.path.insert(0, folder)
    if len(sys.argv) == 3 and sys.argv[1] == "--wiremock-jar":
        try:
            sys.argv[2] = subprocess.check_output(
                ["wslpath", "-a", "-u", sys.argv[2]], stdin=subprocess.DEVNULL, text=True, timeout=10,
            ).strip()
        except (OSError, subprocess.SubprocessError):
            print(json.dumps({"ok": False, "error": "WSL could not resolve the WireMock JAR path."}), flush=True)
            sys.exit(1)
    runpy.run_path(str(path), run_name="__main__")
"""


class GuestBridgeError(ValueError):
    pass


class GuestBridge:
    def __init__(self, distribution=None, native=False, wiremock_jar=None):
        self.distribution = distribution or "Native Linux"
        self.kernel = None
        self.replies = Queue()
        source = Path(__file__).with_name("guest_worker.py")
        if native:
            command = [sys.executable, "-B", "-u", str(source)]
        else:
            command = ["wsl.exe", "--distribution", distribution, "--cd", "/tmp",
                       "--exec", "python3", "-B", "-u", "-c", BOOTSTRAP]
        try:
            if wiremock_jar:
                path = Path(wiremock_jar).resolve(strict=True)
                command.extend(["--wiremock-jar", str(path)])
            self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                            stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace")
        except (OSError, subprocess.SubprocessError) as error:
            raise GuestBridgeError("The Linux guest could not be started.") from error
        Thread(target=self.read, daemon=True).start()
        try:
            if not native:
                self.send(base64.b64encode(source.read_bytes()).decode("ascii"))
                self.send(base64.b64encode(source.with_name("search_lab.py").read_bytes()).decode("ascii"))
                self.send(base64.b64encode(source.with_name("linux_lab.py").read_bytes()).decode("ascii"))
                for module in ("game_lab.py", "linux_game.py", "encode_worker.py"):
                    self.send(base64.b64encode(source.with_name(module).read_bytes()).decode("ascii"))
            health = self.receive(60)
            self.kernel = health["kernel"]
            self.simulator = health["simulator"]
            self.simulator_version = health["simulator_version"]
        except (GuestBridgeError, KeyError) as error:
            self.close()
            raise GuestBridgeError(f"The Linux guest did not complete its startup handshake. {error}") from error

    def read(self):
        for line in self.process.stdout:
            try:
                self.replies.put(json.loads(line))
            except ValueError:
                continue
        self.replies.put(None)

    def send(self, line):
        try:
            self.process.stdin.write(line + "\n")
            self.process.stdin.flush()
        except (OSError, ValueError) as error:
            raise GuestBridgeError("The Linux guest connection is closed.") from error

    def receive(self, timeout):
        try:
            response = self.replies.get(timeout=timeout)
        except Empty as error:
            self.close()
            raise GuestBridgeError("The Linux guest did not return a receipt in time.") from error
        if not response or not response.get("ok"):
            raise GuestBridgeError(response.get("error") if response else "The Linux guest connection ended.")
        return response

    def call(self, operation, **arguments):
        self.send(json.dumps({"operation": operation, **arguments}))
        return self.receive(18 if operation in {"report_start", "report_recover", "report_finish",
                                                "linux_game_start", "linux_game_stop"} else 8)

    @property
    def online(self):
        return self.process.poll() is None

    def close(self):
        try:
            self.process.stdin.close()
            self.process.wait(timeout=6)
        except (OSError, subprocess.TimeoutExpired):
            self.process.kill()
            self.process.wait(timeout=5)
