"""Planner-facing contract and control loop tests with deterministic measured windows."""

import asyncio
import copy

import httpx
from openai import APIConnectionError

from forkos.app import Settings
from forkos.guidance import Documentation, INDEXES, Paragraphs
from forkos.harness import Harness, TaskRequest
from forkos.performance_agent import Proposal, Query
from forkos.task_log import TaskLog


class Replica:
    def __init__(self):
        self.generation = 0
        self.actions = []
        self.failures = set()
        self.count = 0

    async def call(self, tool, **args):
        await asyncio.sleep(.001)
        self.actions.append(tool)
        if tool == "stop_search_lab":
            return {"ok": True}
        if tool == "search_performance_runbook":
            return {"ok": True, "matches": [{"heading": "Tuning", "source": "performance.md",
                                             "excerpt": args["query"]}]}
        if tool == "browse_performance_docs":
            return {"ok": True, "matches": [{"title": "Threads", "url": INDEXES[0] + "threading.html",
                                             "excerpt": args["query"]}]}
        if tool in {"start_search_lab", "configure_search"}:
            self.generation += 1
            self.window = 0
            self.config = {"workers": args["workers"], "batch": args["batch"], "rate": 20}
        receipt = {"ok": True, "config": self.config, "generation": self.generation, "sample": None,
                   "platform": "Test", "pid": 100 + self.generation, "input_hash": "fixed"}
        if tool == "observe_search":
            self.window += 1
            self.count += 1
            overload = self.count in self.failures or self.config["workers"] == 2
            receipt["sample"] = {"window": self.window, "correct": 20, "requests": 20, "result_hash": "constant",
                                 "peak_mib": 88 if self.config["workers"] == 8 else 32,
                                 "queued": 4 if overload else 0, "rps": 15 if overload else 19, "p95_ms": 100}
        return receipt


def controller(tmp_path, **kw):
    settings = Settings(db=tmp_path / "history.db", api_key="mock")
    return Harness(Replica(), TaskLog(settings.db), settings, TaskRequest(mode="live", **kw))


def test_planner_reads_new_docs_and_sees_failed_trial_then_rollback(tmp_path, monkeypatch):
    contexts = []
    responses = iter([
        Query(query="Thread pool concurrency"),
        Proposal(workers=2, batch=8, reason="Reduce worker buffers."),
        Proposal(workers=2, batch=8, reason="Duplicate."),
        Proposal(workers=4, batch=32, reason="Restore throughput with four workers."),
    ])

    async def choose(connection, key, model, context, browse):
        assert browse == (not contexts)
        contexts.append(copy.deepcopy(context))
        return next(responses), 50

    monkeypatch.setattr("forkos.harness.live_choice", choose)
    harness = controller(tmp_path)

    async def run():
        await harness.start()
        await harness.task

    asyncio.run(run())
    assert harness.state["status"] == "completed"
    assert contexts[1]["guidance"][-1]["excerpt"] == "Thread pool concurrency"
    after = contexts[2]
    assert after["trials"][0]["outcome"] == "rolled_back"
    assert after["trials"][0]["sample"]["queued"] == 4
    assert after["current"]["config"] == after["baseline"]["config"]
    assert after["current"]["generation"] > after["baseline"]["generation"]
    assert contexts[3]["trials"][1]["outcome"] == "rejected"
    assert harness.connection.actions.count("configure_search") == 3
    assert harness.connection.actions[-1] == "stop_search_lab"
    assert harness.state["tokens"] == 200
    assert harness.state["context"]["current"] == harness.state["verified"]
    assert harness.journal.recall("Test", 20)[0]["outcome"] == "verified"


def test_monitor_reacts_to_sustained_drift_without_idle_model_calls(tmp_path, monkeypatch):
    calls = []

    async def choose(*args):
        calls.append(1)
        return Proposal(workers=6, batch=32, reason="Queue grew across windows."), 42

    monkeypatch.setattr("forkos.harness.live_choice", choose)
    harness = controller(tmp_path, monitor=True, profile="balanced", web=False)
    harness.connection.failures = {3, 6, 7, 8}

    async def run():
        await harness.start()
        while harness.connection.count < 16:
            assert not harness.task.done(), harness.state["summary"]
            await asyncio.sleep(.001)
        await harness.stop()

    asyncio.run(asyncio.wait_for(run(), 5))
    assert harness.state["episode"] == 2 and len(calls) == 1
    assert harness.state["verified"]["config"]["workers"] == 6
    assert "browse_performance_docs" not in harness.connection.actions
    assert harness.state["status"] == "stopped"


def test_lost_planner_keeps_local_monitor_running(tmp_path, monkeypatch):
    async def offline(*args):
        raise APIConnectionError(request=httpx.Request("POST", "https://example.invalid/"))

    monkeypatch.setattr("forkos.harness.live_choice", offline)
    harness = controller(tmp_path, monitor=True, web=False)

    async def run():
        await harness.start()
        while harness.connection.count < 6:
            assert not harness.task.done(), harness.state["summary"]
            await asyncio.sleep(.001)
        assert harness.state["status"] == "watching"
        assert harness.state["calls"] == 1
        await harness.stop()

    asyncio.run(asyncio.wait_for(run(), 5))
    assert harness.connection.actions[-1] == "stop_search_lab"
    assert "configure_search" not in harness.connection.actions


def test_browsing_discovers_new_pages_only_inside_documentation_indexes(monkeypatch):
    seen = []

    async def read(url):
        seen.append(url)
        parser = Paragraphs()
        if url == INDEXES[0] + "index.html":
            parser.feed('<a href="tracemalloc.html"><code>tracemalloc</code> memory traces</a>'
                        '<a href="https://example.com/evil.html">tracemalloc traces</a>'
                        '<a href="../private.html">tracemalloc traces</a>'
                        '<a href="//localhost/more.html">tracemalloc traces</a>')
        else:
            parser.feed("<h2>tracemalloc</h2><p>tracemalloc returns memory traces for the process.</p>"
                        "<h2>Other profiler</h2><p>This tool uses tracemalloc traces for other memory allocations.</p>")
        return ("fetched", parser), False

    reader = Documentation()
    monkeypatch.setattr(reader, "read", read)
    found = asyncio.run(reader.browse("tracemalloc traces"))
    assert len(found["matches"]) == 1
    assert found["matches"][0]["url"] == INDEXES[0] + "tracemalloc.html"
    assert found["matches"][0]["section"] == "tracemalloc"
    assert all(url.startswith(INDEXES) and ".." not in url for url in seen)
