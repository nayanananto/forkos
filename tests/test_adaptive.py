"""No network, FFmpeg or external model required."""
import asyncio
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from forkos.adaptive import (Adaptive, Experiment, Phase, Search, controls, gaps, refine, retry_focus,
                             signature, stalled_controls)
from forkos.adaptive_audit import audit
from forkos.adaptive_report import render
from forkos.adaptive_stream import Stream, contract, experience, interleave
from forkos.harness import violations
from forkos.task_log import TaskLog


GOAL = dict(min_fps=30, max_cpu=50, max_mib=1024, min_bytes=900, max_bytes=1000, min_ssim=.99)
SAMPLE = dict(fps=30, cpu=50, peak_mib=1024, bytes=1000, ssim=.99)


def hypothesis(**kw):
    defaults = dict(preset="fast", crf=21, threads=2, cpu=50, weight=100, reason="Experiment",
                    adjust="crf", metric="bytes", effect_of_increasing_adjust="lowers")
    return Experiment(**{**defaults, **kw})


def row(x, size, **config):
    return dict(sample=dict(SAMPLE, bytes=size), config=dict(controls(hypothesis().model_dump()), crf=x, **config))


def test_bounds_and_signs():
    assert gaps(SAMPLE, GOAL) == {}
    assert not violations(dict(SAMPLE, bytes=900), GOAL)
    off = dict(bytes=899, ssim=.98, peak_mib=1100, cpu=55, fps=29)
    assert gaps(off, GOAL) == dict(bytes=1, ssim=.01, peak_mib=-76, cpu=-5, fps=1)
    assert violations(off, GOAL) == ["fps", "cpu", "memory", "quality", "bytes_below_min"]
    assert violations(dict(SAMPLE, bytes=1001), GOAL) == ["bytes_above_max"]
    with pytest.raises(ValidationError):
        Phase(index=0, checks=3, min_bytes=40, max_bytes=10, min_ssim=.99)
    with pytest.raises(ValidationError):
        hypothesis(cpu=99)


def test_search_is_conditioned_on_the_model_and_comparable_measurements():
    rows = [row(24, 800), row(21, 1020), row(23, 1250, threads=6)]
    candidate = refine(hypothesis(), GOAL, rows, set())
    assert candidate["crf"] == 23
    assert refine(hypothesis(), GOAL, rows, {signature(candidate)})["crf"] == 22
    assert refine(hypothesis(effect_of_increasing_adjust="raises"), GOAL, rows, set()) is None
    assert refine(hypothesis(adjust="none"), GOAL, rows, set()) is None
    assert refine(hypothesis(metric="fps"), GOAL, rows, set()) is None
    assert refine(hypothesis(), GOAL, [row(18, 890)], set()) is None
    assert refine(hypothesis(), GOAL, [row(22, 970)], set()) is None
    rate = hypothesis(adjust="cpu", metric="fps", effect_of_increasing_adjust="raises")
    slow = row(21, 950, cpu=48)
    slow["sample"]["fps"] = 25
    assert refine(rate, GOAL, [slow], set())["cpu"] == 50


def test_retry_focus_describes_the_last_failed_trial_before_rollback():
    entry = row(21, 1000)
    entry["sample"]["cpu"] = 55
    attempt = row(23, 870)
    assert not retry_focus([entry], GOAL)
    assert retry_focus([entry, attempt, entry], GOAL) == {"bytes": 30}
    assert retry_focus([entry, attempt, entry, row(22, 911), entry], GOAL) == {}


def test_no_response_does_not_spend_more_trials_on_the_same_axis():
    rows = [row(21, 800, cpu=0, threads=0), row(21, 801, threads=4), row(21, 801)]
    assert stalled_controls(rows, GOAL, retry_focus(rows, GOAL)) == ["cpu", "threads"]
    plan = hypothesis(threads=4, adjust="threads", metric="bytes")
    assert refine(plan, GOAL, rows, set()) is None
    rows[-1]["sample"]["bytes"] = 785
    assert refine(plan, GOAL, rows, set()) is None
    rows[-1]["sample"]["bytes"] = 880
    assert refine(plan, GOAL, rows, set())["threads"] == 1
    assert not stalled_controls([rows[0], rows[-1]], GOAL, {"bytes": 20})


