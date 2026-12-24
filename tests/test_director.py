"""Hybrid controller invariants. Linux integration uses benchmarks.live_canary."""

import asyncio
import json

import pytest

from forkos.director.controls import BASE, legal
from forkos.director.policy import initial, policy, read_request
from forkos.director.session import Director


@pytest.mark.parametrize(
    "text,key,limits",
    [
        ("Prioritize the API and keep CPU below 82%", "api", {"max_cpu_pct": 82}),
        (
            "Speed up video, give me 75 fps and 500 MiB memory",
            "video",
            {"min_fps": 75, "max_pss_mib": 500},
        ),
        ("Database first", "database", {}),
        ("ভিডিও আগে, CPU ৭৫%", "video", {"max_cpu_pct": 75}),
        ("এপিআই আগে রাখো", "api", {}),
        ("video ke priority dao, CPU 70% er niche", "video", {"max_cpu_pct": 70}),
        ("Web API p95 below 52 ms", "api", {"max_p95_ms": 52}),
        ("RAM 1 GiB", "balanced", {"max_pss_mib": 1024}),
        ("Balance everything", "balanced", {}),
        ("Prioritize video at 600 FPS", "video", {"min_fps": 600}),
        ("Give video priority over the web API", None, {}),
    ],
)
def test_request(text, key, limits):
    k, goals = read_request(text, policy("balanced"))
    assert k == key and all(goals[x] == y for x, y in limits.items())


@pytest.mark.parametrize(
    "text",
    [
        "",
        "CPU -10%",
        "CPU 150%",
        "RAM 0 MiB",
        "Video below 40 FPS",
        "Do not prioritize video",
        "delete the database",
        "CPU above 90%",
        "80% and 60% CPU",
        "run 3 extra scripts",
        "Use 90.4 FPS",
        "API; stop",
        "video FPS under 50",
        "video -5 fps",
        "RAM 5 MB",
    ],
)
def test_reject(text):
    with pytest.raises(ValueError):
        read_request(text, policy("api"))


def test_partial_update_and_closed_controls():
    key, g = read_request("Keep CPU under 75%", policy("video", {"min_fps": 105}))
    assert key == "video" and g["min_fps"] == 105 and g["max_cpu_pct"] == 75
    assert legal(initial(policy(key, g), "compression"))
    assert not legal(dict(BASE, threads=True))
    assert not legal(dict(BASE, argv="foo"))
    assert not legal(dict(BASE, preset="custom"))
    assert not legal(dict(BASE, nice=-1))


class Model:
    name = "controlled test double"

    def __init__(self, decision="try"):
        self.gate = asyncio.Event()
        self.calls = []
        self.decision = decision

    async def intent(self, text):
        await self.gate.wait()
        return "video"

    async def plan(self, **kw):
        self.calls.append(kw)
        await self.gate.wait()
        if self.decision == "error":
            raise RuntimeError("offline")
        cfg = dict(kw["trials"][-1]["config"], pace=180)
        if self.decision == "unsafe":
            cfg.update(nice=-10)
        return {
            "decision": self.decision,
            "config": cfg,
            "observation": "Reviewing throughput.",
        }


def director(tmp_path, decision="try"):
    d = Director(Model(decision), tmp_path)
    d.run_id = "audit"
    d.stage = "running"
    d.revision = d.active = 1
    d.fresh()
    d.docs = {"fps": "Encoder frames per second"}
    d.epoch = 1
    d.applied = []

    async def call(tool, config, load):
        assert tool == "apply_limits" and legal(config)
        d.applied.append(config)
        return {"config": config, "epoch": d.epoch + 1, "load": load}

    d.call = call
    return d


async def sample(d, good=False):
    m = {
        "p95_ms": 5,
        "cpu_pct": 12,
        "pss_mib": 180,
        "errors": 0,
        "fps": 95 if good else 5,
    }
    await d.tick({"config": d.cfg, "load": d.mode, "epoch": d.epoch, "metrics": m})
    await asyncio.sleep(0)


