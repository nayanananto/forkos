import asyncio
import json

import httpx
import pytest

from forkos.adaptive import Phase, Search
from forkos.adaptive_audit import audit
from forkos.hybrid import Hybrid, route
from forkos.task_log import TaskLog
from test_adaptive import FakeTools, hypothesis, GOAL, row


def test_gate_uses_measured_progress_and_discards_rollback():
    initial = row(20, 1800)
    better = row(22, 1050)
    worse = row(22, 1799)
    for sample in (initial, better, worse):
        sample.update(failed=['bytes_above_max'])
        sample['sample']['cores'] = 4
    assert route([initial, better, initial], GOAL)[0] == 'bisection'
    assert route([initial, worse, initial], GOAL)[0] == 'no_progress'
    assert route([initial, better, initial], dict(GOAL, max_bytes=600))[0] == 'bisection'
    worse['config']['crf'] = 24
    assert route([initial, worse], GOAL)[0] == 'interval_exhausted'


@pytest.mark.parametrize('offline', [True, False])
def test_handoff_and_rollback_are_bounded(tmp_path, offline):
    class Slow(FakeTools):
        async def call(self, tool, **args):
            result = await super().call(tool, **args)
            if result.get('sample'):
                result["sample"]["fps"] = 15 if self.cfg["preset"] in ("medium","superfast") else 45
            return result

    tools = Slow()
    p = Phase(index=0, checks=2, min_bytes=10, max_bytes=1300000, min_ssim=.95, min_fps=30)
    session = Hybrid(tools, TaskLog(tmp_path/'session.db'), 'test', [p], tmp_path)
    calls = []

    async def model(kind, instructions, context):
        calls.append(kind)
        if offline:
            raise httpx.ConnectError("offline")
        if kind == Search:
            return Search(query="preset", observe="measurements")
        return hypothesis(preset="veryfast")

    session.infer = model

    async def run():
        await session.start()
        await session.task

    asyncio.run(run())
    events = [json.loads(x) for x in (tmp_path/"trace.jsonl").read_text().splitlines()]
    assert session.state["status"] == "completed"
    assert session.state["calls"] == 2 and tools.done
    assert sum(x['kind'] == 'intervention' for x in events) == 1
    assert len(calls) == (1 if offline else 2)
    assert session.state["phases"][0]["source"] == ("coordinated" if offline else "model")
    assert session.state['config']['preset'] != 'medium'


def test_routine_change_needs_no_inference(tmp_path):
    tools = FakeTools()
    p = Phase(index=0, checks=2, min_bytes=900000, max_bytes=1100000, min_ssim=.99)
    session = Hybrid(tools, TaskLog(tmp_path/'session.db'), 'test', [p], tmp_path)

    async def forbidden(*args):
        pytest.fail('unexpected planner call')

    async def run():
        session.infer = forbidden
        await session.start()
        await session.task

    asyncio.run(run())
    (tmp_path/'agent.json').write_text(json.dumps(dict(session.state, elapsed=1)))
    (tmp_path/'schedule.json').write_text(json.dumps([p.model_dump()]))
    assert audit(tmp_path)['passed'] == 2


def test_complete_comparison_and_tamper_check(tmp_path, monkeypatch):
    from contextlib import asynccontextmanager
    from forkos.hybrid_bench import run_group, MCPConnection, Adaptive
    from forkos.hybrid_audit import verify_group

    sessions = []

    @asynccontextmanager
    async def connect(*args, **kwargs):
        tool = FakeTools()
        tool.i = len(sessions) * 100
        sessions.append(tool)
        yield tool

    async def model(self, kind, instructions, context):
        if kind == Search:
            return Search(query="encoder", observe="measurements")
        return hypothesis(crf=20)

    monkeypatch.setattr(MCPConnection, 'open', connect)
    monkeypatch.setattr(Adaptive, 'infer', model)
    p = Phase(index=0, checks=2, min_bytes=900000, max_bytes=1100000, min_ssim=.99)
    folder = tmp_path / "run"
    asyncio.run(run_group([p], folder, 3, "test", True, ["classic", "assisted", "hybrid", "coordinated"]))
    report = verify_group(folder)
    assert len(report) == 8 and all(r['passed'] == 2 for r in report)
    assert all(t.done for t in sessions)
    path = folder/'hybrid-stream'/'agent.json'
    raw = json.loads(path.read_text())
    raw['segments'][1]['sample']['limits']['quota'] = 0
    path.write_text(json.dumps(raw))
    with pytest.raises(ValueError, match='readback'):
        verify_group(folder)


