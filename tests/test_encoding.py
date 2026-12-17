"""Test the FFmpeg path without starting media jobs or making any paid requests."""
import asyncio
import copy

import pytest
from pydantic import ValidationError

from forkos.app import Settings
from forkos.guidance import Documentation, Paragraphs
from forkos.harness import EncodingRequest, Harness, violations
from forkos.performance_agent import EncodingProposal
from forkos.runtime import Runtime
from forkos.task_log import TaskLog


class Encoder:
    def __init__(self):
        self.config = dict(preset="medium", threads=0, crf=23, cpu=0, weight=100)
        self.version = 1
        self.window = 0
        self.stopped = False
        self.commands = []

    async def call(self, tool, **args):
        self.commands.append(tool)
        if tool == "stop_encoding":
            self.stopped = True
            return {"ok": True}
        if tool.startswith("search_") or tool.startswith("browse_"):
            return {"ok": True, "matches": [{"heading": "Encoder", "title": "Encoder"}]}
        sample = None
        if tool == "configure_encoding":
            self.config = {key: args[key] for key in self.config}
            self.version += 1
            self.window = 0
        elif tool == "observe_encoding":
            self.window += 1
            busy = 3 <= args["index"] <= 6
            fails = self.config["preset"] in {"medium", "fast"} or (busy and self.config["preset"] == "faster")
            sample = dict(cpu=45, fps=15 if fails else 38, peak_mib=335, ssim=.997, busy=busy,
                          window=self.window, index=args["index"], clip_seconds=args["seconds"])
        else:
            assert tool == "start_encoding"
        return dict(ok=True, input_hash="source", platform="Linux FFmpeg", pid=8, generation=self.version,
                    sample=sample, config=self.config)


def test_encoding_series_feedback_and_fair_scoring(tmp_path, monkeypatch):
    contexts = []
    presets = iter(["fast", "fast", "faster", "superfast"])

    async def propose(conn, key, model, context, more):
        contexts.append(copy.deepcopy(context))
        return EncodingProposal(preset=next(presets), threads=4, crf=23, cpu=57, weight=100, reason="FPS low"), 25

    monkeypatch.setattr("forkos.harness.live_choice", propose)
    settings = Settings(tmp_path / "enc.db")
    enc = Encoder()
    h = Harness(enc, TaskLog(settings.db), settings,
                EncodingRequest(workload="encoding", profile="benchmark", mode="live"))

    async def run():
        await h.start()
        await h.task

    asyncio.run(run())
    assert enc.stopped and h.state["status"] == "needs_review"
    assert len(contexts) == 4 and h.state["tokens"] == 100
    assert contexts[0]["workload"] == "encoding"
    assert [v["tool"] for v in contexts[0]["lookups"]] == [
        "search_encoding_runbook", "search_linux_runbook", "browse_performance_docs"]
    assert contexts[1]["trials"][0]["outcome"] == "rolled_back"
    assert contexts[1]["current"]["config"]["preset"] == "medium"
    assert contexts[2]["trials"][1]["outcome"] == "rejected"
    assert contexts[3]["baseline"]["sample"]["index"] == 3
    assert contexts[3]["prior_results"][0]["config"]["preset"] == "faster"
    rows = h.state["segments"]
    assert [r["sample"]["index"] for r in rows] == list(range(10))
    assert all(r["sample"]["clip_seconds"] == 60 for r in rows)
    assert [r["sample"]["index"] for r in rows if r["failed"]] == [3]
    assert rows[4]["config"]["preset"] == "superfast"
    assert enc.commands.count("configure_encoding") == 4


def test_encoding_scope_and_quality():
    goal = dict(min_fps=25, max_cpu=60, max_mib=1024, min_ssim=.98)
    sample = dict(fps=25, cpu=60, peak_mib=1024, ssim=.98)
    assert violations(sample, goal) == []
    assert violations(dict(sample, ssim=.979), goal) == ["quality"]
    with pytest.raises(ValidationError):
        EncodingProposal(preset="arbitrary", threads=64, crf=23, cpu=60, weight=100, reason="invalid")
    with pytest.raises(ValidationError):
        EncodingRequest(workload="encoding", source="arbitrary.mp4")


def test_encoding_runbook_isolation(tmp_path):
    runtime = Runtime(tmp_path / "runbook.db")
    hits = runtime.search_runbook(None, "libx264", performance=True, encoding=True)["matches"]
    assert hits and all(item["source"] == "encoding.md" for item in hits)
    assert not runtime.search_runbook(None, "libx264")["matches"]
    assert not runtime.search_runbook(None, "libx264", performance=True)["matches"]


def test_encoding_official_docs_only(monkeypatch):
    docs = Documentation()

    async def read(url):
        assert url == "https://ffmpeg.org/ffmpeg-codecs.html"
        page = Paragraphs()
        page.feed("<h3>libx264</h3><p>Configure the x264 encoder preset and threads.</p>")
        return (("today", page), False)

    monkeypatch.setattr(docs, "read", read)
    result = asyncio.run(docs.browse("ffmpeg libx264 encoder preset crf threads"))
    assert len(result["matches"]) == 1
    assert result["matches"][0]["section"] == "libx264"
