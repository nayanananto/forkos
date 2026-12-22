"""Run short, bounded video-only CPU encodes in a private Linux user scope."""
import json
import hashlib
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import tempfile
import time
import uuid

if __package__:
    from .linux_lab import fields, group_of, settings, MIB, LinuxError
else:
    from linux_lab import fields, group_of, settings, MIB, LinuxError

HOME = Path.home() / ".local/share/forkos-ffmpeg"
BIN = next((HOME / "vendor/imageio_ffmpeg/binaries").glob("ffmpeg-linux-*"), None)
FF = [str(BIN), "-nostdin", "-hide_banner", "-y"]
FILTER = "fps=25,scale=1920:1080,format=yuv420p"
BASE = dict(preset="medium", threads=0, crf=23, cpu=0, weight=100)
CORES = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count()


def source(offset):
    return ["-threads", "2", "-ss", str(offset), "-i", str(HOME / "source.mp4")]


def encode(path, offset, seconds, cfg, stress="none"):
    cg = group_of(os.getpid())
    limits = settings(cg)
    if (not cg.name.startswith("forkos-encode-") or limits["quota"] != cfg["cpu"] * CORES
            or limits["weight"] != cfg["weight"] or limits["high"] != (1024 if cfg["cpu"] else 0)):
        raise RuntimeError("Unexpected encoding scope or quota")
    cmd = FF + ["-loglevel", "error", "-progress", "pipe:1", "-filter_threads", "1"]
    cmd += source(offset) + ["-map", "0:v:0", "-an", "-map_chapters", "-1", "-map_metadata", "-1",
                             "-vf", FILTER, "-frames:v", str(seconds * 25), "-c:v", "libx264",
                             "-preset", cfg["preset"], "-threads", str(cfg["threads"]),
                             "-crf", str(cfg["crf"]), path]
    before = fields(cg / "cpu.stat")
    start = time.monotonic()
    # A bounded resident working set or synchronous staging cost, private to this scope.
    resident = bytearray(600 * MIB) if stress == "resident" else b""
    staged = 0
    if stress == "io":
        with tempfile.TemporaryFile(dir=HOME) as tmp:
            chunk = bytes(MIB)
            for _ in range(32):
                staged += tmp.write(chunk)
                tmp.flush()
                os.fsync(tmp.fileno())
    preparation = time.monotonic() - start
    progress = sp.check_output(cmd, timeout=210, text=True)
    elapsed = time.monotonic() - start
    after = fields(cg / "cpu.stat")
    frames = int(re.findall(r"^frame=(\d+)", progress, re.M)[-1])
    if frames != seconds * 25:
        raise RuntimeError("Incomplete encoding")
    cpu_s = (after["usage_usec"] - before["usage_usec"]) / 1e6
    return dict(scope=cg.name, frames=frames, seconds=round(elapsed, 3), fps=round(frames / elapsed, 2),
                cpu_pct=round(100 * cpu_s / (CORES * elapsed), 3), cores=CORES,
                cpu_seconds=cpu_s, peak_mib=round(int((cg / "memory.peak").read_text()) / MIB, 2),
                throttled=after.get("nr_throttled", 0) - before.get("nr_throttled", 0),
                limits=limits, bytes=Path(path).stat().st_size, stress=stress,
                resident_bytes=len(resident), staged_bytes=staged, prep_seconds=round(preparation, 5))


def quality(path, offset, seconds):
    cmd = FF + ["-threads", "2", "-i", path] + source(offset)
    cmd += ["-filter_complex_threads", "2", "-filter_complex",
            f"[1:v]{FILTER},trim=end_frame={seconds * 25},setpts=PTS-STARTPTS[ref];"
            "[0:v]setpts=PTS-STARTPTS[enc];[enc][ref]ssim=shortest=1[out]",
            "-map", "[out]", "-an", "-f", "null", "-"]
    log = sp.run(cmd, stderr=sp.PIPE, check=True, text=True, timeout=100).stderr
    if int(re.findall(r"frame=\s*(\d+)", log)[-1]) != seconds * 25:
        raise RuntimeError("Incomplete quality measurement")
    return float(re.findall(r"All:([0-9.]+)", log)[-1])


def validate(cfg, max_crf=24):
    if max_crf not in (24, 30):
        raise LinuxError("Invalid CRF ceiling")
    if cfg != BASE and not (cfg["preset"] in ("ultrafast", "superfast", "veryfast", "faster", "fast", "medium")
                            and cfg["threads"] in range(1, 7) and cfg["crf"] in range(18, max_crf+1)
                            and cfg["cpu"] in range(30, 61) and cfg["weight"] in (100, 200, 300)):
        raise LinuxError("Configuration outside benchmark limits")