class FakeTools:
    tools = []

    def __init__(self, corrupt=False):
        self.cfg = dict(preset="medium", threads=0, crf=23, cpu=0, weight=100)
        self.generation = 1
        self.i = 0
        self.done = False
        self.corrupt = corrupt

    async def call(self, tool, **args):
        sample = None
        if tool == "stop_encoding":
            self.done = True
            return dict(ok=True)
        if tool.startswith("search_"):
            return dict(ok=True, matches=[dict(source="manual", heading="Test", excerpt="Document")])
        if tool == "configure_encoding":
            self.cfg = controls(args)
            self.generation += 1
        elif tool == "observe_encoding":
            i = args["index"]
            self.i += 1
            sample = dict(frames=250, window=self.i, scope=f"forkos-encode-{self.i}.scope",
                          cores=4, busy=3 <= i <= 6, offset=i % 5 * 60, index=i,
                          limits=dict(high=1024 if self.cfg["cpu"] else 0,
                                      quota=4 * self.cfg["cpu"] + int(self.corrupt),
                                      weight=self.cfg["weight"]), clip_seconds=10,
                          cpu=45 if self.cfg["cpu"] else 72, ssim=.9998, fps=40, peak_mib=250,
                          bytes=1200000 - (self.cfg["crf"] - 18) * 100000)
        else:
            assert tool == "start_encoding"
        return dict(ok=True, sample=sample, input_hash="dummy", platform="Linux", pid=1,
                    config=self.cfg, generation=self.generation)


def exercise(tmp_path, corrupt=False, direction="lowers"):
    tools = FakeTools(corrupt)
    path = Path(__file__).parents[1] / "benchmarks" / "switch.json"
    schedule = [Phase.model_validate(x) for x in json.loads(path.read_text())]
    agent = Adaptive(tools, TaskLog(tmp_path / "session.db"), "test", schedule, tmp_path)
    calls = []

    async def model(response_type, instructions, context):
        calls.append((agent.phase, response_type))
        assert "schedule" not in context and "checks" not in context["target"]
        if response_type == Search:
            return Search(query="encoder", observe="measurements")
        assert context["documents"] == [dict(source="manual", text="Document")]
        return hypothesis(crf=18 if agent.phase == 1 else 21, effect_of_increasing_adjust=direction)

    agent.infer = model

    async def run():
        await agent.start()
        await agent.task

    asyncio.run(run())
    assert tools.done
    trace = [json.loads(x) for x in (tmp_path / "trace.jsonl").read_text().splitlines()]
    return agent.state, trace, calls


def test_two_confirmations_and_separate_scores_with_rollback(tmp_path):
    state, trace, calls = exercise(tmp_path)
    assert state["status"] == "completed"
    assert [p["source"] for p in state["phases"]] == ["model", "feedback", "verified_memory"]
    assert [r["config"]["crf"] for r in state["segments"]] == [18]*3 + [23]*4 + [18]*3
    assert [x["config"]["crf"] for x in trace if x["kind"] == "applied"] == [18, 21, 18, 23, 18]
    assert [p for p, _ in calls] == [1, 1, 2, 2]
    assert sum(r.get("stage") == "probe" for r in trace) == 8
    assert sum(r.get("stage") == "score" for r in trace) == 10


def test_invalid_readback_stops_worker(tmp_path):
    state, trace, calls = exercise(tmp_path, corrupt=True)
    assert state["status"] == "needs_review" and "readback mismatch" in state["summary"]
    assert not state["segments"] and not calls


def test_no_direction_does_not_invent_a_repair_or_repeat_an_actuation(tmp_path):
    state, trace, calls = exercise(tmp_path, direction="unknown")
    assert state["status"] == "needs_review"
    assert sum(bool(r["failed"]) for r in state["segments"]) == 4
    assert sum(e["kind"] == "duplicate" for e in trace) == 2
    assert [e["config"]["crf"] for e in trace if e["kind"] == "applied"] == [18, 21, 18]