async def escalate(d):
    for _ in range(6):
        await sample(d)
    assert d.owner == "llm" and d.pending and len(d.applied) == 2
    assert len(d.model.calls) == 1 and d.model.calls[0]["docs"]["fps"]
    assert d.events[-1]["detail"]["automatic"]


def test_live_review_verification_and_reuse(tmp_path):
    async def run():
        d = director(tmp_path)
        await escalate(d)
        await sample(d)
        assert len(d.history) == 7 and d.history[-1]["owner"] == "llm"
        d.model.gate.set()
        await asyncio.sleep(0)
        await sample(d)
        assert d.owner == "llm" and d.cfg["pace"] == 180
        await sample(d, True)
        assert d.health != "stable"
        await sample(d, True)
        assert d.health == "stable" and d.owner == "traditional"
        assert d.profiles[d.key()] == d.cfg and d.memory[-1]["config"] == d.cfg
        await sample(d)
        assert len(d.trials) == 1 and d.trials[0]["failed"]
        rows = [
            json.loads(x)
            for x in (tmp_path / "audit.jsonl").read_text("utf8").splitlines()
        ]
        assert [
            r["event"]["source"]
            for r in rows
            if r["kind"] == "event" and r["event"]["title"] == "Verified"
        ] == ["llm"]

    asyncio.run(run())


def test_two_misses_restore_before_intervention(tmp_path):
    async def run():
        d = director(tmp_path)
        await escalate(d)
        old = d.cfg
        d.model.gate.set()
        await asyncio.sleep(0)
        await sample(d)
        assert d.cfg != old
        await sample(d)
        await sample(d)
        assert d.cfg == old and d.owner == "traditional"
        for _ in range(15):
            await sample(d)
        assert len(d.applied) <= 6 and len(d.model.calls) == 1 and d.health == "limited"
        assert d.applied[2] not in d.applied[3:]
        await sample(d, True)
        await sample(d, True)
        assert d.health == "stable"

    asyncio.run(run())


@pytest.mark.parametrize("decision", ["error", "unsafe", "hold"])
def test_degraded_and_declined_review(tmp_path, decision):
    async def run():
        d = director(tmp_path, decision)
        await escalate(d)
        d.model.gate.set()
        await asyncio.sleep(0)
        for _ in range(8):
            await sample(d)
        assert d.owner == "traditional" and d.health == "limited"
        assert len(d.model.calls) == 1 and all(legal(c) for c in d.applied)
        assert not any(
            e["title"] == "Settings applied" and e["source"] == "llm" for e in d.events
        )

    asyncio.run(run())


def test_stale_proposals_cannot_change_priority(tmp_path):
    async def run():
        d = director(tmp_path)
        await escalate(d)
        task = d.pending
        d.inject("traffic")
        d.model.gate.set()
        await asyncio.sleep(0)
        assert not d.pending and d.owner == "traditional" and task.cancelled()
        assert len(d.applied) == 2 and d.revision != d.active
        with pytest.raises(ValueError):
            d.inject("unknown")
        assert d.mode == "traffic"

    asyncio.run(run())


def test_stale_interpretation_and_invalid_telemetry(tmp_path):
    async def run():
        d = director(tmp_path)
        pending = asyncio.create_task(d.instruct("Give encoding priority over the API"))
        await asyncio.sleep(0)
        d.inject("cpu")
        d.model.gate.set()
        with pytest.raises(ValueError, match="superseded"):
            await pending
        assert d.policy["priority"] == "balanced"
        with pytest.raises(RuntimeError, match="stale"):
            await d.tick({"epoch": -1})

    asyncio.run(run())


def test_already_healthy_no_trial(tmp_path):
    async def run():
        d = director(tmp_path)
        d.ask()
        await sample(d, True)
        d.model.gate.set()
        await asyncio.sleep(0)
        await sample(d, True)
        await sample(d, True)
        assert not d.applied and d.health == "stable"

    asyncio.run(run())


