"""Linux /proc diagnostics and bounded cgroup v2 control for dedicated user scopes."""
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

PROC = Path("/proc")
CG = Path("/sys/fs/cgroup")
MIB = 1 << 20
DEMOS = {"gzip": ["/usr/bin/gzip", "-1c"], "sha256sum": ["/usr/bin/sha256sum"]}
OPT_IN = re.compile(r"forkos-optin-[a-z0-9-]{1,32}\.scope")
DEFAULT = dict(quota=0, weight=100, high=0, io_weight=100)


class LinuxError(ValueError):
    pass


def read(path, default=""):
    try:
        return path.read_text(errors="replace").strip()
    except OSError:
        return default


def fields(path):
    return {a.strip(":"): int(b) for a, b, *_ in
            (line.split() for line in read(path).splitlines() if len(line.split()) >= 2) if b.isdigit()}


def stat(path):
    raw = (path / "stat").read_text(errors="replace")
    data = raw[raw.rindex(")") + 2:].split()
    return data


def identity(pid):
    path = PROC / str(pid)
    try:
        owner = path.stat().st_uid
        data = stat(path)
    except (OSError, IndexError, ValueError) as exc:
        raise LinuxError("The application is no longer available. Refresh discovery.") from exc
    if pid <= 1 or owner != os.getuid():
        raise LinuxError("Select a process owned by this Linux user.")
    if data[0] in ("Z", "X"):
        raise LinuxError("The selected process exited.")
    return str(pid) + "-" + data[19]


def group_of(pid):
    entry = read(PROC / str(pid) / "cgroup")
    if not entry.startswith("0::/") or ".." in entry.split("/"):
        return None
    return CG / entry[4:]


def opt_in(group):
    return bool(group and OPT_IN.fullmatch(group.name) and
                group.parent == user_slice() and group.is_dir())


def user_slice():
    uid = os.getuid()
    return CG / f"user.slice/user-{uid}.slice/user@{uid}.service/app.slice"


def selected(key):
    if not re.fullmatch(r"[0-9]{1,9}-[0-9]{1,22}", key):
        raise LinuxError("Choose an application from discovery.")
    pid = int(key.split("-")[0])
    if identity(pid) != key:
        raise LinuxError("The application changed. Refresh discovery.")
    return pid


def describe(pid, labels):
    path = PROC / str(pid)
    key = identity(pid)
    status = fields(path / "status")
    name = read(path / "comm")[:48]
    group = group_of(pid)
    return dict(key=key, pid=pid, name=labels.get(pid, name), executable=name,
                rss=round(status.get("VmRSS", 0) / 1024, 1), threads=status.get("Threads", 0),
                scope=group.name if opt_in(group) else None)


def control(*args):
    try:
        return subprocess.check_output(["systemctl", "--user", *args], stderr=subprocess.DEVNULL,
                                       stdin=subprocess.DEVNULL, text=True, timeout=3).strip()
    except (OSError, subprocess.SubprocessError) as exc:
        raise LinuxError("The systemd user manager rejected the scope operation.") from exc


def settings(group):
    maximum, period = (group / "cpu.max").read_text().split()
    high = (group / "memory.high").read_text().strip()
    return dict(quota=0 if maximum == "max" else round(int(maximum) * 100 / int(period), 4),
                high=0 if high == "max" else int(high) / MIB,
                weight=int((group / "cpu.weight").read_text()),
                io_weight=fields(group / "io.weight").get("default", 100))


def psi(path):
    match = re.search(r"^some .*?total=(\d+)", read(path), re.M)
    return int(match[1]) if match else None


def snapshot(key, scope=None):
    pid = selected(key)
    path = PROC / str(pid)
    data = stat(path)
    io = fields(path / "io")
    threads = {}
    for n, thread in enumerate((path / "task").iterdir()):
        if n >= 256:
            break
        try:
            t = stat(thread)
            threads[(thread.name, t[19])] = int(t[11]) + int(t[12])
        except (OSError, IndexError, ValueError):
            continue
    mem = fields(PROC / "meminfo")
    clock = os.sysconf("SC_CLK_TCK")
    cpu = (int(data[11]) + int(data[12])) / clock
    rss = int(data[21]) * os.sysconf("SC_PAGE_SIZE")
    throttled = None
    if scope:
        stats = fields(scope / "cpu.stat")
        cpu = stats["usage_usec"] / 1e6
        throttled = stats.get("nr_throttled")
        rss = int((scope / "memory.current").read_text())
    pressure = {name: psi(scope / (name + ".pressure") if scope else PROC / "pressure" / name)
                for name in ("cpu", "memory", "io")}
    cores = {}
    for line in read(PROC / "stat").splitlines():
        if re.match(r"cpu\d+ ", line):
            k, *values = line.split()
            v = list(map(int, values[:8]))
            cores[k] = (sum(v), v[3] + v[4])
    if selected(key) != pid:
        raise LinuxError("Process changed during measurement.")
    return dict(at=time.monotonic(), cpu=cpu, mem=rss, io=io, threads=threads, state=data[0],
                available=round(mem.get("MemAvailable", 0) / 1024), throttled=throttled,
                faults=int(data[9]), pressure=pressure, cores=cores, scope=bool(scope),
                gpu=next((int(s) for p in Path("/sys/class/drm").glob("card*/device/gpu_busy_percent")
                          if (s := read(p)).isdigit()), None))