def test_audit_recalculates_the_score_and_detects_tampering(tmp_path):
    state, _, _ = exercise(tmp_path)
    path = Path(__file__).parents[1] / "benchmarks" / "switch.json"
    recipe = [Phase.model_validate(x).model_dump() for x in json.loads(path.read_text())]
    (tmp_path / "schedule.json").write_text(json.dumps(recipe), encoding="utf8")
    result = tmp_path / "agent.json"
    state["elapsed"] = 100
    result.write_text(json.dumps(state), encoding="utf8")
    info = audit(tmp_path)
    assert info["fixed_size_ceiling"] == 6 and info["passed"] == 10 and info["switches"] == 2
    assert info["rollbacks"] == 1 and info["measured"] == 21
    state["segments"][3]["sample"]["bytes"] = 9999999
    result.write_text(json.dumps(state), encoding="utf8")
    with pytest.raises(ValueError, match="trace mismatch"):
        audit(tmp_path)


@pytest.mark.parametrize("policy, passes", [("fixed", 6), ("adaptive", 10)])
def test_stream_counts_the_very_first_job_and_all_switches(tmp_path, policy, passes):
    path = Path(__file__).parents[1] / "benchmarks" / "switch.json"
    recipe = [Phase.model_validate(x) for x in json.loads(path.read_text())]
    jobs = list(interleave(recipe))
    assert len(jobs) == 10
    profiles = {contract(p): controls(hypothesis(crf=18 if p.index == 0 else 23).model_dump())
                for p in recipe}
    tools = FakeTools()
    history = dict(input_hash="dummy", platform="Linux", model="test", id="cold")
    session = Stream(tools, TaskLog(tmp_path / "stream.db"), tmp_path, history, jobs, profiles, policy)

    async def run():
        await session.start()
        await session.task

    asyncio.run(run())
    s = session.state
    assert tools.done and len(s["jobs"]) == s["windows"] == 10
    assert sum(not j["failed"] for j in s["jobs"]) == passes
    assert sum(j["changed"] for j in s["jobs"][1:]) == (0 if policy == "fixed" else 8)
    assert s["inferences"] == 0


def test_stream_keeps_first_miss_and_relearns_a_stale_profile(tmp_path):
    p = Phase(index=0, checks=3, min_bytes=1000000, max_bytes=2000000, min_ssim=.9995)
    cfg = controls(hypothesis(crf=23).model_dump())
    history = dict(input_hash="dummy", platform="Linux", model="test", id="previous")
    session = Stream(FakeTools(), TaskLog(tmp_path / "s.db"), tmp_path, history,
                     list(interleave([p])), {contract(p): cfg}, "adaptive")

    async def replan(response_type, instructions, context):
        if response_type is Search:
            return Search(query="manual", observe="measurements")
        return hypothesis(crf=18)

    async def run():
        session.infer = replan
        await session.start()
        await session.task

    asyncio.run(run())
    s = session.state
    assert s["status"] == "needs_review" and s["windows"] == 5
    assert [job["failed"] for job in s["jobs"]] == [["bytes_below_min"], [], []]
    assert [job["config"]["crf"] for job in s["jobs"]] == [23, 18, 18]
    assert session.profiles[contract(p)]["crf"] == 18


def test_stream_report_rechecks_both_arms(tmp_path):
    cold = tmp_path / "cold"
    cold.mkdir()
    state, _, _ = exercise(cold)
    path = Path(__file__).parents[1] / "benchmarks" / "switch.json"
    recipe = [Phase.model_validate(x).model_dump() for x in json.loads(path.read_text())]
    (cold / "schedule.json").write_text(json.dumps(recipe), encoding="utf8")
    state["elapsed"] = 100
    (cold / "agent.json").write_text(json.dumps(state), encoding="utf8")
    history, jobs, profiles = experience(cold)
    arms = {}
    for policy in ("fixed", "adaptive"):
        folder = tmp_path / policy
        folder.mkdir()
        tools = FakeTools()
        if policy == "adaptive":
            tools.i = 30
        session = Stream(tools, TaskLog(folder / "s.db"), folder, history, jobs, profiles, policy)

        async def run():
            await session.start()
            await session.task

        asyncio.run(run())
        arms[policy] = dict(session.state, elapsed=12)
    result = tmp_path / "comparison.json"
    result.write_text(json.dumps(arms), encoding="utf8")
    html = render([(cold, tmp_path)], [cold])
    assert "10/10 adaptive" in html and "6/10 fixed" in html and "Experiment history" in html
    arms["fixed"]["segments"][2]["sample"]["scope"] = arms["fixed"]["segments"][1]["sample"]["scope"]
    result.write_text(json.dumps(arms), encoding="utf8")
    with pytest.raises(ValueError, match="fresh work"):
        render([(cold, tmp_path)])
