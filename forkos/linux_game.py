"""One Godot instance, one transient user scope, one synchronized measurement stream."""
import os
import shutil
import time
from pathlib import Path

if __package__:
    from .game_lab import GameLab, SCALES
    from .linux_lab import LinuxLab, LinuxError, DEFAULT, delta, diagnoses, group_of, identity, settings, snapshot, user_slice
else:
    from game_lab import GameLab, SCALES
    from linux_lab import LinuxLab, LinuxError, DEFAULT, delta, diagnoses, group_of, identity, settings, snapshot, user_slice


HOME = Path.home() / ".local/share/forkos-tps"


class LinuxGame(GameLab):
    engine = HOME / "Godot_v4.7-stable_linux.x86_64"
    demo = HOME / "tps-demo"
    platform = "Linux Godot TPS"
    setup_hint = "Run bash godot/setup_linux.sh from the ForkOS directory in Linux."

    def readiness(self):
        checks = {
            "Linux engine": os.access(self.engine, os.X_OK),
            "TPS level": (self.demo / "level/level.tscn").is_file(),
            "asset cache": (self.demo / ".godot/imported").is_dir(),
            "bridge": all((self.demo / ("forkos_lab." + ext)).is_file() for ext in ("gd", "tscn")),
            "display": bool(os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY")),
            "user scopes": bool(shutil.which("systemd-run") and shutil.which("systemctl") and
                                user_slice().is_dir()),
        }
        return {"ready": all(checks.values()), "checks": checks, "running": bool(self.owner)}

    def send(self, status, stop=False):
        if self.process and getattr(self, "lab", None) and hasattr(self.lab, "config"):
            cfg = self.lab.config
            quota = f"{cfg['quota'] / self.cores:g}%" if cfg["quota"] else "off"
            high = f"{cfg['high']:g} MiB" if cfg["high"] else "off"
            status += f"\nLinux    CPU quota {quota}    Weight {cfg['weight']}    MemoryHigh {high}"
        super().send(status, stop)

    def start(self, run_id, profile, min_fps, max_cpu, max_mib):
        try:
            return super().start(run_id, profile, min_fps, max_cpu, max_mib)
        except (ValueError, OSError) as exc:
            raise LinuxError(str(exc)) from exc

    def launch_prefix(self, run_id):
        if not (os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY")):
            raise LinuxError("No graphical session. Check WSLg or the Linux desktop.")
        self.cores = len(os.sched_getaffinity(0))
        self.lab = LinuxLab()
        self.lab.scope = user_slice() / f"forkos-game-{run_id}.scope"
        return ["systemd-run", "--user", "--scope", "--quiet", "--unit=" + self.lab.scope.name,
                "-p", "CPUWeight=100", "-p", "MemoryAccounting=yes", "--"]

    def attached(self, run_id):
        lab = self.lab
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise LinuxError("Linux game launch failed. Check systemd --user and WSLg.")
            if group_of(self.process.pid) == lab.scope and (lab.scope / "cpu.max").exists():
                break
            time.sleep(.05)
        else:
            raise LinuxError("Could not verify the game PID in its dedicated Linux scope.")
        lab.key = identity(self.process.pid)
        lab.owner, lab.child, lab.name = run_id, self.process, self.platform
        lab.inode = lab.scope.stat().st_ino
        lab.io = False
        lab.config = settings(lab.scope)
        if lab.config != DEFAULT:
            raise LinuxError("Unexpected initial game scope settings.")

    def resources(self, pid):
        return lambda: snapshot(self.lab.key, self.lab.scope)

    def enrich(self, measurement, first, last, peak):
        metrics = delta(first, last, peak)
        metrics["signals"] = diagnoses(metrics)
        if any(name in measurement["renderer"]["gpu"].lower() for name in ("llvmpipe", "softpipe", "swrast")):
            metrics["signals"].insert(0, "Software rendering detected. Rendering and gameplay share the CPU.")
        measurement.update(cpu=round(metrics["cpu"] / self.cores, 2), linux=metrics)

    def observe(self, run_id):
        try:
            result = super().observe(run_id)
        except ValueError as exc:
            raise LinuxError(str(exc)) from exc
        lab = self.lab
        lab.guard(run_id)
        if settings(lab.scope) != lab.config:
            raise LinuxError("The game's Linux resource settings changed outside this session.")
        result.update(input_hash=lab.key, logical_cpus=self.cores, scope=lab.scope.name,
                      kernel=lab.config, config=dict(self.config, cpu_limit=int(lab.config["quota"] / self.cores),
                                                    weight=lab.config["weight"], high=int(lab.config["high"])))
        return result

    def configure(self, run_id, scale, aa, shadows, cap, cpu_limit, weight, high):
        self.check(run_id)
        if (scale not in SCALES or aa not in (0, 1, 2) or type(shadows) is not bool or
                not 10 <= cap <= 120 or weight not in (50, 100, 150)
                or high not in (0, self.goal["max_mib"]) or
                not (cpu_limit == 0 or 10 <= cpu_limit <= self.goal["max_cpu"])):
            raise LinuxError("Unsupported graphics or Linux budget.")
        lab = self.lab
        self.observe(run_id)
        # One generation boundary for both controls. Discard prior frames before applying a quota.
        self.latest = self.applied = None
        desired = dict(DEFAULT, quota=cpu_limit * self.cores, weight=weight, high=high)
        if lab.config != desired:
            lab.apply(desired)
        return super().configure(run_id, scale, aa, shadows, cap)