def delta(a, b, peak):
    elapsed = b["at"] - a["at"]
    def diff(x, y):
        return None if x is None or y is None or y < x else y - x

    def rate(metric):
        amount = diff(a["io"].get(metric), b["io"].get(metric))
        return round(amount / elapsed / MIB, 3) if amount is not None else None

    pressure = {}
    for name, value in b["pressure"].items():
        us = diff(a["pressure"][name], value)
        pressure[name] = round(us / elapsed / 10000, 2) if us is not None else None
    cores = {}
    for k, (total, idle) in b["cores"].items():
        t, i = a["cores"].get(k, (total, idle))
        if total > t:
            cores[k] = round(100 * (1 - (idle - i) / (total - t)), 1)
    ticks = [v - a["threads"][k] for k, v in b["threads"].items() if k in a["threads"]]
    hot = min(100, round(100 * max(ticks) / os.sysconf("SC_CLK_TCK") / elapsed, 1)) if ticks else None
    return dict(seconds=round(elapsed, 2), cpu=round(100 * (b["cpu"] - a["cpu"]) / elapsed, 2),
                peak_mib=round(max(peak, a["mem"], b["mem"]) / MIB, 2), read_mib_s=rate("rchar"),
                disk_read=rate("read_bytes"), disk_write=rate("write_bytes"), gpu=b["gpu"],
                available=b["available"], pressure=pressure, scope=b["scope"], state=b["state"],
                hot_thread=hot, cores=cores, major_faults=b["faults"] - a["faults"],
                throttles=diff(a["throttled"], b["throttled"]))


def diagnoses(m):
    p = m["pressure"]
    where = "App scope" if m["scope"] else "Linux guest"
    signals = []
    if m["throttles"]:
        signals.append(f"CPU quota reached in {m['throttles']} scheduling periods.")
    if (m["hot_thread"] or 0) >= 85:
        signals.append(f"One thread used {m['hot_thread']}% of one CPU. More cores may not help it.")
    elif m["cpu"] >= 110:
        signals.append("Several CPU cores are doing work.")
    if (p["memory"] or 0) >= 1:
        signals.append(f"{where} memory stalls reached {p['memory']}% of the window.")
    if m["major_faults"] >= 10:
        signals.append(f"{m['major_faults']} major page faults required loading pages.")
    if (p["io"] or 0) >= 3 or m["state"] == "D":
        signals.append(f"{where} I/O pressure or a blocked thread suggests waiting on I/O.")
    if (p["cpu"] or 0) >= 10 and not m["throttles"]:
        signals.append(f"{where} runnable work waited for CPU for {p['cpu']}% of the window.")
    if (m["gpu"] or 0) >= 90:
        signals.append("High device GPU activity. Process attribution is unavailable.")
    return signals or ["No clear bottleneck in this window. Check workload demand and application latency."]


