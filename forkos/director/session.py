"""Single-writer supervisor. Every asynchronous proposal is scoped to a policy revision."""

import asyncio
import json
import logging
import os
import sys
import time
import uuid
from collections import deque
from contextlib import asynccontextmanager, suppress
from pathlib import Path

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from . import controlled, hypotheses
from .adaptive import adaptive_config
from .controls import BASE, GZIP_LOADS, LOADS, SPACE, legal
from .feedback import assess, next_config, reason
from .policy import PROFILES, initial, policy, read_request
from .review import screen

LOG = logging.getLogger(__name__)
STRATEGIES = (
    "hybrid",
    "traditional",
    "parallel",
    "adaptive",
    "adaptive_parallel",
    "escalate",
    "hypothesis",
    "controlled",
)
ROOT = Path(__file__).resolve().parents[2]


@asynccontextmanager
async def local_tools(distro):
    light = os.getenv("FORKOS_LIVE_LIGHT", "1" if distro else "0") == "1"
    if distro:
        cmd = "wsl.exe"
        args = [
            "-d",
            distro,
            "--",
            "bash",
            "-lc",
            "exec ~/.local/share/forkos-live/venv/bin/python -B -m forkos.director.worker"
            + (" --light" if light else ""),
        ]
    else:
        cmd = sys.executable
        args = ["-B", "-m", "forkos.director.worker"] + (["--light"] if light else [])
    trace = os.getenv("FORKOS_EXPORT_TRACE")
    if trace:
        if distro or light or not trace.isdecimal() or len(trace) > 6:
            raise ValueError(
                "Exports require a full native Linux session and a numeric trace ID."
            )
        args.extend(["--export-trace", trace])
    spec = StdioServerParameters(command=cmd, args=args, cwd=str(ROOT))
    async with (
        stdio_client(spec) as (reader, writer),
        ClientSession(reader, writer) as client,
    ):
        await asyncio.wait_for(client.initialize(), 210 if distro else 120)

        async def call(tool, **kw):
            reply = await asyncio.wait_for(
                client.call_tool(tool, kw), 90 if tool == "sample_services" else 45
            )
            if reply.isError:
                raise RuntimeError(
                    "Linux rejected " + tool + ": " + str(reply.content[0])[:250]
                )
            return json.loads(reply.content[0].text)

        try:
            yield call
        finally:
            with suppress(Exception):
                await call("close_lab")


