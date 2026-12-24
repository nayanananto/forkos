"""Protocol and production-loop checks that do not use Ollama or a database."""

import asyncio
from contextlib import asynccontextmanager

import pytest

from benchmarks.blind_exports import GOAL
from forkos.director.exports import END, MAGIC, packed_row, resident, validate
from forkos.director.session import Director


def test_binary_report_integrity_and_eviction():
    body = MAGIC + packed_row(10) + packed_row(11) + END
    validate(body, 10, 2)
    with resident(body) as value:
        assert value[:] == body
    assert value.closed
    for bad in [body[:-1], body[1:], MAGIC + packed_row(3) + packed_row(11) + END]:
        with pytest.raises(ValueError):
            validate(bad, 10, 2)


@pytest.mark.parametrize("arm", ["escalate", "adaptive"])
def test_failed_pair_before_model_and_bounded_rollback(arm, tmp_path):
    class Observer:
        name = "test"

        def __init__(self):
            self.observed = []

        async def plan(self, **details):
            self.observed.append(details)
            cfg = details["trials"][-1]["config"]
            return {
                "decision": "try",
                "observation": "test",
                "config": dict(cfg, pool=4 if len(self.observed) == 1 else 1),
            }

    async def run():
        updates = []

        @asynccontextmanager
        async def factory(_):
            seq = 0

            async def call(name, **kwargs):
                nonlocal seq
                if name == "inventory":
                    return {"cores": 4}
                if name == "control_reference":
                    return {"cores": 4}
                if name == "apply_limits":
                    updates.append(kwargs["config"])
                    return {"config": updates[-1], "epoch": len(updates)}
                seq += 1
                if seq > 24:
                    await lab.stop()
                await asyncio.sleep(0)
                return {
                    "epoch": len(updates),
                    "seq": seq,
                    "load": "normal",
                    "config": updates[-1],
                    "metrics": {
                        "fps": 35,
                        "p95_ms": 6,
                        "errors": 0,
                        "cpu_pct": 35,
                        "pss_mib": 410,
                    },
                }

            yield call

        m = Observer()
        lab = Director(m, tmp_path, factory=factory)
        lab.start(arm)
        lab.policy = GOAL
        await lab.task
        assert lab.stage == "offline"
        assert lab.attempts + lab.model_trials == 4
        if arm == "escalate":
            assert len(m.observed) == 2
            assert len(m.observed[0]["trials"]) == 3
            assert any(e["title"] == "Trial rejected" for e in lab.events)
        else:
            assert not m.observed

    asyncio.run(run())