def test_single_control_schema_and_no_arbitrary_action():
    from forkos.director.model import LocalModel

    async def run():
        m = LocalModel()
        response = "input_ceiling_fps=180"

        async def mock(system, context, schema):
            if "binding_control" in schema["properties"]:
                assert "observations" in context
                assert "fps >= 76" in context["constraints"]
                enum = schema["properties"]["binding_control"]["enum"]
                assert {"input_ceiling_fps", "threads", "uncertain", "none"} <= set(
                    enum
                )
                return {"binding_control": "uncertain"}
            enum = schema["properties"]["action"]["enum"]
            assert context["available_actions"] == enum
            assert "hold" in enum and "input_ceiling_fps=180" in enum
            assert "input_ceiling_fps=55" not in enum
            assert not any(v.startswith("compression=") for v in enum)
            return {"observation": "Throughput below goal.", "action": response}

        m.complete = mock
        data = [{"config": BASE}]
        p = await m.plan(policy("video"), data, [], {"load": "normal"})
        assert p["config"] == dict(BASE, pace=180) and p["decision"] == "try"
        response = "nice=-10"
        with pytest.raises(ValueError):
            await m.plan(policy("video"), data, [], {"load": "normal"})

    asyncio.run(run())


@pytest.mark.parametrize(
    "bad", ["GPU 90%", "RAM 40 fps", "CPU 42 ms", "Disk below 90%"]
)
def test_wrong_units(bad):
    with pytest.raises(ValueError):
        read_request(bad, policy("balanced"))


def test_screen_does_not_synthesize_an_action():
    from forkos.director.review import screen

    trials = [{"config": BASE}]
    target = policy("api", {"min_fps": 105})
    choices = [{"action": "threads=4", "config": dict(BASE, threads=4)}]
    result, checks = screen(choices, trials, target, "normal")
    assert result is None and "55 fps" in checks[0]["blocked"]
    choices.extend(
        [
            {"action": "input_ceiling_fps=120", "config": dict(BASE, pace=120)},
            {"action": "input_ceiling_fps=180", "config": dict(BASE, pace=180)},
        ]
    )
    result, checks = screen(choices, trials, target, "normal")
    assert result == choices[1]["config"] and checks[-1]["rank"] == 2
    result, _ = screen(choices, trials, target, "normal", [choices[1]["config"]])
    assert result == choices[2]["config"]


def test_traditional_only_has_four_trials_and_no_inference(tmp_path):
    async def run():
        d = director(tmp_path)
        d.strategy = "traditional"
        with pytest.raises(ValueError, match="hybrid"):
            d.ask()
        for _ in range(16):
            await sample(d)
        assert d.attempts == 4 and not d.model.calls
        assert d.health == "limited"

    asyncio.run(run())


def test_dashboard_never_applies_a_known_infeasible_trial(tmp_path):
    async def run():
        d = director(tmp_path)
        d.policy = policy("video", {"min_fps": 155})

        async def plan(**kw):
            x = dict(d.cfg, threads=6)
            return {
                "config": x,
                "decision": "try",
                "observation": "Review",
                "ranked": [
                    {"action": "threads=6", "config": x},
                    {
                        "action": "input_ceiling_fps=180",
                        "config": dict(d.cfg, pace=180),
                    },
                ],
            }

        d.model.plan = plan
        d.ask()
        await sample(d)
        await sample(d)
        assert d.applied == [dict(BASE, pace=180)]
        assert any(e["title"] == "Proposal screened out" for e in d.events)

    asyncio.run(run())


def test_unavailable_does_not_fake_llm_control(tmp_path):
    async def run():
        d = director(tmp_path)

        async def unavailable():
            return {"ready": False, "code": "memory", "message": "Low memory"}

        d.model.availability = unavailable
        for _ in range(14):
            await sample(d)
        assert d.owner == "traditional" and not d.pending and not d.model.calls
        assert any(e["title"] == "Review unavailable" for e in d.events)
        assert all(s["owner"] == "traditional" for s in d.history)
        assert d.health == "limited"

    asyncio.run(run())


def test_revision_changed_during_probe(tmp_path):
    async def run():
        d = director(tmp_path)

        async def status():
            d.inject("traffic")
            return {"ready": True}

        d.model.availability = status
        d.ask()
        await sample(d)
        assert d.revision != d.active and d.health == "switching"
        assert not d.model.calls and not d.pending

    asyncio.run(run())


