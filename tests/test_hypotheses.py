"""A fake model exercises the retry path without making any inference calls."""

import asyncio
import json
from contextlib import asynccontextmanager

import pytest

from benchmarks.blind_exports import GOAL
from forkos.director.hypotheses import DIAGNOSE, TEST, compare
from forkos.director.session import Director


def test_retry_from_evidence(tmp_path):
    prompts = []
    changes = []

    class Fake:
        name = "test"

        async def complete(self, system, context, schema):
            prompts.append(context)
            if system == DIAGNOSE:
                return {
                    "service": "uncertain",
                    "primary": "A smaller pool may lower memory.",
                    "binding_control": "pool",
                    "alternative": "More connections may shorten the queue.",
                    "alternative_control": "pool",
                }
            assert system == TEST
            retry = bool(context["experiments"])
            return {
                "hypothesis": "alternative" if retry else "primary",
                "metric": "pss_mib",
                "direction": "decrease",
                "action": "pool=4" if retry else "pool=1",
                "observation": "Checking the next two samples.",
            }

    @asynccontextmanager
    async def factory(_):
        seq = 0

        async def call(name, **kwargs):
            nonlocal seq
            if name in ("inventory", "control_reference"):
                return {"cores": 4}
            if name == "apply_limits":
                changes.append(kwargs["config"])
                return {"config": changes[-1], "epoch": len(changes)}
            seq += 1
            if seq > 28:
                await lab.stop()
            await asyncio.sleep(0)
            return {
                "epoch": len(changes),
                "seq": seq,
                "load": "normal",
                "config": changes[-1],
                "metrics": {
                    "fps": 32,
                    "p95_ms": 5,
                    "errors": 0,
                    "cpu_pct": 40,
                    "pss_mib": {1: 450, 2: 400, 4: 220}[changes[-1]["pool"]],
                },
            }

        yield call

    async def run():
        nonlocal lab
        lab = Director(Fake(), tmp_path, factory=factory)
        lab.start("hypothesis")
        lab.policy = GOAL
        await lab.task

    lab = None
    asyncio.run(run())
    assert lab.stage == "offline"
    assert [c["pool"] for c in changes] == [2, 2, 2, 1, 2, 4]
    assert len(prompts) == 4 and not prompts[0]["experiments"]
    assert "pool=1" in prompts[1]["available_actions"]
    assert "pool=1" not in prompts[3]["available_actions"]
    experiments = [
        row["experiment"]
        for row in map(
            json.loads,
            next(tmp_path.glob("*.jsonl")).read_text(encoding="utf8").splitlines(),
        )
        if row["kind"] == "experiment"
    ]
    first, second = experiments
    assert first["mean_change"] == 50 and not first["direction_matched"]
    assert not first["all_limits_met"]
    assert prompts[2]["experiments"] == prompts[3]["experiments"] == [first]
    assert second["direction_matched"] and second["all_limits_met"]
    assert second["after"] == [220, 220]
    lab.fresh()
    assert not lab.experiments and not lab.incident_samples


@pytest.mark.parametrize("new_value,matched", [(380, True), (400, False), (410, False)])
def test_direction_is_separate_from_goal(new_value, matched):
    test = {"prediction": {"metric": "pss_mib", "direction": "decrease"}, "before": 400}
    data = [
        {"seq": i, "metrics": {"pss_mib": new_value}, "failed": ["max_pss_mib"]}
        for i in (3, 4)
    ]
    result = compare(test, data)
    assert result["direction_matched"] is matched
    assert not result["all_limits_met"]


def test_prompt_and_result_tampering_fails():
    import hashlib

    from benchmarks.hypothesis_audit import SYSTEM, verify_test

    assert [
        hashlib.sha256(prompt.encode()).hexdigest() for prompt in (DIAGNOSE, TEST)
    ] == list(SYSTEM.values())
    prediction = {"metric": "fps", "direction": "increase", "hypothesis": "primary"}
    action = {**prediction, "action": "threads=3"}
    diag = {"primary": "Test parallelism."}
    before = {"seq": 3, "metrics": {"fps": 21}}
    after = [
        {"seq": i, "epoch": 3, "metrics": {"fps": 40}, "failed": []} for i in (4, 5)
    ]
    trial = {
        "epoch": 3,
        "claim": diag["primary"],
        "action": action["action"],
        "prediction": prediction,
        "before_seq": 3,
        "before": 21,
    }
    measured = compare(trial, after)
    verify_test(measured, before, after, action, diag, 3)
    for field, value in (
        ("action", "threads=4"),
        ("after", [42, 42]),
        ("before_seq", 1),
        ("direction_matched", False),
    ):
        with pytest.raises(ValueError):
            verify_test({**measured, field: value}, before, after, action, diag, 3)