class LinuxLab:
    def __init__(self):
        self.owner = self.child = self.scope = None
        self.previous = {}
        self.generation = 0

    def discover(self, labels):
        apps = []
        for path in PROC.iterdir():
            if path.name.isdigit():
                try:
                    apps.append(describe(int(path.name), labels))
                except (OSError, ValueError, IndexError):
                    continue
        apps.sort(key=lambda app: (not app["scope"], -app["rss"]))
        root = user_slice()
        available = (shutil.which("systemd-run") and shutil.which("systemctl") and
                     {"cpu", "memory"} <= set(read(root / "cgroup.controllers").split()))
        return dict(apps=apps[:256], cpus=len(os.sched_getaffinity(0)), managed=bool(available),
                    io="io" in read(root / "cgroup.controllers").split(),
                    demos=[k for k, v in DEMOS.items() if available and os.access(v[0], os.X_OK)])

    def inspect(self, key):
        pid = selected(key)
        b = snapshot(key)
        a = self.previous.get(key)
        if not a or b["at"] - a["at"] > 15 or b["at"] - a["at"] < .5:
            if not a or b["at"] - a["at"] > 15:
                self.previous[key] = b
                if len(self.previous) > 24:
                    self.previous.pop(next(iter(self.previous)))
            return {"pid": pid, "sample": None}
        self.previous[key] = b
        sample = delta(a, b, 0)
        sample["signals"] = diagnoses(sample)
        return {"pid": pid, "sample": sample}

    def guard(self, run_id):
        if not self.owner or self.owner != run_id:
            raise LinuxError("This task does not own a Linux scope.")
        if (self.scope.stat().st_ino != self.inode or group_of(selected(self.key)) != self.scope
                or (self.child and self.child.poll() is not None)):
            raise LinuxError("The workload left its original scope.")

    def start(self, run_id, target, max_cpu, max_mib):
        if self.owner or not re.fullmatch("[a-f0-9]{12}", run_id):
            raise LinuxError("Check the active Linux task.")
        if not 15 <= max_cpu <= 6400 or not 64 <= max_mib <= 65536:
            raise LinuxError("Use a valid CPU and memory budget.")
        self.child = self.scope = None
        self.owner = run_id
        self.max_cpu, self.max_mib = max_cpu, max_mib
        self.changed = False
        try:
            if target in DEMOS:
                unit = f"forkos-lab-{run_id}.scope"
                with open("/dev/zero", "rb") as source:
                    self.child = subprocess.Popen(["systemd-run", "--user", "--scope", "--quiet",
                        "--unit=" + unit, "-p", "CPUWeight=100", "-p", "MemoryAccounting=yes",
                        "--", *DEMOS[target]], stdin=source, stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL)
                self.scope = user_slice() / unit
                deadline = time.monotonic() + 3
                while time.monotonic() < deadline:
                    pids = read(self.scope / "cgroup.procs").split()
                    if pids and read(PROC / pids[0] / "comm") == target:
                        break
                    if self.child.poll() is not None:
                        raise LinuxError("Could not launch the demo. Check systemd --user and cgroup delegation.")
                    time.sleep(.05)
                else:
                    raise LinuxError("The Linux workload did not start in time.")
                self.key = identity(int(pids[0]))
                self.name = target
            else:
                pid = selected(target)
                group = group_of(pid)
                if not opt_in(group):
                    raise LinuxError("Only an explicitly opted-in user scope can be managed.")
                self.scope, self.key, self.name = group, target, group.name
            self.inode = self.scope.stat().st_ino
            self.guard(run_id)
            self.io = (self.scope / "io.weight").is_file()
            if not all((self.scope / name).is_file() for name in ("cpu.max", "cpu.weight", "memory.high")):
                raise LinuxError("Scope requires CPU and memory accounting. Follow the opt-in command in the lab.")
            self.config = settings(self.scope)
            if self.config != DEFAULT:
                raise LinuxError("Use a fresh opt-in scope with default resource settings.")
            self.reset()
            return self.receipt()
        except Exception:
            self.close()
            raise

    def reset(self):
        self.generation += 1
        self.window, self.peak, self.latest = 0, 0, None
        self.base = None
        self.settle = time.monotonic() + .45

    def receipt(self):
        return dict(pid=selected(self.key), platform="Linux · " + self.name,
                    generation=self.generation, input_hash=self.key, config=self.config,
                    io_supported=self.io, sample=self.latest)

    def observe(self, run_id):
        self.guard(run_id)
        if settings(self.scope) != self.config:
            self.changed = False
            raise LinuxError("Scope settings changed outside the lab. Check the user scope.")
        if time.monotonic() >= self.settle:
            b = snapshot(self.key, self.scope)
            self.peak = max(self.peak, b["mem"])
            if self.base is None:
                self.base = b
            elif b["at"] - self.base["at"] >= 2:
                sample = delta(self.base, b, self.peak)
                if self.child and sample["read_mib_s"] is None:
                    raise LinuxError("Linux did not report workload input progress.")
                self.window += 1
                self.latest = dict(sample, window=self.window, signals=diagnoses(sample))
                self.base, self.peak = b, b["mem"]
        return self.receipt()

    def apply(self, cfg):
        props = ["CPUQuota=" + (f"{cfg['quota']}%" if cfg["quota"] else ""),
                 f"CPUWeight={cfg['weight']}",
                 "MemoryHigh=" + (f"{int(cfg['high'])}M" if cfg["high"] else "infinity")]
        if self.io:
            props.append(f"IOWeight={cfg['io_weight']}")
        control("set-property", "--runtime", self.scope.name, *props)
        actual = settings(self.scope)
        if actual != cfg:
            raise LinuxError("Linux did not confirm all requested resource settings.")
        self.config = actual

    def configure(self, run_id, quota, weight, high, io_weight):
        self.guard(run_id)
        cfg = dict(quota=quota, weight=weight, high=high, io_weight=io_weight)
        if cfg != DEFAULT and not (10 <= quota <= self.max_cpu and weight in (50, 100, 150)
                and high in (0, self.max_mib) and io_weight in ((50, 100, 150) if self.io else (100,))):
            raise LinuxError("Resource proposal exceeds the selected limits or available controls.")
        if settings(self.scope) != self.config:
            self.changed = False
            raise LinuxError("Scope settings changed outside the lab.")
        self.changed = True
        self.apply(cfg)
        self.reset()
        return self.receipt()

    def stop(self, run_id):
        if not self.owner or self.owner != run_id:
            raise LinuxError("Select the active Linux task.")
        self.close()
        return {"stopped": True}

    def close(self):
        try:
            if self.child:
                if self.child.poll() is None:
                    self.child.terminate()
                    try:
                        self.child.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        self.child.kill()
                        self.child.wait(timeout=2)
            elif (self.owner and self.changed and self.scope.exists()
                  and self.scope.stat().st_ino == self.inode):
                self.apply(DEFAULT)
        finally:
            self.owner = self.child = self.scope = None