def test_context_contains_measurements_and_relevant_documents():
    from forkos.director.review import evidence, options

    docs = {
        "readrate_help": "local reference",
        "compression": "gzip",
        "load": "normal",
        "sql_ms": "SQL timing",
    }
    t = [{"config": BASE, "metrics": {"fps": 55, "cpu_pct": 20}, "failed": ["min_fps"]}]
    ctx = evidence(policy("video"), t, [], docs, options(t, "normal"))
    assert ctx["manual"] == {"readrate_help": "local reference"}
    assert ctx["now"]["settings"]["input_ceiling_fps"] == 55
    assert ctx["now"]["measured"]["fps"] == 55
    assert (
        "input_ceiling_fps=20" in ctx["available_actions"]
    )  # policy screening happens after inference
    assert not any("compression=" in action for action in ctx["available_actions"])


def test_unknown_strategy_keeps_server_idle(tmp_path):
    d = Director(Model(), tmp_path)
    with pytest.raises(ValueError, match="strategy|control"):
        d.start("superuser")
    assert d.task is None and d.stage == "offline"


def test_blocked_candidates_return_evidence_once_without_assigning_an_answer(tmp_path):
    async def run():
        d = director(tmp_path)
        d.policy = policy("video", {"min_fps": 140})
        calls = []

        async def plan(**kw):
            calls.append(kw)
            if len(calls) == 1:
                cfg = dict(d.cfg, threads=4)
                move = "threads=4"
            else:
                cfg = dict(d.cfg, pace=180)
                move = "input_ceiling_fps=180"
            return {
                "config": cfg,
                "decision": "try",
                "observation": "Throughput low",
                "ranked": [{"action": move, "config": cfg}],
            }

        d.model.plan = plan
        d.ask()
        await sample(d)
        await sample(d)
        assert not d.applied and d.owner == "llm" and len(calls) == 2
        assert calls[1]["docs"]["screening"][0]["action"] == "threads=4"
        assert "180" not in str(calls[1]["docs"]["screening"])
        await sample(d)
        assert len(d.applied) == 1 and d.cfg["pace"] == 180

    asyncio.run(run())


def test_response_timeout_leaves_feedback_alive(tmp_path):
    async def run():
        d = director(tmp_path)
        await escalate(d)
        d.pending.cancel()
        await asyncio.sleep(0)
        await sample(d)
        assert d.owner == "traditional" and d.events[-1]["title"] == "Review timed out"
        await sample(d, True)
        await sample(d, True)
        assert d.health == "stable"

    asyncio.run(run())


def test_model_chooses_the_search_dimension_without_a_supplied_target_value():
    from forkos.director.model import LocalModel

    async def run():
        m = LocalModel()
        selected = "threads"

        async def mock(system, context, schema):
            if "binding_control" in schema["properties"]:
                assert "threads=4" in context["available_actions"]
                assert "input_ceiling_fps=180" in context["available_actions"]
                return {"binding_control": selected}
            assert all(
                k == "hold" or k.startswith(selected + "=")
                for k in context["available_actions"]
            )
            assert "hold" in context["available_actions"]
            if selected == "threads":
                return {"action": "threads=4", "observation": "Testing thread count."}
            assert "input_ceiling_fps=20" in context["available_actions"]
            assert "input_ceiling_fps=180" in context["available_actions"]
            return {
                "action": "threads=4",
                "observation": "Invalid cross-control output.",
            }

        m.complete = mock
        args = (policy("video"), [{"config": BASE}], [], {})
        p = await m.plan(*args)
        assert p["binding_control"] == "threads" and p["config"] == dict(
            BASE, threads=4
        )
        selected = "input_ceiling_fps"
        with pytest.raises(ValueError, match="invalid action"):
            await m.plan(*args)
        selected = "none"
        assert (await m.plan(*args))["decision"] == "hold"
        selected = "unknown"
        with pytest.raises(ValueError, match="invalid diagnosis"):
            await m.plan(*args)

    asyncio.run(run())


