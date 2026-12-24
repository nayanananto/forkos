"""Controlled trials use the real Director loop and simulated measurement transport."""

import asyncio
import json
from contextlib import asynccontextmanager

import pytest

from benchmarks.blind_exports import GOAL
from benchmarks.controlled_report import check_probe, oracle, select
from forkos.director.controlled import ASSESS
from forkos.director.hypotheses import DIAGNOSE
from forkos.director.session import Director


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize(
    "mode", ["correct", "wrong", "neither", "both", "stale", "blocked"]
)
def test_trial_lifecycle(tmp_path, reverse, mode):
    stages = set()
    writes = []
    requests = []

    class Model:
        name = "test"
        reverse_candidates = reverse

        async def complete(self, system, context, schema):
            if system == DIAGNOSE:
                return {
                    "metric": "pss_mib",
                    "service": "uncertain",
                    "binding_control": "pool=1",
                    "direction": "increase",
                    "alternative_service": "uncertain",
                    "alternative_control": "input_ceiling_fps=20"
                    if mode == "blocked"
                    else "pool=4",
                    "alternative_direction": "decrease",
                }
            assert system == ASSESS
            assert list(context) == ["measurements"]
            assert "action" not in json.dumps(context) and "pool" not in json.dumps(
                context
            )
            requests.append(context)
            readings = next(
                x for x in context["measurements"] if x["metric"] == "pss_mib"
            )["readings"]
            assert readings in ([240, 240], [445, 445])
            good = readings[0] == 240
            deploy = {
                "correct": good,
                "wrong": not good,
                "both": True,
                "neither": False,
            }.get(mode, False)
            return {
                "violations": [] if good else ["pss_mib"],
                "decision": "deploy" if deploy else "reject",
            }

    @asynccontextmanager
    async def factory(_):
        seq = 0
        since = 0

        async def call(name, **kw):
            nonlocal seq, since
            if name in ("inventory", "control_reference"):
                return {"cores": 4}
            if name == "apply_limits":
                writes.append((kw["config"], kw.get("reset_trace", False)))
                since = 0
                return {
                    "epoch": len(writes),
                    "config": kw["config"],
                    "trace_reset": kw.get("reset_trace", False),
                }
            seq += 1
            since += 1
            await asyncio.sleep(0)
            cfg, reset = writes[-1]
            pss = {1: 445, 4: 240}.get(cfg["pool"], 410)
            if reset and since <= 4:
                pss = 140
            return {
                "epoch": len(writes),
                "config": cfg,
                "load": "normal",
                "seq": seq,
                "metrics": {
                    "fps": 35,
                    "p95_ms": 35,
                    "cpu_pct": 40,
                    "pss_mib": pss,
                    "errors": 0,
                },
            }

        yield call

    class Lab(Director):
        async def tick(self, row):
            await super().tick(row)
            stages.add(self.view()["trial_stage"])
            if mode == "stale" and self.pair and self.pair.stage == "measuring":
                await self.stop()
            if row["seq"] >= 44:
                await self.stop()

    async def run():
        lab = Lab(Model(), tmp_path, factory=factory)
        lab.start("controlled")
        lab.policy = GOAL
        await lab.task
        return lab

    lab = asyncio.run(run())
    assert lab.stage == "offline"
    rows = list(
        map(
            json.loads,
            next(tmp_path.glob("*.jsonl")).read_text(encoding="utf8").splitlines(),
        )
    )
    tests = [r["probe"] for r in rows if r["kind"] == "probe"]
    final = [
        r["event"]
        for r in rows
        if r["kind"] == "event"
        and r["event"]["source"] == "llm"
        and r["event"]["title"] == "Settings applied"
    ]
    if mode in ("stale", "blocked"):
        assert not final and not tests and not requests
        if mode == "blocked":
            assert not any(reset for _, reset in writes)
        return
    assert {"measuring", "restoring", "judging"} <= stages
    assert lab.view()["trial_stage"] is None
    assert len(requests) == len(tests) == 2
    acks = [
        row["event"]["detail"]["readback"]
        for row in rows
        if row["kind"] == "event" and "readback" in row["event"]["detail"]
    ]
    proposal = next(
        r["event"]["detail"]["proposal"]
        for r in rows
        if r["kind"] == "event" and r["event"]["title"] == "Experiments nominated"
    )
    measured = [
        check_probe(lab.history, item, writes[2][0], probe, acks)
        for item, probe in zip(proposal["ranked"], tests, strict=True)
    ]
    assert oracle(measured) == ["pool=4"]
    assert oracle([item for item in measured if not item["eligible"]]) == ["hold"]
    ballots = next(
        r["event"]["detail"]["proposal"]["ballots"]
        for r in rows
        if r["kind"] == "event" and r["event"]["title"] == "Model returned"
    )
    assert select(ballots) == {"correct": "pool=4", "wrong": "pool=1"}.get(mode, "hold")
    first = proposal["ranked"][0]
    with pytest.raises(ValueError, match="Altered measurement"):
        check_probe(lab.history, first, writes[2][0], {**tests[0], "seq": [1, 2]}, acks)
    with pytest.raises(ValueError, match="Wrong origin"):
        check_probe(
            lab.history,
            first,
            writes[2][0],
            tests[0],
            [{**ack, "trace_reset": False} for ack in acks],
        )
    assert [t["config"]["pool"] for t in tests] == ([4, 1] if reverse else [1, 4])
    assert [i for i, (_, reset) in enumerate(writes) if reset] == [3, 5]
    assert writes[4] == writes[6] == writes[2]
    assert len(final) == (1 if mode in ("correct", "wrong") else 0)
    if mode == "correct":
        assert all(not s["failed"] for s in list(lab.history)[-5:])
        assert writes[-1][0]["pool"] == 4
    else:
        assert all(s["failed"] for s in list(lab.history)[-5:])
    if mode == "wrong":
        assert final[0]["detail"]["changes"] == {"pool": [2, 1]}
        assert any(e["title"] == "Trial rejected" for e in lab.events)