def trial(index, cfg, seconds=60, stress="none", max_crf=24):
    validate(cfg, int(max_crf))
    if stress not in ("none", "resident", "io") or (stress != "none" and seconds != 10):
        raise ValueError("Invalid pressure test")
    if index not in range(10) or seconds not in (10, 60):
        raise ValueError("Invalid segment")
    offset = index % 5 * 60
    busy = 3 <= index <= 6
    unit = "forkos-encode-" + uuid.uuid4().hex[:12] + ".scope"
    path = str(HOME / (unit + ".mp4"))
    cmd = ["systemd-run", "--user", "--scope", "--quiet", "--unit=" + unit,
           "-p", f"CPUWeight={cfg['weight']}", "-p", "MemoryAccounting=yes"]
    if cfg["cpu"]:
        cmd += ["-p", f"CPUQuota={cfg['cpu'] * CORES}%", "-p", "MemoryHigh=1024M"]
    cmd += ["--", sys.executable, "-B", __file__, "encode", path, str(offset), str(seconds), json.dumps(cfg), stress]
    workers = []
    try:
        try:
            if busy:
                with open("/dev/zero", "rb") as zero:
                    for _ in range(2):
                        workers.append(sp.Popen(["timeout", "220", "sha256sum"], stdin=zero,
                                                stdout=sp.DEVNULL))
            try:
                row = json.loads(sp.check_output(cmd, timeout=218, text=True))
            except (KeyboardInterrupt, sp.TimeoutExpired):
                sp.run(["systemctl", "--user", "stop", unit], timeout=3, check=False)
                raise
            if any(process.poll() is not None for process in workers):
                raise RuntimeError("Background load exited too soon")
        finally:
            for process in workers:
                process.terminate()
            for process in workers:
                process.wait(timeout=4)
        row.update(index=index, offset=offset, busy=busy, config=cfg, ssim=quality(path, offset, seconds))
        row["passed"] = (row["fps"] >= 25 and row["cpu_pct"] <= 60 and row["peak_mib"] <= 1024
                         and row["ssim"] >= .98)
        return row
    finally:
        Path(path).unlink(missing_ok=True)


class EncodingLab:
    """Poll one bounded FFmpeg subprocess without blocking the guest scheduler."""
    owner = None
    process = None

    def source_identity(self):
        # Reading the source to hash it may update atime on native Linux.
        st = self.source.stat()
        return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)

    def start(self, run_id, max_cpu, max_crf=24):
        if max_crf not in (24, 30):
            raise LinuxError("Invalid CRF ceiling")
        if self.owner or not run_id or max_cpu not in range(30, 61):
            raise LinuxError("Invalid or concurrent encoding request.")
        self.source = HOME / "source.mp4"
        if not BIN or not self.source.is_file():
            raise LinuxError("Install the local FFmpeg bundle and stage source.mp4 as described in ENCODING.md.")
        self.identity = self.source_identity()
        digest = hashlib.sha256()
        with self.source.open("rb") as file:
            for chunk in iter(lambda: file.read(1024 * 1024), b""):
                digest.update(chunk)
        self.digest = digest.hexdigest()
        self.owner, self.limit = run_id, max_cpu
        self.max_crf = max_crf
        self.generation, self.window, self.cfg = 1, 0, BASE.copy()
        return self.receipt()

    def receipt(self, sample=None):
        return dict(platform=f"Linux FFmpeg · x264 · {CORES} CPUs", pid=os.getpid(),
                    generation=self.generation, input_hash=self.digest, config=self.cfg, sample=sample)

    def check(self, run_id):
        if not self.owner or run_id != self.owner:
            raise LinuxError("Encoding session mismatch.")

    def configure(self, run_id, **cfg):
        self.check(run_id)
        validate(cfg, self.max_crf)
        if self.process or cfg["cpu"] > self.limit:
            raise LinuxError("Wait for the current window and use a quota within the requested limit.")
        self.cfg, self.window = cfg, 0
        self.generation += 1
        return self.receipt()

    def observe(self, run_id, index, seconds, stress="none"):
        self.check(run_id)
        if index not in range(10) or seconds not in (10, 60):
            raise LinuxError("Invalid clip.")
        if self.source_identity() != self.identity:
            raise LinuxError("Input video changed. Restart this task.")
        if self.process is None:
            self.clip = (index, seconds, stress)
            self.process = sp.Popen([sys.executable, "-B", __file__, str(index), json.dumps(self.cfg),
                                     str(seconds), stress, str(self.max_crf)],
                                    stdin=sp.DEVNULL, stdout=sp.PIPE, stderr=sp.DEVNULL, start_new_session=True)
        if self.clip != (index, seconds, stress):
            raise LinuxError("Wait for the current segment.")
        if self.process.poll() is None:
            return self.receipt()
        child, self.process = self.process, None
        raw, _ = child.communicate()
        if child.returncode == 124:
            raise LinuxError(f"Clip {index + 1} exceeded the 210-second encoding deadline. No complete FPS or SSIM score.")
        if child.returncode == 125:
            raise LinuxError(f"Clip {index + 1} exceeded the 100-second quality check deadline.")
        if child.returncode:
            raise LinuxError(f"Clip {index + 1} failed with exit code {child.returncode}. Check the source and Linux user scope.")
        row = json.loads(raw)
        if row.pop("config") != self.cfg or row["index"] != index or row["frames"] != seconds * 25:
            raise LinuxError("Unexpected FFmpeg output.")
        row.pop("passed")
        self.window += 1
        row.update(cpu=row.pop("cpu_pct"), window=self.window, clip_seconds=seconds)
        return self.receipt(row)

    def stop(self, run_id):
        self.check(run_id)
        if self.process:
            if self.process.poll() is None:
                self.process.send_signal(2)
            try:
                self.process.communicate(timeout=5)
            except sp.TimeoutExpired as error:
                raise LinuxError("The encoding worker has not stopped yet.") from error
            self.process = None
        self.owner = None
        return {"stopped": True}


if __name__ == "__main__":
    if sys.argv[1] == "encode":
        try:
            print(json.dumps(encode(sys.argv[2], int(sys.argv[3]), int(sys.argv[4]), json.loads(sys.argv[5]), *sys.argv[6:])))
        except sp.TimeoutExpired:
            sys.exit(124)
    elif sys.argv[1] == "baseline":
        for i in range(10):
            print(json.dumps(trial(i, BASE)), flush=True)
    else:
        try:
            print(json.dumps(trial(int(sys.argv[1]), json.loads(sys.argv[2]), int(sys.argv[3]), *sys.argv[4:])))
        except sp.CalledProcessError as exc:
            sys.exit(124 if exc.returncode == 124 else 1)
        except sp.TimeoutExpired as exc:
            sys.exit(125 if exc.timeout == 100 else 124)
