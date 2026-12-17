"""Verify the unified workflow without invoking a game or a paid model."""
import asyncio

from forkos.app import Settings
from forkos.harness import GameRequest, Harness
from forkos.performance_agent import LinuxGraphicsProposal
from forkos.task_log import TaskLog


class MockScope:
    def __init__(self):
        self.generation = 0
        self.calls = []
        self.cfg = dict(scale=100, aa=2, cap=90, shadows=True, weight=100, cpu_limit=0, high=0)

    async def call(self, name, **args):
        self.calls.append(name)
        if name in {"search_linux_runbook", "search_game_runbook"}:
            return dict(ok=True, matches=[dict(source=name, heading="Test data")])
        if name == "stop_linux_game":
            return dict(ok=True)
        sample = None
        if name in {"start_linux_game", "configure_linux_game"}:
            self.generation += 1
            self.window = 0
            if name == "configure_linux_game":
                self.cfg = {k: args[k] for k in self.cfg}
        else:
            assert name == "observe_linux_game"
            self.window += 1
            sample = dict(window=self.window, fps=12 if self.cfg["scale"] == 100 else 27,
                          cpu=70 if not self.cfg["cpu_limit"] else 45, peak_mib=768,
                          linux=dict(signals=["CPU busy"]))
        return dict(ok=True, pid=19, input_hash="19-121", config=self.cfg, platform="Linux Godot TPS",
                    sample=sample, generation=self.generation, logical_cpus=4, scope="fake.scope")


def simulate(tmp_path, mode):
    cfg = Settings(db=tmp_path / "test.db")
    request = GameRequest(workload="game", host="linux", max_cpu=55, mode=mode, monitor=False, web=False)
    lab = MockScope()
    harness = Harness(lab, TaskLog(cfg.db), cfg, request)

    async def run():
        await harness.start()
        await harness.task

    asyncio.run(run())
    s = harness.state
    assert s["status"] == "completed" and s["passes"] == 2
    assert {row["pid"] for row in s["samples"]} == {19}
    assert set(lab.calls) == {"start_linux_game", "observe_linux_game", "configure_linux_game",
                              "search_linux_runbook", "search_game_runbook", "stop_linux_game"}
    return s


def test_reference_joint_controls(tmp_path):
    assert simulate(tmp_path, "demo")["config"]["cpu_limit"] == 55


def test_joint_rejection_and_rollback(tmp_path, monkeypatch):
    proposals = iter([70, 0, 50])

    async def choose(connection, key, model, context, browse):
        assert context["workload"] == "linux_game" and len(context["guidance"]) == 2
        return LinuxGraphicsProposal(scale=60, cap=30, aa=0, shadows=False, weight=100,
                                     cpu_limit=next(proposals), high=0, reason="Synthetic"), 123

    monkeypatch.setattr("forkos.harness.live_choice", choose)
    state = simulate(tmp_path, "live")
    assert [r["outcome"] for r in state["context"]["trials"]] == ["rejected", "rolled_back", "verified"]
    assert state["samples"][2]["config"] == state["samples"][0]["config"]
    assert state["config"]["cpu_limit"] == 50
