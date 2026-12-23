"""Closed-loop tuning with fresh measurements after each change."""

import asyncio
import logging
import uuid
from typing import Literal

from openai import APIConnectionError, APIStatusError
from pydantic import BaseModel, ConfigDict, Field

from .performance_agent import EncodingProposal, GraphicsProposal, LinuxGraphicsProposal, LinuxProposal, Query, live_choice, reference_choice
from .game_lab import SCALES
from .search_lab import BATCHES, WORKERS
from .task_log import now

log = logging.getLogger(__name__)
PROFILES = {"memory": (8, 64), "queue": (2, 8), "balanced": (4, 32)}


class TaskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    mode: Literal["demo", "live"] = "demo"
    monitor: bool = False
    web: bool = True
    profile: Literal["memory", "queue", "balanced"] = "memory"
    rate: Literal[20, 60] = 20
    max_mib: int = Field(default=56, ge=16, le=256)
    max_p95_ms: int = Field(default=200, ge=10, le=3000)
    max_trials: int = Field(default=4, ge=1, le=8)


class LoadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    rate: Literal[20, 60]


class GameRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    workload: Literal["game"]
    host: Literal["windows", "linux"] = "windows"
    mode: Literal["demo", "live"] = "demo"
    monitor: bool = True
    web: bool = True
    profile: Literal["quality", "balanced"] = "quality"
    min_fps: int = Field(default=24, ge=5, le=90)
    max_cpu: int = Field(default=80, ge=1, le=100)
    max_mib: int = Field(default=2048, ge=128, le=16384)
    max_trials: int = Field(default=4, ge=1, le=8)


class LinuxRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    workload: Literal["linux"]
    mode: Literal["demo", "live"] = "demo"
    monitor: bool = False
    web: bool = True
    target: str = Field(pattern=r"^(gzip|sha256sum|[0-9]{1,9}-[0-9]{1,22})$")
    max_cpu: int = Field(default=75, ge=15, le=6400)
    max_mib: int = Field(default=256, ge=64, le=65536)
    min_read: int = Field(default=5, ge=0, le=100000)
    max_trials: int = Field(default=4, ge=1, le=8)


class EncodingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    workload: Literal["encoding"]
    mode: Literal["demo", "live"] = "demo"
    monitor: bool = False
    web: bool = True
    profile: Literal["quiet", "busy", "benchmark"] = "quiet"
    max_cpu: int = Field(default=60, ge=30, le=60)
    max_mib: Literal[1024] = 1024
    min_fps: int = Field(default=25, ge=5, le=90)
    min_ssim: float = Field(default=.98, ge=.9, le=1)
    max_trials: int = Field(default=4, ge=1, le=8)


class ToolError(RuntimeError):
    pass


def violations(sample, goal):
    if "min_read" in goal:
        checks = {"cpu": sample["cpu"] <= goal["max_cpu"], "memory": sample["peak_mib"] <= goal["max_mib"]}
        if goal["min_read"]:
            checks["input"] = (sample["read_mib_s"] or 0) >= goal["min_read"]
        return [name for name, passed in checks.items() if not passed]
    if "min_fps" in goal:
        checks = {"fps": sample["fps"] >= goal["min_fps"], "cpu": sample["cpu"] <= goal["max_cpu"],
                  "memory": sample["peak_mib"] <= goal["max_mib"]}
        if "min_ssim" in goal:
            checks["quality"] = sample["ssim"] >= goal["min_ssim"]
        if "min_bytes" in goal:
            checks["bytes_below_min"] = sample["bytes"] >= goal["min_bytes"]
        if "max_bytes" in goal:
            checks["bytes_above_max"] = sample["bytes"] <= goal["max_bytes"]
        return [name for name, passed in checks.items() if not passed]
    checks = {
        "memory": sample["peak_mib"] <= goal["max_mib"],
        "latency": sample["p95_ms"] <= goal["max_p95_ms"],
        "throughput": sample["rps"] >= goal["min_rps"],
        "queue": sample["queued"] == 0,
        "output": sample["correct"] == sample["requests"] == goal["rate"],
    }
    return [name for name, passed in checks.items() if not passed]


