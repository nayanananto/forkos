"""Small deterministic tests for the multi-service controllers. No server required."""
import json
import random

import pytest

from benchmarks.mixed.control import misses, route, score, traditional
from benchmarks.mixed.spec import BASE, SPACE
from benchmarks.mixed.planner import messages, validate

GOAL = dict(min_fps=125, max_p95_ms=14, max_cpu_pct=80,
            max_pss_mib=550, max_kib_frame=18, max_errors=0)


def observation(config=BASE, **metrics):
    values = dict(fps=125, p95_ms=14, cpu_pct=80, pss_mib=550, kib_frame=18,
                  errors=0, by_cpu=dict(video=50), pool_wait_ms=0)
    values.update(metrics)
    return dict(config=config, metrics=values, loss=score(values, GOAL),
                failed=misses(values, GOAL), seed=9999, phase=9,
                solution="LEAK", scenario="HIDDEN", reference="PILOT")


def test_exact_boundaries_and_timeouts():
    assert not observation()["failed"]
    assert observation(fps=100, errors=1)["loss"] == 1.2
    assert observation(errors=1)["failed"] == ["max_errors"]
    assert observation(pss_mib=551)["failed"] == ["max_pss_mib"]


def test_no_future_or_evaluator_fields_in_model_context():
    row = observation(fps=50)
    msg = messages([row],GOAL,{"fps":"frames per second"},3)
    data = json.loads(msg[1]["content"])
    assert set(data) == {"workload","limits","allowed_values","fields","proposals_left","observations"}
    assert data["observations"] == [{"settings":BASE, "observed":row["metrics"]}]
    for hidden in ("9999", "scenario", "LEAK", "PILOT", "HIDDEN", "failed", "loss", "traditional"):
        assert hidden not in str(msg)


@pytest.mark.parametrize("bad", [dict(threads=True), dict(pool=3), dict(nice=-1),
                                 dict(command="no"), dict(preset="magic"), dict(cache=2.0)])
def test_model_cannot_expand_actuators(bad):
    output = dict(BASE, prediction="test")
    assert validate(output) == BASE
    with pytest.raises(ValueError):
        validate({**output, **bad})


def test_independent_arm_has_no_algorithm_fallback():
    rows = [observation(fps=70)]
    assert route("agent",rows,0) == "agent"
    assert route("hybrid",rows,0) == "traditional"
    rows.append(observation(fps=72))
    assert route("hybrid",rows,0) == "agent"
    assert route("hybrid",rows,1) == "traditional"
    assert route("agent",rows,2) == "agent"


def test_rule_steps_are_distinct_and_valid():
    rng = random.Random(80)
    for _ in range(300):
        cfg = {k:rng.choice(v) for k,v in SPACE.items()}
        rows = []
        for _ in range(3):
            rows.append(observation(cfg,fps=rng.uniform(50,200), p95_ms=rng.uniform(10,45),
                                    cpu_pct=rng.uniform(60,100),pss_mib=rng.uniform(450,650),
                                    kib_frame=rng.uniform(10,32)))
            cfg = traditional(rows, GOAL)
            assert all(cfg != r["config"] for r in rows)
            assert validate(dict(cfg,prediction="test")) == cfg


def test_bayesian_policy_uses_legal_discrete_choices():
    pytest.importorskip("numpy")
    from benchmarks.mixed.search import bayes
    rows = [observation(fps=60)]
    rng = random.Random(10)
    for _ in range(3):
        x = bayes(rows,SPACE,rng)
        assert validate(dict(x,prediction="test")) == x
        assert all(r["config"]!=x for r in rows)
        rows.append(observation(x,fps=85))


def test_thread_step_respects_gap_in_control_domain():
    busy = observation(dict(BASE,threads=6),cpu_pct=81,by_cpu={"video":70})
    assert traditional([busy],GOAL)["threads"] == 4