class Director:
    def __init__(self, model, path, distro=None, factory=local_tools):
        self.model = model
        self.path = Path(path)
        self.factory = factory
        self.distro = distro
        self.strategy = "hybrid"
        self.task = None
        self.run_id = None
        self.stage = "offline"
        self.history = deque(maxlen=90)
        self.events = deque(maxlen=150)
        self.memory = deque(maxlen=12)
        self.reset_experiments()
        self.profiles = {}
        self.revision = 0
        self.mode = "normal"
        self.policy = policy("balanced")
        self.cfg = BASE
        self.inventory = {}
        self.review = False
        self.pending = None
        self.intent_lock = asyncio.Lock()
        self.counter = 0
        self.owner = "traditional"
        self.health = "idle"
        self.until = 0
        self.active = 0
        self.stopping = False

    def record(self, kind, **data):
        if self.run_id:
            with (self.path / (self.run_id + ".jsonl")).open("a", encoding="utf8") as f:
                print(
                    json.dumps(
                        dict(
                            time=time.time(), revision=self.revision, kind=kind, **data
                        ),
                        ensure_ascii=False,
                    ),
                    file=f,
                )

    def event(self, source, title, note, **detail):
        self.counter += 1
        item = {
            "id": self.counter,
            "time": time.time(),
            "revision": self.revision,
            "source": source,
            "title": title,
            "note": note,
            "detail": detail,
        }
        self.events.append(item)
        self.record("event", event=item)

    def view(self):
        return {
            "strategy": self.strategy,
            "strategies": list(STRATEGIES),
            "workloads": list(LOADS),
            "parallel_review": self.parallel and self.pending is not None,
            "session": self.run_id,
            "stage": self.stage,
            "model": self.model.name,
            "active": self.active,
            "health": self.health,
            "revision": self.revision,
            "priority": self.policy,
            "config": self.cfg,
            "load": self.mode,
            "inventory": self.inventory,
            "owner": self.owner,
            "history": list(self.history),
            "experiments": list(self.experiments),
            "events": list(self.events),
            "pressure_seconds": max(0, round(self.until - time.monotonic())),
            "review": self.review,
            "trial_stage": self.pair.stage if self.pair else None,
            "profiles": len(self.profiles),
        }

    @property
    def parallel(self):
        return self.strategy in ("parallel", "adaptive_parallel")

    @property
    def adaptive(self):
        return self.strategy in (
            "adaptive",
            "adaptive_parallel",
            "escalate",
            "hypothesis",
            "controlled",
        )

    def start(self, strategy="hybrid"):
        if strategy not in STRATEGIES:
            raise ValueError("Unknown control strategy.")
        if self.task and not self.task.done():
            raise ValueError("A session is already running.")
        self.strategy = strategy
        self.path.mkdir(parents=True, exist_ok=True)
        self.run_id = uuid.uuid4().hex
        self.events.clear()
        self.history.clear()
        self.reset_experiments()
        self.memory.clear()
        self.profiles.clear()
        self.inventory = {}
        self.cfg = BASE
        self.mode = "normal"
        self.until = 0
        self.policy = policy("balanced")
        self.active = 0
        self.revision += 1
        self.stopping = False
        self.review = False
        self.stage = "starting"
        self.health = "warming"
        self.owner = "traditional"
        self.event(
            "system",
            "Starting Linux services",
            "Creating a private database and starting HTTP and FFmpeg.",
            strategy=self.strategy,
        )
        self.task = asyncio.create_task(self.run())

    async def stop(self, wait=False):
        if self.task and not self.task.done():
            self.stopping = True
            self.stage = "stopping"
            self.revision += 1
            self.invalidate()
            if wait:
                await self.task

    def retire_review(self, note):
        if self.pending:
            if self.pending.done() and not self.pending.cancelled():
                self.pending.exception()
            self.pending.cancel()
            self.pending = None
            self.event(
                "llm",
                "Review cancelled",
                note,
                review_revision=self.request_rev,
                seconds=round(time.monotonic() - self.review_start, 3),
                parallel=self.parallel,
            )

    def invalidate(self):
        self.pair = None
        self.retire_review("A newer request superseded this review.")
        self.review = False
        self.owner = "traditional"

    def ready(self):
        if self.stage != "running":
            raise ValueError("Wait for the Linux session to start.")

    def change(self, p, mode):
        self.ready()
        if mode not in LOADS or (mode in GZIP_LOADS and not self.inventory.get("gzip")):
            raise ValueError("This load is unavailable.")
        self.revision += 1
        self.invalidate()
        self.policy, self.mode = p, mode
        self.health = "switching"

    async def instruct(self, text):
        self.ready()
        if self.intent_lock.locked():
            raise ValueError("A priority request is already being read.")
        async with self.intent_lock:
            name, limits = read_request(text, self.policy)
            source = "local parser"
            rev = self.revision
            if not name:
                source = "LLM language parser"
                self.event(
                    "policy",
                    "Reading priority",
                    "The local model is interpreting the request.",
                )
                try:
                    name = await self.model.intent(text)
                except (
                    httpx.HTTPError,
                    MemoryError,
                    ValueError,
                    KeyError,
                    TypeError,
                    RuntimeError,
                ):
                    raise ValueError(
                        "Model unavailable. Name one priority, such as API, video or balanced."
                    )
                if rev != self.revision:
                    raise ValueError("Request superseded. Check the active policy.")
                if name not in PROFILES:
                    raise ValueError("Name a single primary goal or choose balanced.")
            p = policy(name, limits)
            self.change(p, self.mode)
            self.event("policy", "Priority changed", text, parser=source, policy=p)
            return p

    def inject(self, mode):
        self.change(self.policy, mode)
        self.until = 0 if mode == "normal" else time.monotonic() + 90
        self.event(
            "load",
            "Workload changed",
            mode.title() + (" for 90 seconds." if self.until else " traffic restored."),
        )

    def ask(self):
        self.ready()
        if self.strategy in ("traditional", "adaptive"):
            raise ValueError("Start a hybrid or parallel session for model review.")
        if self.review or self.pending or self.pair or self.owner == "llm":
            raise ValueError("A model review is already in progress.")
        if self.active == self.revision and self.attempts + self.model_trials >= 4:
            raise ValueError("Trial budget reached. Set a new priority or workload.")
        self.review = True
        self.event(
            "operator",
            "Review requested",
            "Inspect the next complete telemetry window.",
        )

    def key(self):
        return (
            self.mode,
            self.policy["priority"],
            tuple(sorted(self.policy["limits"].items())),
        )

    def reset_experiments(self):
        self.pair = None
        self.experiments = []
        self.active_test = None
        self.incident_samples = deque(maxlen=5)

    def finish_experiment(self):
        if self.active_test is None:
            return
        readings = list(self.incident_samples)[-2:]
        if len(readings) != 2 or any(
            r["epoch"] != self.active_test["epoch"] for r in readings
        ):
            raise RuntimeError("trial measurements do not match the applied setting")
        result = hypotheses.compare(self.active_test, readings)
        self.experiments.append(result)
        self.record("experiment", experiment=result)
        self.active_test = None

    def fresh(self):
        self.reset_experiments()
        self.trials = []
        self.attempts = 0
        self.model_trials = 0
        self.good = 0
        self.bad = 0
        self.consulted = False
        self.fallback = None
        self.rejected = []
        self.exhausted = False
        self.owner = "traditional"

    async def apply(self, config, actor, why, *, reset_trace=False):
        if not legal(config):
            raise ValueError("unrecognized command")
        before = self.cfg
        revision = self.active
        extra = {"reset_trace": True} if reset_trace else {}
        reply = await self.call("apply_limits", config=config, load=self.mode, **extra)
        if reset_trace and not reply.get("trace_reset"):
            raise RuntimeError("trial trace not reset")
        if reply["config"] != config:
            raise RuntimeError("configuration mismatch")
        self.cfg = config.copy()
        self.epoch = reply["epoch"]
        if revision != self.revision:
            self.record("superseded", old_revision=revision, readback=reply)
            return
        self.owner = actor
        self.health = "verifying"
        self.good = self.bad = 0
        delta = {k: [before[k], v] for k, v in config.items() if before[k] != v}
        self.event(
            actor,
            "Settings applied" if delta else "Profile applied",
            why,
            changes=delta,
            readback=reply,
            tool="apply_limits",
        )

    async def consult(self, manual):
        # A failed probe is a fallback, not a model decision.
        if not self.parallel and hasattr(self.model, "availability"):
            version = self.active
            state = await self.model.availability()
            if version != self.revision or self.stopping:
                return
            if not state["ready"]:
                self.review = False
                self.consulted = True
                self.event(
                    "system",
                    "Review unavailable",
                    state["message"],
                    availability=state["code"],
                )
                self.health = "checking" if self.trials[-1]["failed"] else "verifying"
                return
        self.review_start = time.monotonic()
        self.screening = []
        self.review = False
        self.consulted = True
        self.exhausted = False
        if not self.parallel:
            self.owner = "llm"
            self.health = "reviewing"
        self.event(
            "llm",
            "LLM intervention",
            "Operator review."
            if manual
            else "Feedback has not resolved " + reason(self.trials[-1]["failed"]) + ".",
            model=self.model.name,
            automatic=not manual,
            parallel=self.parallel,
            origin=self.cfg.copy(),
        )
        self.launch_review()

    def launch_review(self):
        self.call_started = time.monotonic()
        context = {
            "policy": self.policy,
            "trials": list(self.trials[-5:]),
            "previous": [item for item in self.memory if item.get("load") == self.mode][
                -2:
            ],
            "docs": {**self.docs, "load": self.mode, "screening": self.screening},
        }
        if self.strategy in ("hypothesis", "controlled"):
            context["docs"].update(
                preceding_windows=hypotheses.recent(self.incident_samples),
                experiments=list(self.experiments[-2:]),
            )
        pair = self.pair
        self.record("measured_review" if pair else "review", context=context)
        self.request_cfg = self.cfg.copy()
        self.request_misses = set(self.trials[-1]["failed"])
        self.request_epoch = self.epoch

        async def predict():
            if self.parallel and hasattr(self.model, "availability"):
                state = await self.model.availability()
                if not state["ready"]:
                    raise RuntimeError("Model unavailable")
            if pair:
                return await pair.judge(self.model)
            if self.strategy in ("hypothesis", "controlled"):
                return await hypotheses.propose(
                    self.model, **context, nominate_only=self.strategy == "controlled"
                )
            return await self.model.plan(**context)

        self.pending = asyncio.create_task(predict())
        # No call can hold up fallback indefinitely, even if its HTTP stream stalls.
        task = self.pending
        deadline = asyncio.get_running_loop().call_later(
            max(
                0.1,
                (600 if os.getenv("FORKOS_LONG_REVIEW") == "1" else 150)
                - (time.monotonic() - self.review_start),
            ),
            task.cancel,
        )
        task.add_done_callback(lambda _: deadline.cancel())
        self.request_rev = self.active

    async def resolve(self):
        task, self.pending = self.pending, None
        self.pair = None
        if self.request_rev != self.revision or self.stopping:
            return
        self.owner = "traditional"
        if task.cancelled():
            self.event(
                "system",
                "Review timed out",
                "The session kept running. Traditional feedback continues.",
            )
            self.health = "checking" if self.trials[-1]["failed"] else "verifying"
            return
        try:
            result = task.result()
            if (
                not legal(result["config"])
                or result["decision"] not in ("hold", "try")
                or not isinstance(result.get("observation"), str)
            ):
                raise ValueError("unrecognized proposal")
            if "ranked" in result and (
                not isinstance(result["ranked"], list)
                or len(result["ranked"]) > 3
                or not all(
                    isinstance(x, dict)
                    and legal(x.get("config"))
                    and isinstance(x.get("action"), str)
                    for x in result["ranked"]
                )
            ):
                raise ValueError("unrecognized proposal")
        except (
            httpx.HTTPError,
            MemoryError,
            ValueError,
            KeyError,
            TypeError,
            RuntimeError,
        ) as exc:
            self.event(
                "llm",
                "Model unavailable",
                (
                    "Not enough free RAM to load the local model."
                    if isinstance(exc, MemoryError)
                    else "Check Ollama and the model response."
                )
                + " Traditional feedback continues.",
                error=type(exc).__name__,
            )
            self.health = "checking" if self.trials[-1]["failed"] else "verifying"
            return
        if self.strategy == "controlled" and "nominations" in result:
            await controlled.begin(self, result)
            return
        self.event(
            "llm",
            "Model returned",
            result["observation"],
            proposal=result,
            parallel=self.parallel,
            origin=self.request_cfg,
            request_epoch=self.request_epoch,
            latest_epoch=self.epoch,
            seconds=round(time.monotonic() - self.call_started, 2),
        )
        latest = self.trials[-1]
        skip = None
        if not latest["failed"]:
            skip = "The latest sample meets every target."
        elif self.parallel and set(latest["failed"]) != self.request_misses:
            skip = "The failing targets changed during inference."
        elif self.parallel and self.attempts + self.model_trials >= 4:
            skip = "Feedback already used the correction budget."
        elif self.policy["limits"]["min_fps"] > max(SPACE["pace"]):
            skip = f"This encoder is capped at {max(SPACE['pace'])} fps. Lower the FPS target."
        elif result["decision"] == "hold":
            skip = "The model requested no change."
        else:
            candidate, checks = screen(
                result.get("ranked", [result]),
                self.trials,
                self.policy,
                self.mode,
                self.rejected,
                origin=self.request_cfg if self.parallel else None,
            )
            for item in checks:
                if item["blocked"]:
                    self.event(
                        "system",
                        "Proposal screened out",
                        item["action"] + " · " + item["blocked"],
                        **item,
                    )
            if candidate is None:
                if (
                    checks
                    and self.strategy != "controlled"
                    and not self.screening
                    and time.monotonic() - self.review_start
                    < (300 if os.getenv("FORKOS_LONG_REVIEW") == "1" else 95)
                ):
                    self.screening = [
                        {"action": x["action"], "reason": x["blocked"]} for x in checks
                    ]
                    if not self.parallel:
                        self.owner = "llm"
                        self.health = "reviewing"
                    self.event(
                        "llm",
                        "Revising proposal",
                        "The supervisor returned the failed checks. No settings changed.",
                    )
                    self.launch_review()
                    return
                skip = "No proposed change passed the preflight checks."
        if skip:
            self.event("traditional", "No trial needed", skip)
            self.health = "checking" if latest["failed"] else "verifying"
            return
        if self.parallel:
            self.event(
                "system",
                "Proposal rechecked",
                "Checked the selected setting against current measurements and the latest configuration.",
                origin=self.request_cfg,
                live=self.cfg,
                candidate=candidate,
                rank=checks[-1]["rank"],
            )
        self.fallback = (self.cfg, latest["loss"])
        if self.strategy != "controlled":
            self.model_trials += 1
        await self.apply(
            candidate,
            "llm",
            f"Testing model choice {checks[-1]['rank']} · {checks[-1]['action']}.",
        )

        if self.strategy == "hypothesis" and self.request_rev == self.revision:
            self.active_test = hypotheses.begin(result, self.history[-1], self.epoch)

    async def tick(self, row):
        if (
            row["epoch"] != self.epoch
            or row["config"] != self.cfg
            or row["load"] != self.mode
        ):
            raise RuntimeError("stale Linux snapshot")
        m = row["metrics"]
        failed, loss = assess(m, self.policy)
        sample = dict(
            time=time.time(),
            owner=self.owner,
            parallel_review=self.parallel and self.pending is not None,
            revision=self.active,
            limits=self.policy["limits"],
            failed=failed,
            loss=loss,
            **row,
        )
        self.history.append(sample)
        self.record("measurement", sample=sample)
        trial = {"config": self.cfg, "metrics": m, "failed": failed, "loss": loss}
        # A new drift episode must not inherit scores from before the drift.
        if failed and self.health == "stable":
            self.trials = []
            self.reset_experiments()
        if self.strategy in ("hypothesis", "controlled"):
            self.incident_samples.append(sample)
        if self.pair and self.pair.stage != "judging":
            await self.pair.sample(self, sample)
            return
        # Keep distinct experiments while sampling during slow model calls.
        if self.trials and self.trials[-1]["config"] == self.cfg:
            self.trials[-1] = trial
        else:
            self.trials = (self.trials + [trial])[-8:]
        self.good = 0 if failed else self.good + 1
        self.bad = self.bad + 1 if failed else 0
        if self.pending:
            if not self.parallel:
                if self.pending.done():
                    await self.resolve()
                return
            # Only the supervisor writes to Linux. Keep both the normal
            # two-miss rule and the feedback budget while inference runs.
            if self.pending.done() and (not failed or self.bad >= 2 or self.exhausted):
                epoch = self.epoch
                await self.resolve()
                if self.epoch != epoch or self.stopping or self.active != self.revision:
                    return
            if not failed and self.good >= 2:
                self.retire_review(
                    "Feedback verified the target before the model could intervene."
                )
        if self.review and self.attempts + self.model_trials < 4:
            await self.consult(True)
            if not self.parallel:
                return
        if not failed:
            if self.good >= 2 and self.health != "stable":
                self.finish_experiment()
                self.event(
                    self.owner,
                    "Verified",
                    "Two consecutive windows met every target.",
                    metrics=m,
                    config=self.cfg,
                )
                self.health = "stable"
                self.profiles[self.key()] = self.cfg
                self.exhausted = False
                self.memory.append({**trial, "policy": self.policy, "load": self.mode})
                self.rejected = []
                self.owner = "traditional"
                self.attempts = 0
                self.model_trials = 0
                self.consulted = False
                self.fallback = None
                self.trials = [trial]
            elif self.health != "stable":
                self.health = "verifying"
            return
        if self.exhausted:
            self.health = "limited"
            return
        if self.bad == 1:
            self.event(
                self.owner,
                "Limit missed",
                reason(failed) + " outside target. Checking the next window.",
                metrics=m,
                limits=self.policy["limits"],
            )
            self.health = "checking"
            return
        self.profiles.pop(self.key(), None)
        if self.fallback:
            self.finish_experiment()
            restore, previous = self.fallback
            self.fallback = None
            self.memory.append({**trial, "policy": self.policy, "load": self.mode})
            self.rejected.append(self.cfg)
            if self.strategy in ("escalate", "hypothesis") and self.model_trials < 2:
                self.consulted = False
            self.event(
                "llm",
                "Trial rejected",
                "The proposal missed the targets twice.",
                loss=loss,
                previous=previous,
            )
            await self.apply(
                restore, "traditional", "Rollback to the pre-intervention settings."
            )
            return
        if (
            self.parallel
            and not self.consulted
            and self.attempts + self.model_trials < 4
        ):
            # Launch at the first confirmed miss, before the next feedback
            # correction. No Linux operation ever runs in the inference task.
            await self.consult(False)
        # All strategies have four corrective experiments, including tested model changes.
        # Impossible input ceilings retain the two-step diagnostic budget.
        budget = 2
        if (
            self.consulted or self.strategy in ("traditional", "adaptive")
        ) and self.policy["limits"]["min_fps"] <= max(SPACE["pace"]):
            budget = 4 - self.model_trials
        if self.attempts < budget:
            if self.adaptive:
                choice = adaptive_config(
                    self.trials,
                    self.policy,
                    self.mode,
                    self.rejected,
                    self.inventory.get("cores", 1),
                )
            else:
                choice = next_config(self.trials, self.policy, self.mode, self.rejected)
            if choice:
                self.attempts += 1
                await self.apply(
                    choice,
                    "traditional",
                    (
                        "Adaptive correction for "
                        if self.adaptive
                        else "Feedback correction for "
                    )
                    + reason(failed)
                    + ".",
                )
                return
        if (
            self.strategy in ("hybrid", "escalate", "hypothesis", "controlled")
            and not self.consulted
            and self.attempts + self.model_trials < 4
        ):
            await self.consult(False)
            return
        if self.parallel:
            self.retire_review("The search ended before the model could intervene.")
        self.exhausted = True
        best = min(
            (t for t in self.trials if t["config"] not in self.rejected),
            key=lambda r: r["loss"],
        )
        if self.health != "limited":
            self.event(
                "traditional",
                "Limits unresolved",
                "No verified solution. Monitoring the best observed profile.",
                gaps=failed,
            )
            if best["config"] != self.cfg and best["loss"] < loss:
                await self.apply(
                    best["config"],
                    "traditional",
                    "Restore the lowest measured violation.",
                )
        self.health = "limited"

    async def run(self):
        try:
            async with self.factory(self.distro) as call:
                self.call = call
                self.inventory = await call("inventory")
                self.docs = await call("control_reference")
                if self.stopping:
                    return
                self.stage = "running"
                self.event(
                    "system",
                    "Linux connected",
                    "FFmpeg, PostgreSQL and HTTP are live.",
                    inventory=self.inventory,
                )
                while not self.stopping:
                    if self.until and time.monotonic() >= self.until:
                        self.inject("normal")
                    if self.active != self.revision:
                        self.active = self.revision
                        self.fresh()
                        cached = self.profiles.get(self.key())
                        await self.apply(
                            cached or initial(self.policy, self.mode),
                            "traditional",
                            "Recheck a verified profile."
                            if cached
                            else "Initialize the requested policy.",
                        )
                        continue
                    row = await call("sample_services")
                    if self.active == self.revision and not self.stopping:
                        await self.tick(row)
        except Exception:
            LOG.exception("Live service session failed")
            self.stage = "error"
            self.health = "idle"
            self.event(
                "system",
                "Linux unavailable",
                "Check the live worker setup and start again.",
            )
        finally:
            self.invalidate()
            self.until = 0
            if self.stage != "error":
                self.stage = "offline"
                self.health = "idle"
                self.event("system", "Session stopped", "Linux demo workers closed.")