def label(config):
    if "preset" in config:
        cap = f"{config['cpu']}%" if config["cpu"] else "unlimited"
        threads = "1 thread" if config["threads"] == 1 else f"{config['threads'] or 'auto'} threads"
        return (f"{config['preset']} · {threads} · CRF {config['crf']} · "
                f"CPU {cap} · weight {config['weight']}")
    if "quota" in config:
        cpu = f"{config['quota']:g}%" if config["quota"] else "unlimited"
        ram = f"{config['high']:g} MiB" if config["high"] else "off"
        return f"CPU quota {cpu} · weight {config['weight']} · MemoryHigh {ram}"
    if "scale" in config:
        aa = ["off", "2×", "4×"][config["aa"]]
        extra = ""
        if "cpu_limit" in config:
            quota = f"{config['cpu_limit']}%" if config["cpu_limit"] else "off"
            high = f"{config['high']} MiB" if config["high"] else "off"
            extra = f" · quota {quota} · weight {config['weight']} · MemoryHigh {high}"
        return (f"{config['scale']}% scale · shadows {'on' if config['shadows'] else 'off'} · "
                f"MSAA {aa} · {config['cap']} FPS cap{extra}")
    return f"{config['workers']} workers × {config['batch']} pages"


class Harness:
    def __init__(self, connection, journal, settings, request):
        self.connection = connection
        self.journal = journal
        self.settings = settings
        self.request = request
        self.game = isinstance(request, GameRequest)
        self.linux_game = self.game and request.host == "linux"
        self.linux = isinstance(request, LinuxRequest)
        self.encoding = isinstance(request, EncodingRequest)
        self.search = isinstance(request, TaskRequest)
        self.rate = request.rate if self.search else None
        self.observe_tool = "observe_game" if self.game else "observe_search"
        self.configure_tool = "configure_game" if self.game else "configure_search"
        self.stop_tool = "stop_game" if self.game else "stop_search_lab"
        if self.encoding:
            self.observe_tool, self.configure_tool, self.stop_tool = "observe_encoding", "configure_encoding", "stop_encoding"
            self.clip = 5 if request.profile == "busy" else 0
            self.seconds = 10
            self.encoding_docs = None
        if self.linux_game:
            self.observe_tool = "observe_linux_game"
            self.configure_tool = "configure_linux_game"
            self.stop_tool = "stop_linux_game"
        if self.linux:
            self.observe_tool, self.configure_tool, self.stop_tool = "observe_linux", "configure_linux", "stop_linux_lab"
        self.pending_load = None
        self.task = None
        self.last_window = 0
        self.started_replica = False
        self.state = {
            "id": uuid.uuid4().hex[:12], "started": now(), "active": True, "status": "starting",
            "request": request.model_dump(), "model": settings.model if request.mode == "live" else "Scripted reference",
            "summary": "Starting Godot TPS." if self.game else "Starting an isolated search replica.",
            "episode": 0, "attempt": 0, "windows": 0,
            "calls": 0, "tokens": 0, "goal": self.goal(), "verified": None, "outcomes": [],
            "samples": [], "events": [], "context": {}, "sources": [], "passes": 0,
        }

    def goal(self):
        if self.encoding:
            return dict(min_fps=self.request.min_fps, max_cpu=self.request.max_cpu, max_mib=self.request.max_mib,
                        min_ssim=self.request.min_ssim, fresh_windows=2)
        if self.linux:
            return {"max_cpu": self.request.max_cpu, "max_mib": self.request.max_mib,
                    "min_read": self.request.min_read, "fresh_windows": 2}
        if self.game:
            return {"min_fps": self.request.min_fps, "max_cpu": self.request.max_cpu,
                    "max_mib": self.request.max_mib, "fresh_windows": 2}
        return {"rate": self.rate, "max_mib": self.request.max_mib, "max_p95_ms": self.request.max_p95_ms,
                "min_rps": round(.9 * self.rate, 2), "max_queued": 0, "correct_percent": 100, "fresh_windows": 2}

    def note(self, kind, title, detail, *, status=None, tool=None, **data):
        s = self.state
        if status:
            s.update(status=status, summary=detail)
        events = s["events"]
        events.append({"id": events[-1]["id"] + 1 if events else 1, "at": now(), "kind": kind,
                       "title": title, "detail": detail, "tool": tool, "data": data})
        del events[:-96]
        self.journal.save(s)

    async def call(self, tool, **arguments):
        result = await self.connection.call(tool, **arguments)
        if not result.get("ok"):
            raise ToolError(result.get("error", f"Failed to run {tool}."))
        return result

    def adopt(self, receipt):
        s = self.state
        if s.get("input_hash", receipt["input_hash"]) != receipt["input_hash"]:
            raise ToolError("The workload identity changed during the experiment.")
        s.update({key: receipt[key] for key in ("config", "platform", "pid", "generation", "input_hash")})
        s.update(latest=None, passes=0)
        self.last_window = 0

    async def start(self):
        if self.encoding:
            tool, title = "start_encoding", "FFmpeg source opened"
            args = dict(max_cpu=self.request.max_cpu)
            if getattr(self, "max_crf", 24) != 24:
                args["max_crf"] = self.max_crf
        elif self.linux:
            tool, title = "start_linux_lab", "Linux workload attached"
            args = dict(target=self.request.target, max_cpu=self.request.max_cpu, max_mib=self.request.max_mib)
        elif self.game:
            tool = "start_linux_game" if self.linux_game else "start_game"
            args = {"profile": self.request.profile, "min_fps": self.request.min_fps,
                    "max_cpu": self.request.max_cpu, "max_mib": self.request.max_mib}
            title = "Launching Linux Godot TPS" if self.linux_game else "Launching Godot TPS"
        else:
            tool = "start_search_lab"
            w, b = PROFILES[self.request.profile]
            args = {"workers": w, "batch": b, "rate": self.rate}
            title = "Search replica started"
        result = await self.call(tool, run_id=self.state["id"], **args)
        self.started_replica = True
        try:
            if self.linux:
                self.state["io_supported"] = result["io_supported"]
            if self.linux_game:
                self.state.update(logical_cpus=result["logical_cpus"], scope=result["scope"])
            self.adopt(result)
            self.note("tool", title, label(result["config"]), tool=tool, receipt=result, status="measuring")
        except Exception:
            await self.call(self.stop_tool, run_id=self.state["id"])
            self.started_replica = False
            raise
        self.task = asyncio.create_task(self.run())

    async def stop(self):
        if self.task and not self.task.done():
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
        # A task cancelled before its coroutine started never entered the finally block.
        if self.started_replica:
            await self.finish("stopped", "Stopped by the operator.")

    def change_load(self, rate):
        if not self.search:
            raise ToolError("Request rate applies to search tasks only.")
        if (not self.request.monitor or self.state["status"] not in {"monitoring", "watching"}
                or not self.state["active"] or self.pending_load):
            raise ToolError("Wait until the monitor is watching a stable configuration.")
        if self.rate == rate:
            raise ToolError("Choose a different request rate.")
        self.pending_load = rate
        self.note("control", "Workload switch requested", f"Next measurement will use {rate} requests/s.",
                  status="switching")

    async def sample(self):
        s = self.state
        timeout = (180 if not s["windows"] else 45) if self.game else 18
        options = {}
        if self.encoding:
            timeout = 330
            options = dict(index=self.clip, seconds=self.seconds)
            if s["goal"].get("stress", "none") != "none":
                options["stress"] = s["goal"]["stress"]
        deadline = asyncio.get_running_loop().time() + timeout
        while asyncio.get_running_loop().time() < deadline:
            receipt = await self.call(self.observe_tool, run_id=s["id"], **options)
            if any(s[k] != receipt[k] for k in ("generation", "input_hash", "config", "pid")):
                raise ToolError("The measured process or input no longer matches this experiment.")
            sample = receipt["sample"]
            if sample and sample["window"] > self.last_window:
                self.last_window = sample["window"]
                s["windows"] += 1
                failed = violations(sample, s["goal"])
                row = {"sequence": s["windows"], "at": now(), "config": s["config"], "sample": sample,
                       "failed": failed, "generation": s["generation"], "pid": s["pid"]}
                s["samples"].append(row)
                del s["samples"][:-36]
                s["latest"] = row
                s["passes"] = 0 if failed else min(2, s["passes"] + 1)
                if failed or s["status"] not in {"monitoring", "watching", "switching"}:
                    if s["status"] != "watching" or s["windows"] % 20 == 0:
                        detail = (f"{sample['cpu']}% CPU · {sample['peak_mib']} MiB · {sample['read_mib_s']} MiB/s input"
                                  if self.linux else f"{sample['fps']} FPS · {sample['cpu']}% CPU · {sample['peak_mib']} MiB"
                                  if self.game or self.encoding else f"{sample['peak_mib']} MiB · {sample['p95_ms']} ms p95 · "
                                  f"{sample['rps']} correct/s · {sample['queued']} waiting.")
                        if self.encoding:
                            load = "busy" if sample["busy"] else "quiet"
                            detail += f" · SSIM {sample['ssim']} · {load} · {self.seconds}s clip {self.clip + 1}"
                        self.note("evidence", f"Window {s['windows']} · " + (", ".join(failed) if failed else "passed"),
                                  detail, tool=self.observe_tool, measurement=row)
                elif s["windows"] % 10 == 0:
                    self.journal.save(s)
                return row
            await asyncio.sleep(.7 if self.encoding else .25)
        if self.linux_game:
            raise ToolError("No fresh Linux frames. Check ~/.local/share/forkos-tps/game.log and the game window.")
        if self.game:
            raise ToolError("No fresh frames. Keep the level visible and check .forkos/godot/game.log.")
        raise ToolError("Timed out waiting for a fresh workload measurement.")

    async def verify(self):
        first = await self.sample()
        if first["failed"]:
            return first
        second = await self.sample()
        if self.search and first["sample"]["result_hash"] != second["sample"]["result_hash"]:
            second["failed"].append("output")
            self.state["passes"] = 0
        return second

    async def guidance(self, query, web, linux=False):
        s = self.state
        tool = "search_game_runbook" if self.game else "search_performance_runbook"
        if self.encoding:
            tool = "search_encoding_runbook"
        if self.linux or linux:
            tool = "search_linux_runbook"
        if web:
            tool = "browse_performance_docs"
        if web and self.encoding and self.encoding_docs is not None:
            result = await self.encoding_docs
            self.encoding_docs = None
            if not result.get("matches"):
                result = await self.call(tool, query=query)
        else:
            result = await self.call(tool, query=query)
        hits = result["matches"]
        s["sources"].extend(hits)
        s["context"]["guidance"] = s["sources"][:]
        s["context"]["lookups"].append({"query": query, "tool": tool, "matches": len(hits),
                                        "indexes": result.get("indexes", []),
                                        "unavailable": result.get("unavailable", [])})
        if web:
            detail = " · ".join(hit["title"] for hit in hits) or "No web passage available. Using local guidance."
            if result.get("unavailable") and hits:
                detail += " · Some sources were unavailable."
        else:
            detail = " · ".join(hit["heading"] for hit in hits) or "No local runbook matched."
        self.note("web" if web else "rag", "Official documentation" if web else "Local runbook", detail,
                  tool=tool, query=query, result=result)

    async def plan(self, allow_browse):
        s = self.state
        context = s["context"]
        context["remaining_trials"] = self.request.max_trials - s["attempt"]
        if self.request.mode == "demo":
            if self.encoding:
                preset = ["faster", "veryfast", "superfast", "ultrafast"][s["attempt"] % 4]
                return EncodingProposal(preset=preset, threads=4 if s["attempt"] < 4 else 2, crf=23,
                                        cpu=max(30, self.request.max_cpu - 2), weight=100,
                                        reason="Test the next preset in the scripted sequence.")
            if self.linux:
                limit = self.request.max_cpu
                ratio = (.92, .97, .85, .99, .80, .75, .70, .65)[s["attempt"]]
                return LinuxProposal(quota=max(10, int(limit * ratio)), weight=100, high=self.request.max_mib,
                                     io_weight=100, reason=f"Test a quota below {limit}% and check input progress.")
            if self.game:
                cap = min(120, self.request.min_fps + 5)
                options = [(85, True, 0), (75, False, 0), (60, False, 0), (50, False, 0),
                           (75, True, 0), (60, True, 0), (85, False, 0), (50, True, 0), (100, False, 0)]
                tried = [context["baseline"]["config"]] + [t.get("config") for t in context["trials"]]
                for scale, shadows, aa in options:
                    cfg = dict(scale=scale, shadows=shadows, aa=aa, cap=cap)
                    if self.linux_game:
                        misses = context["baseline"]["failed"]
                        limit = self.request.max_cpu
                        cfg.update(cpu_limit=limit if "cpu" in misses and limit >= 10 else 0,
                                   weight=100, high=self.request.max_mib if "memory" in misses else 0)
                        if cfg not in tried:
                            return LinuxGraphicsProposal(**cfg, reason="Test joint controls after missing "
                                                         + ", ".join(misses) + ".")
                        continue
                    if cfg not in tried:
                        return GraphicsProposal(**cfg, reason="Test a new graphics preset after missing "
                                                + ", ".join(context["baseline"]["failed"]) + ".")
            return reference_choice(context)
        if self.encoding and (not self.request.monitor or self.request.profile == "benchmark") and s["calls"] >= 8:
            raise ToolError("Eight model calls used. Review measurements before starting another run.")
        s["calls"] += 1
        choice, tokens = await live_choice(self.connection, self.settings.api_key, self.settings.model,
                                           context, allow_browse)
        s["tokens"] += tokens
        return choice

    async def change(self, config, reason):
        args = {k: v for k, v in config.items() if k != "rate"}
        result = await self.call(self.configure_tool, run_id=self.state["id"], **args, reason=reason)
        if result["config"] != config:
            raise ToolError("The workload did not apply the requested settings.")
        self.adopt(result)
        return result

    def record(self, row, outcome, reason):
        s = self.state
        entry = {key: row[key] for key in ("config", "sample", "failed")}
        entry.update(reason=reason, outcome=outcome, target=s["goal"], input_hash=s["input_hash"])
        s["outcomes"].append(entry)
        del s["outcomes"][:-24]
        s["context"]["trials"].append(entry)
        s["context"]["remaining_trials"] = self.request.max_trials - s["attempt"]
        if outcome == "verified":
            s["verified"] = row
            s["context"]["current"] = row
            self.note("verified", "Target verified", f"{label(row['config'])} passed two fresh windows.", result=row)

    def recoverable_trial_error(self, config, error):
        return False

    async def episode(self, measured=None):
        s = self.state
        s.update(episode=s["episode"] + 1, attempt=0, sources=[], passes=0, verified=None, context={})
        workload = "Godot TPS" if self.game else f"{self.rate} requests/s"
        if self.encoding:
            workload = f"FFmpeg clip {self.clip + 1}"
        if self.linux:
            workload = s["platform"]
        self.note("control", f"Check {s['episode']}", f"Measuring {label(s['config'])} · {workload}.",
                  status="measuring", goal=s["goal"])
        base = measured or await self.verify()
        s["context"] = {
            "task": "Serve correct searches within all limits for two fresh windows.",
            "goal": s["goal"], "platform": s["platform"], "input_hash": s["input_hash"],
            "allowed": {"workers": WORKERS, "batch": BATCHES}, "baseline": base, "current": base,
            "trials": [], "guidance": [], "lookups": [], "remaining_trials": self.request.max_trials,
            "prior_results": self.journal.recall(s["platform"], self.rate),
            "last_other_load": next((e for e in reversed(s["outcomes"]) if e["config"].get("rate") != self.rate), None),
        }
        if self.encoding:
            s["context"].update(workload="encoding", task="Encode 1080p H.264 within all four limits.",
                                allowed=dict(preset=["medium", "fast", "faster", "veryfast", "superfast", "ultrafast"],
                                             threads_range=[1,6], crf_range=[18,getattr(self,"max_crf",24)], cpu_range=[30,self.request.max_cpu],
                                             weight=[100,200,300]), last_other_load=None)
        if self.game:
            s["context"].update(workload="game", task="Maintain FPS, process CPU and RAM during Godot TPS.",
                                allowed={"scale": SCALES, "shadows": [True, False], "aa": [0, 1, 2],
                                         "cap": [max(10, self.request.min_fps), 120]})
        if self.linux_game:
            s["context"].update(workload="linux_game", logical_cpus=s["logical_cpus"])
            s["context"]["allowed"].update(cpu_limit=[0, *range(10, self.request.max_cpu + 1)],
                                            weight=[50, 100, 150], high=[0, self.request.max_mib])
            self.note("control", "Linux game bottleneck indicators", " ".join(base["sample"]["linux"]["signals"]),
                      evidence=base["sample"]["linux"])
        if self.linux:
            s["context"].update(workload="linux", task="Meet resource ceilings and the input rate floor.",
                                allowed={"quota_range": [10, self.request.max_cpu], "weight": [50, 100, 150],
                                         "high": [0, self.request.max_mib],
                                         "io_weight": [50, 100, 150] if s["io_supported"] else [100]})
            self.note("control", "Linux bottleneck indicators", " ".join(base["sample"]["signals"]),
                      evidence=base["sample"])
        if not base["failed"]:
            self.record(base, "verified", "Initial configuration meets all targets.")
            return True
        if "output" in base["failed"]:
            raise ToolError("The baseline returned incorrect search results. Inspect the input before tuning.")
        self.note("control", "Diagnosis", "Checking runbooks and measurements before changing settings.",
                  status="diagnosing")
        memory = "memory" in base["failed"]
        query = ("memory pressure peak resident rss vmhwm batch workers max_workers threadpoolexecutor" if memory else
                 "latency throughput queue backlog qsize threadpoolexecutor max_workers concurrency")
        if self.game:
            query = "godot graphics fps resolution scale shadows msaa cpu ram"
        if self.linux:
            query = "linux cgroup cpu quota memory high io pressure psi stalls"
        if self.encoding:
            query = "ffmpeg libx264 encoder preset crf threads"
        await self.guidance(query, False)
        if self.linux_game or self.encoding:
            await self.guidance("linux cgroup cpu quota memory high pressure", False, linux=True)
        if self.request.web:
            await self.guidance(query, True)
            if self.linux_game:
                await self.guidance("linux cgroup cpu quota memory high pressure psi", True)
        more_docs = self.request.web
        context = s["context"]
        while s["attempt"] < self.request.max_trials:
            if self.encoding and self.request.profile == "benchmark" and s["calls"] >= 8:
                return False
            try:
                choice = await self.plan(more_docs)
            except ValueError:
                s["attempt"] += 1
                context["remaining_trials"] = self.request.max_trials - s["attempt"]
                context["trials"].append({"outcome": "rejected", "reason": "Invalid tool arguments."})
                self.note("decision", "Proposal rejected", "Expected one valid configuration. No changes applied.")
                continue
            if isinstance(choice, Query):
                more_docs = False
                await self.guidance(choice.query, True)
                continue
            s["attempt"] += 1
            context["remaining_trials"] = self.request.max_trials - s["attempt"]
            config = choice.model_dump(exclude={"reason"})
            if self.encoding and config["cpu"] > self.request.max_cpu:
                context["trials"].append({"config": config, "outcome": "rejected", "reason": "Above the CPU ceiling."})
                self.note("decision", "Proposal rejected", "Requested CPU cap exceeds the target.")
                continue
            if self.game and config["cap"] < self.request.min_fps:
                context["trials"].append({"config": config, "outcome": "rejected", "reason": "Cap below FPS goal."})
                self.note("decision", "Proposal rejected", "The frame cap was below the target.")
                continue
            if self.linux_game and any(config[k] not in context["allowed"][k] for k in ("cpu_limit", "high", "weight")):
                context["trials"].append({"config": config, "outcome": "rejected", "reason": "Outside Linux limits."})
                self.note("decision", "Proposal rejected", "Unsupported Linux game settings. No changes applied.")
                continue
            if self.linux and (config["quota"] > self.request.max_cpu or
                               any(config[k] not in context["allowed"][k] for k in ("weight", "io_weight", "high"))):
                context["trials"].append({"config": config, "outcome": "rejected", "reason": "Outside allowed controls."})
                self.note("decision", "Proposal rejected", "Unsupported scope settings. No changes applied.")
                continue
            if self.search:
                config["rate"] = self.rate
            if config == base["config"] or any(v.get("config") == config for v in context["trials"]):
                context["trials"].append({"config": config, "outcome": "rejected", "reason": "Already tested."})
                self.note("decision", "Duplicate proposal", f"{label(config)} already tested. No change applied.")
                continue
            self.note("decision", f"Trial {s['attempt']} · {label(config)}", choice.reason,
                      status="testing", proposal=choice.model_dump())
            receipt = await self.change(config, choice.reason)
            message = ("Encoding a new test clip in an isolated Linux scope." if self.encoding else
                       f"Waiting for fresh measurements from PID {receipt['pid']}.")
            self.note("tool", "Configuration requested", message,
                      status="verifying", tool=self.configure_tool, receipt=receipt)
            try:
                row = await self.verify()
            except ToolError as error:
                if not self.recoverable_trial_error(config, error):
                    raise
                # The worker has exited. Do not invent a sample for the timed-out encode.
                context["trials"].append(dict(config=config, outcome="timed_out", reason=str(error)))
                receipt = await self.change(base["config"], "Roll back a timed-out trial.")
                restored = await self.sample()
                context["current"] = restored
                self.note("rollback", "Timed-out trial restored", str(error), status="diagnosing",
                          tool=self.configure_tool, receipt=receipt, restored=restored)
                continue
            if not row["failed"]:
                self.record(row, "verified", choice.reason)
                return True
            # An unsuccessful experiment is never the starting point for the next proposal.
            receipt = await self.change(base["config"], "Roll back an unsuccessful trial.")
            restored = await self.sample()
            context["current"] = restored
            self.record(row, "rolled_back", choice.reason)
            self.note("rollback", "Previous settings restored", f"Missed {', '.join(row['failed'])}. "
                      f"Restored {label(base['config'])} and measured it again.", status="diagnosing",
                      tool=self.configure_tool, failed=row, receipt=receipt, restored=restored)
            if "output" in row["failed"] or "output" in restored["failed"]:
                raise ToolError("A search output was incorrect. The trial was rolled back.")
            if not restored["failed"]:
                check = await self.sample()
                context["current"] = check
                if self.search and ("output" in check["failed"] or
                                      check["sample"]["result_hash"] != restored["sample"]["result_hash"]):
                    raise ToolError("The search output changed after rollback. Inspect the input.")
                if not check["failed"]:
                    self.record(check, "verified", "Two fresh windows passed after rollback.")
                    return True
        return False

    async def encode_series(self):
        """Score every complete minute once. Short retuning probes never replace misses."""
        s = self.state
        s["segments"] = []
        await self.episode()
        for i in range(10):
            self.clip, self.seconds = i, 60
            self.note("control", f"Scoring segment {i + 1}/10",
                      "Two background CPU workers." if 3 <= i <= 6 else "No added CPU load.", status="measuring")
            row = await self.sample()
            s["segments"].append(row)
            self.journal.save(s)
            if row["failed"] and i < 9:
                if self.request.mode == "live" and s["calls"] >= 8:
                    self.note("control", "Call budget reached", "Measuring the remaining clips without more changes.")
                    continue
                self.seconds = 10
                await self.episode(measured=row)
        passed = sum(not row["failed"] for row in s["segments"])
        return ("completed" if passed == 10 else "needs_review",
                f"{passed}/10 full segments met all four targets. Short probes excluded.")

    async def watch(self, verified, planner_error=None):
        s = self.state
        if verified:
            detail = ("A missed clip triggers a new check." if self.encoding else
                      "Checking each new window. Two consecutive misses trigger a new check.")
            self.note("control", "Monitoring", detail,
                      status="monitoring")
        elif planner_error:
            self.note("control", "Planner unavailable", planner_error + " Monitoring continues without changes.",
                      status="watching")
        else:
            self.note("control", "Trial limit reached", "Still observing. Change the load or wait for recovery.",
                      status="watching")
        misses = 0
        while True:
            if self.pending_load:
                self.rate, self.pending_load = self.pending_load, None
                receipt = await self.call("set_search_load", run_id=s["id"], rate=self.rate)
                self.adopt(receipt)
                s["goal"] = self.goal()
                self.note("tool", "Request load changed", f"Sending {self.rate} requests/s with the existing settings.",
                          tool="set_search_load", receipt=receipt)
                return
            row = await self.sample()
            if self.pending_load:
                continue
            if self.encoding and verified and row["failed"]:
                return
            misses = misses + 1 if row["failed"] else 0
            if verified and misses >= 2:
                self.note("control", "Sustained change", "Two windows missed the targets. Checking the cause.")
                return
            if not verified and s["passes"] >= 2:
                return

    async def run(self):
        status, summary = "failed", "The experiment stopped unexpectedly."
        try:
            if self.encoding and self.request.web:
                # Warm the optional web lookup during the initial encode. Local runbooks remain available.
                self.encoding_docs = asyncio.create_task(self.connection.call(
                    "browse_performance_docs", query="ffmpeg libx264 encoder preset crf threads"))
            while True:
                planner_error = None
                try:
                    if self.encoding and self.request.profile == "benchmark":
                        status, summary = await self.encode_series()
                        break
                    ok = await self.episode()
                except (APIConnectionError, APIStatusError) as error:
                    planner_error = (f"OpenAI returned HTTP {error.status_code}. Check the model, quota and API settings."
                                     if isinstance(error, APIStatusError) else "The live planner could not reach OpenAI.")
                    if not self.request.monitor or (self.encoding and self.request.profile == "benchmark"):
                        status, summary = "failed", planner_error
                        break
                    ok = False
                if not self.request.monitor:
                    if ok:
                        status = "completed"
                        summary = f"{label(self.state['config'])} passed both checks. Verified settings saved."
                    else:
                        status = "needs_review"
                        summary = "Trial limit reached. No verified configuration. Review the measured trade-offs."
                    break
                await self.watch(ok, planner_error)
        except asyncio.CancelledError:
            status, summary = "stopped", "Stopped by the operator."
        except ToolError as error:
            status, summary = "needs_review", str(error)
        except Exception:
            log.exception("Performance task %s failed", self.state["id"])
        finally:
            if self.encoding and self.encoding_docs is not None:
                self.encoding_docs.cancel()
                await asyncio.gather(self.encoding_docs, return_exceptions=True)
            await self.finish(status, summary)

    async def finish(self, status, summary):
        if self.started_replica:
            try:
                await self.call(self.stop_tool, run_id=self.state["id"])
            except Exception:
                status, summary = "failed", "Could not confirm workload shutdown. Check the console."
            self.started_replica = False
        if self.linux and status in {"completed", "stopped"}:
            summary += (" Demo process stopped." if self.request.target in {"gzip", "sha256sum"}
                        else " Released the opt-in scope. Changes were temporary.")
        self.state.update(active=False, ended=now())
        self.note("control", "Task ended", summary, status=status, tool=self.stop_tool)
