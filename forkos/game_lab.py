"""Supervise one local Godot TPS process. The model has no PID or command input."""
import json
import re
import subprocess
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / ".forkos"
ENGINE = ROOT / "godot" / "Godot_v4.7-stable_win64.exe"
DEMO = ROOT / "tps-demo"
SCALES = (50, 60, 75, 85, 100)
QUALITY = dict(scale=100, aa=2, shadows=True, cap=90)
BALANCED = dict(scale=75, aa=0, shadows=True, cap=60)


class GameLab:
    engine = ENGINE
    demo = DEMO
    platform = "Windows Godot TPS"
    setup_hint = "Run python godot/setup.py on Windows to prepare Godot and TPS."

    def launch_prefix(self, run_id):
        return []

    def attached(self, run_id):
        pass

    def resources(self, pid):
        import psutil
        proc = psutil.Process(pid)
        cores = psutil.cpu_count() or 1

        def sample():
            try:
                usage = proc.cpu_times()
                return dict(cpu=(usage.user + usage.system) / cores, mem=proc.memory_info().rss)
            except psutil.NoSuchProcess as exc:
                raise ProcessLookupError from exc
        return sample

    def enrich(self, measurement, first, last, peak):
        pass

    def __init__(self):
        self.owner = None
        self.process = None
        self.generation = 0

    def check(self, run_id):
        if not self.owner or self.owner != run_id:
            raise ValueError("This task does not control the running game.")

    def start(self, run_id, profile, min_fps, max_cpu, max_mib):
        if self.owner or not re.fullmatch("[a-f0-9]{12}", run_id):
            raise ValueError("Check the active game task.")
        if not self.engine.is_file() or not (self.demo / "forkos_lab.tscn").is_file():
            raise ValueError(self.setup_hint)
        self.owner = run_id
        self.goal = {"min_fps": min_fps, "max_cpu": max_cpu, "max_mib": max_mib}
        self.command = self.engine.parent / f"settings-{run_id}.json"
        self.latest = self.applied = None
        self.reader = None
        self.generation += 1
        self.config = QUALITY if profile == "quality" else BALANCED
        try:
            self.send("Loading the level")
            self.process = subprocess.Popen([
                *self.launch_prefix(run_id), str(self.engine), "--path", str(self.demo), "--windowed", "--resolution", "960x540",
                "--rendering-method", "gl_compatibility", "--audio-driver", "Dummy",
                "res://forkos_lab.tscn", "--", str(self.command)],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace")
            self.attached(run_id)
            self.reader = threading.Thread(target=self.read, args=(self.process,), daemon=True)
            self.reader.start()
            return self.observe(run_id)
        except Exception:
            self.stop(run_id)
            raise

    def send(self, status, stop=False):
        self.last_sent = time.monotonic()
        data = dict(self.config, generation=self.generation, status=status, stop=stop,
                    goal=self.goal, timestamp=time.time())
        temp = self.command.with_suffix(".tmp")
        temp.write_text(json.dumps(data), encoding="utf-8")
        for attempt in range(5):
            try:
                temp.replace(self.command)
                return
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(.015)

    def observe(self, run_id):
        self.check(run_id)
        if self.process.poll() is not None:
            raise ValueError(f"Godot closed. Check {self.engine.parent / 'game.log'} for renderer errors.")
        row = self.latest
        sample = row[1] if row and row[0] == self.generation else None
        if time.monotonic() - self.last_sent > 1:
            status = "Measuring" if self.applied else "Loading / applying settings"
            if sample:
                status = f"{sample['fps']} FPS   CPU {sample['cpu']}%   RAM {sample['peak_mib']} MiB"
            self.send(status)
        return dict(pid=self.process.pid, platform=self.platform, input_hash="tps-level-960x540",
                    config=self.config, generation=self.generation, sample=sample, applied=self.applied)

    def configure(self, run_id, scale, aa, shadows, cap):
        self.check(run_id)
        if scale not in SCALES or aa not in (0, 1, 2) or type(shadows) is not bool or not 10 <= cap <= 120:
            raise ValueError("Unsupported graphics configuration.")
        self.generation += 1
        self.config = dict(scale=scale, aa=aa, shadows=shadows, cap=cap)
        self.applied = self.latest = None
        self.send("Applying graphics change")
        return self.observe(run_id)

    def read(self, process):
        """Collect CPU time and working set at frame reports. Drop warm-up and partial windows."""
        sample = self.resources(process.pid)
        start = None
        generation = window = 0
        with (self.engine.parent / "game.log").open("w", encoding="utf-8") as log:
            for line in process.stdout:
                line = re.sub(r"\x1b\[[0-9;]*m", "", line)
                if line.startswith("FORKOS "):
                    data = json.loads(line[7:])
                    generation = data["generation"]
                    if generation != self.generation:
                        continue
                    if any(data.get(k) != v for k, v in self.config.items()):
                        print("Rejected settings receipt", data, file=log, flush=True)
                        continue
                    self.applied = data
                    warm_until = time.monotonic() + 2.5
                    window = 0
                    start = None
                    print(data, file=log, flush=True)
                elif line.startswith("FRAME "):
                    frame_generation, tick, drawn, valid = map(int, line.split()[1:])
                    if (frame_generation != generation or generation != self.generation
                            or not self.applied or time.monotonic() < warm_until):
                        continue
                    if not valid:
                        start = None
                        self.latest = None
                        continue
                    try:
                        last = sample()
                    except (OSError, ValueError, KeyError) as error:
                        print("Telemetry unavailable", error, file=log, flush=True)
                        return
                    memory = last["mem"]
                    if start is None:
                        start, first, peak, frames = tick, last, memory, 0
                        continue
                    frames += drawn
                    peak = max(peak, memory)
                    elapsed = (tick - start) / 1e6
                    if elapsed >= 3:
                        window += 1
                        measurement = dict(window=window, fps=round(frames / elapsed, 2),
                                           cpu=round(100 * (last["cpu"] - first["cpu"]) / elapsed, 2),
                                           peak_mib=round(peak / 1048576, 1), frames=frames,
                                           seconds=round(elapsed, 3), renderer=data)
                        self.enrich(measurement, first, last, peak)
                        if self.generation == generation:
                            self.latest = generation, measurement
                        start, first, peak, frames = tick, last, memory, 0
                else:
                    print(line.rstrip(), file=log, flush=True)

    def stop(self, run_id):
        self.check(run_id)
        if self.process:
            if self.process.poll() is None:
                try:
                    self.send("Stopping", stop=True)
                    self.process.wait(timeout=4)
                except (OSError, subprocess.TimeoutExpired):
                    self.process.terminate()
                    self.process.wait(timeout=5)
            if self.reader:
                self.reader.join(timeout=2)
            self.process.stdout.close()
            self.process = None
        self.owner = None
        self.command.unlink(missing_ok=True)
        return {"stopped": True}
