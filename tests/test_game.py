"""Graphics trials share the controller but use game-specific evidence and constraints."""

import asyncio

from forkos.app import Settings
from forkos.game_lab import QUALITY
from forkos.harness import GameRequest, Harness, violations
from forkos.task_log import TaskLog


def test_all_game_targets_must_pass_together():
    goal = dict(min_fps=24, max_cpu=60, max_mib=1024)
    assert violations(dict(fps=24, cpu=60, peak_mib=1024), goal) == []
    assert violations(dict(fps=23, cpu=65, peak_mib=1025), goal) == ["fps", "cpu", "memory"]


class FakeGame:
    generation = 0
    stopped = False

    async def call(self, tool, **kwargs):
        if tool == "search_game_runbook":
            return {"ok": True, "matches": [{"heading": "FPS and graphics", "source": "game.md"}]}
        if tool == "stop_game":
            self.stopped = True
            return {"ok": True}
        if tool in {"start_game", "configure_game"}:
            self.generation += 1
            self.window = 0
            self.config = QUALITY if tool == "start_game" else {k: kwargs[k] for k in QUALITY}
        sample = None
        if tool == "observe_game":
            self.window += 1
            sample = dict(window=self.window, fps=12 if self.config["scale"] == 100 else 27,
                          cpu=95 if self.config["shadows"] else 55, peak_mib=1024)
        return dict(ok=True, config=self.config, sample=sample, input_hash="level", platform="Windows Godot TPS",
                    generation=self.generation, pid=222)


def test_graphics_rollback_and_success_on_same_process(tmp_path):
    settings = Settings(db=tmp_path / "history.db")
    game = FakeGame()
    controller = Harness(game, TaskLog(settings.db), settings, GameRequest(workload="game", monitor=False, web=False))

    async def run():
        await controller.start()
        await controller.task

    asyncio.run(run())
    state = controller.state
    assert game.stopped and state["status"] == "completed"
    assert state["outcomes"][0]["failed"] == ["cpu"]
    assert state["outcomes"][0]["outcome"] == "rolled_back"
    assert state["passes"] == 2 and state["verified"]["generation"] == 4
    assert all(entry["pid"] == 222 for entry in state["samples"])
    assert controller.journal.recall("Windows Godot TPS", None)[0]["outcome"] == "verified"