def test_joint_move_responds_to_three_misses():
    from forkos.hybrid import coordinated
    failure = row(20, 1220)
    failure.update(failed=["fps", "memory", "bytes_above_max"])
    failure['sample'].update(cores=4, fps=19, peak_mib=1050)
    cfg = coordinated([failure], GOAL)
    assert cfg["crf"] > 20 and cfg["preset"] != failure["config"]["preset"]
    assert cfg["threads"] <= 2 and cfg["cpu"] <= 50


def test_preset_bracket_avoids_already_oversized_extreme():
    from forkos.hybrid import coordinated
    slow = row(20, 1100, preset="medium")
    slow.update(failed=["fps", "bytes_above_max"])
    slow["sample"].update(cores=4, fps=17)
    large = row(23, 1800, preset="superfast")
    large.update(failed=["bytes_above_max"])
    large["sample"].update(cores=4, fps=50)
    result = coordinated([slow,large,slow], GOAL)
    assert result["preset"] in ("fast","faster","veryfast")


def test_extended_crf_requires_an_explicit_benchmark_session():
    from forkos.encode_worker import validate, LinuxError
    from forkos.adaptive import domains
    from forkos.performance_agent import EncodingProposal
    config = dict(preset="fast", cpu=50, threads=2, crf=27, weight=100)
    with pytest.raises(LinuxError):
        validate(config)
    validate(config, 30)
    with pytest.raises(LinuxError):
        validate(dict(config, crf=31), 30)
    with pytest.raises(ValueError):
        EncodingProposal(**config, reason="outside console controls")
    assert max(domains(GOAL)["crf"]) == 24
    assert max(domains(dict(GOAL, max_crf=30))["crf"]) == 30


def test_single_axis_size_correction_respects_limits():
    from forkos.hybrid import size_correction
    from forkos.adaptive import signature
    r = row(24, 1350)
    r["sample"]["ssim"] = .996
    r["failed"] = ["bytes_above_max"]
    assert size_correction(r, GOAL, set()) is None
    g = dict(GOAL, max_crf=30)
    cfg = size_correction(r, g, set())
    assert 24 < cfg["crf"] <= 30
    assert dict(cfg, crf=24) == r["config"]
    assert size_correction(r, g, {signature(cfg)}) is None
    r["failed"].append("quality")
    assert size_correction(r, g, set()) is None


def test_conflicting_size_and_quality_keep_new_preset_after_rollback():
    from forkos.hybrid import conflict_step
    from forkos.adaptive import signature
    start = row(24, 1020, preset="superfast")
    start["failed"] = ["quality","bytes_above_max"]
    start["sample"].update(fps=80,ssim=.97)
    new = row(24,830,preset="fast")
    new["failed"] = ["quality","bytes_below_min"]
    new["sample"]["ssim"] = .98
    assert conflict_step([start], GOAL, set())["preset"] != "superfast"
    seq = [start,new,start]
    answer = conflict_step(seq, GOAL, {signature(r["config"]) for r in seq})
    assert answer["preset"] == "fast" and 18 <= answer["crf"] < 24


def test_deadline_rolls_back_without_a_fabricated_measurement(tmp_path):
    class TimeoutOnce(FakeTools):
        async def call(self, tool, **kwargs):
            if tool == "observe_encoding" and self.generation == 2:
                return dict(ok=False, error="Clip 1 exceeded the 210-second encoding deadline. "
                            "No complete FPS or SSIM score.")
            return await super().call(tool, **kwargs)
    p = Phase(index=0,checks=2,min_bytes=900000,max_bytes=1100000,min_ssim=.99)
    tools = TimeoutOnce()
    session = Hybrid(tools, TaskLog(tmp_path/"session.db"), "test", [p], tmp_path)

    async def model(kind, instructions, context):
        if kind == Search:
            return Search(query="cpu", observe="measurements")
        assert len(context["rejected"]) == 1
        return hypothesis(crf=20)

    async def run():
        session.infer = model
        await session.start()
        await session.task

    asyncio.run(run())
    events = [json.loads(l) for l in (tmp_path/"trace.jsonl").read_text().splitlines()]
    i = next(n for n,e in enumerate(events) if e["kind"]=="trial_timeout")
    assert events[i+1]["reason"].startswith("Roll back")
    assert events[i+2]["kind"] == "reading" and events[i+2]["config"] == events[0]["config"]
    assert session.state["windows"] == 6 and tools.done
    assert session.state["status"] == "completed" and session.state["calls"] == 2
