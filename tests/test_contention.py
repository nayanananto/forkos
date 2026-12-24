import asyncio
from contextlib import asynccontextmanager

import pytest

from benchmarks import contention
from forkos.director.adaptive import adaptive_config
from forkos.director.controls import BASE, legal
from forkos.director.policy import policy
from forkos.director.review import options


def sample(fps=35, cpu=16, ram=165):
    return {
        "fps": fps,
        "cpu_pct": cpu,
        "pss_mib": ram,
        "errors": 0,
        "p95_ms": 13,
        "by_cpu": {"video": 9},
    }


def trial(metrics):
    return {
        "metrics": metrics,
        "config": dict(BASE, pace=35),
        "failed": ["min_fps"],
        "loss": 1.0,
    }


@pytest.mark.parametrize(
    ("floor", "cap"), [(42, 55), (74, 85), (101, 120), (140, 180), (181, None)]
)
def test_projection(floor, cap):
    p = policy("api", {"min_fps": floor})
    t = trial(sample())
    next_cfg = adaptive_config([t], p, "normal", cores=4)
    if cap is None:
        assert next_cfg is None
    else:
        assert legal(next_cfg) and next_cfg["pace"] == cap
        assert adaptive_config([t], p, "normal", [next_cfg], 4) != next_cfg


def test_resource_pressure():
    t = trial(sample(cpu=91, ram=213))
    t["failed"].extend(["max_cpu_pct", "max_pss_mib", "max_p95_ms"])
    t["metrics"].update(rps=100, requests=200, hits=5, sql_ms=41, p95_ms=70)
    p = policy(
        "video",
        {"min_fps": 72, "max_pss_mib": 195, "max_cpu_pct": 30, "max_p95_ms": 22},
    )
    c = adaptive_config([t], p, "pipeline", cores=4)
    assert legal(c) and c["pace"] == 85 and c["threads"] <= 2 and c["pool"] == 8
    assert "compression=1" in options([t], "pipeline")


@pytest.mark.parametrize("strategy", contention.ARMS)
def test_fixed_exposure_and_resets(strategy, tmp_path, monkeypatch):
    async def run():
        epoch = 0
        resets = []
        cfg, mode = None, None

        @asynccontextmanager
        async def mock_tools(_):
            async def call(name, **kw):
                nonlocal cfg, mode, epoch
                if name == "inventory":
                    return {"cores": 4, "gzip": True}
                if name == "control_reference":
                    return {}
                if name == "apply_limits":
                    cfg, mode = kw["config"], kw["load"]
                    if kw.get("reset_trace"):
                        resets.append(mode)
                    epoch += 1
                    return {"config": cfg, "epoch": epoch}
                assert name == "sample_services"
                await asyncio.sleep(0)
                return {
                    "config": cfg,
                    "load": mode,
                    "metrics": sample(cfg["pace"]),
                    "epoch": epoch,
                    "totals": {"errors": 0},
                }

            yield call

        monkeypatch.setattr(contention, "local_tools", mock_tools)
        lab = contention.Scenario(tmp_path)
        calls = []

        async def probe():
            calls.append(True)
            return {"ready": False}

        lab.model.availability = probe
        lab.start(strategy)
        await lab.task
        assert lab.stage == "offline"
        assert (
            len(lab.history)
            == contention.WARMUP + len(contention.PHASES) * contention.WINDOWS
        )
        assert resets == [p[0] for p in contention.PHASES]
        assert bool(calls) == ("parallel" in strategy)

    asyncio.run(run())


@pytest.mark.parametrize(("resident", "expected"), [(False, "2m"), (True, "30m")])
def test_benchmark_residency_is_opt_in(monkeypatch, resident, expected):
    import httpx

    from forkos.director.model import LocalModel

    monkeypatch.delenv("FORKOS_MODEL_TIMINGS", raising=False)
    monkeypatch.delenv("FORKOS_BENCHMARK_RESIDENT", raising=False)
    if resident:
        monkeypatch.setenv("FORKOS_BENCHMARK_RESIDENT", "1")

    async def answer(self, url, *, json):
        assert json["keep_alive"] == expected
        assert json["options"]["num_ctx"] == 4096
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "model": json["model"],
                "done": True,
                "done_reason": "stop",
                "message": {"content": '{"binding_control":"none"}'},
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", answer)
    model = LocalModel("qwen3:14b")
    monkeypatch.setattr(model, "cold_minimum", lambda: 0)
    result = asyncio.run(
        model.complete(
            "test", {}, {"properties": {"binding_control": {"type": "string"}}}
        )
    )
    assert result == {"binding_control": "none"}