def test_model_timing_separates_phases_and_preserves_missing_values():
    from forkos.director.model import timing_row

    row = timing_row(
        "m",
        "ranking",
        "stop",
        {
            "load_duration": 1_000_000_000,
            "prompt_eval_duration": 500_000_000,
            "eval_duration": 2_000_000_000,
            "eval_count": 40,
        },
        4,
    )
    assert (
        row["load_s"],
        row["prompt_s"],
        row["generation_s"],
        row["tokens_per_s"],
    ) == (1, 0.5, 2, 20)
    failed = timing_row("m", "diagnosis", "timeout", {}, 300)
    assert failed["tokens_per_s"] is None and failed["prompt_s"] is None


def parallel_director(tmp_path, decision="try"):
    d = director(tmp_path, decision)
    d.strategy = "parallel"
    d.policy = policy("api", {"min_fps": 140})
    d.cfg = initial(d.policy, "normal")
    return d


def test_parallel_rebases_single_field_and_rolls_back_to_feedback(tmp_path):
    async def run():
        d = parallel_director(tmp_path)
        for _ in range(4):
            await sample(d)
        assert [c["pace"] for c in d.applied] == [55, 85]
        assert len(d.model.calls) == 1 and d.pending and d.owner == "traditional"
        assert d.model.calls[0]["trials"][-1]["config"]["pace"] == 35
        last = d.cfg.copy()
        d.model.gate.set()
        await asyncio.sleep(0)
        await sample(d)
        assert d.cfg == last  # current configuration needs two misses
        await sample(d)
        assert d.cfg == dict(last, pace=180) and d.owner == "llm"
        await sample(d)
        await sample(d)
        assert d.cfg == last and d.owner == "traditional"
        assert d.attempts == 2 and d.model_trials == 1

    asyncio.run(run())


def test_parallel_can_finish_before_the_model(tmp_path):
    async def run():
        d = parallel_director(tmp_path)
        d.policy = policy("api", {"min_fps": 50})
        await sample(d)
        await sample(d)
        assert d.pending and d.cfg["pace"] == 55
        task = d.pending
        await sample(d, True)
        await sample(d, True)
        assert d.health == "stable" and d.pending is None and task.cancelled()
        assert d.owner == "traditional" and len(d.applied) == 1
        assert any(e["title"] == "Review cancelled" for e in d.events)

    asyncio.run(run())


@pytest.mark.parametrize("decision", ["error", "hold", "unsafe"])
def test_parallel_skips_without_losing_feedback_window(tmp_path, decision):
    async def run():
        d = parallel_director(tmp_path, decision)
        d.model.gate.set()
        for _ in range(8):
            await sample(d)
        assert [c["pace"] for c in d.applied] == [55, 85, 120, 180]
        assert d.model_trials == 0 and not d.pending

    asyncio.run(run())


def test_parallel_availability_does_not_block_or_leak_on_priority_change(tmp_path):
    async def run():
        d = parallel_director(tmp_path)

        async def slow():
            await d.model.gate.wait()
            return {"ready": True}

        d.model.availability = slow
        for _ in range(4):
            await asyncio.wait_for(sample(d), 1)
        assert d.cfg["pace"] == 85 and d.pending and not d.model.calls
        d.inject("cpu")
        d.model.gate.set()
        await asyncio.sleep(0)
        assert not d.pending and not d.model.calls

    asyncio.run(run())


def test_parallel_cannot_reverse_progress_or_copy_multiple_settings():
    from forkos.director.review import screen

    base = dict(BASE, pace=35)
    now = dict(BASE, pace=85, threads=4)
    ranked = [
        {"config": dict(base, pace=55)},
        {"config": dict(base, pace=120, cache=64)},
        {"config": dict(base, pace=120)},
    ]
    picked, checks = screen(
        ranked, [{"config": now}], policy("video"), "normal", origin=base
    )
    assert picked == dict(now, pace=120)
    assert [bool(x["blocked"]) for x in checks] == [True, True, False]
