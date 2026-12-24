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
            retry = bool(context.get("experiments", context.get("completed_tests")))
            if system == DIAGNOSE:
                return {
                    "metric": "pss_mib",
                    "service": "uncertain",
                    "binding_control": "pool=8" if retry else "pool=1",
                    "direction": "decrease",
                    "alternative_service": "uncertain",
                    "alternative_control": "pool=4",
                    "alternative_direction": "decrease",
                }
            assert system == TEST
            action = "pool=4" if retry else "pool=1"
            assert action in schema["properties"]["action"]["enum"]
            return {
                "action": action,
                "driver": "uncertain",
                "required_direction": "decrease",
                "first_effect": "decrease",
                "second_effect": "decrease",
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
    assert "pool=1" in [c["action"] for c in prompts[1]["candidates"]]
    assert "pool=1" not in [c["action"] for c in prompts[3]["candidates"]]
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
    assert prompts[2]["experiments"] == [first]
    assert prompts[3]["completed_tests"][0]["after"] == first["after"]
    assert prompts[3]["candidates"][0]["previous_tests"][0]["action"] == "pool=1"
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

    from benchmarks.hypothesis_audit import SELECTION, verify_test

    assert [
        hashlib.sha256(prompt.encode()).hexdigest() for prompt in (DIAGNOSE, TEST)
    ] == list(SELECTION.values())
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


def test_selected_prediction_must_match_candidates():
    from benchmarks.hypothesis_audit import selected_prediction

    diagnosis = {
        "metric": "fps",
        "service": "video",
        "binding_control": "threads=4",
        "direction": "increase",
        "alternative_service": "api",
        "alternative_control": "pool=1",
        "alternative_direction": "decrease",
    }
    selected, claim = selected_prediction(diagnosis, {"action": "pool=1"})
    assert selected["hypothesis"] == "alternative"
    assert selected["direction"] == "decrease"
    assert "pool=1" in claim["alternative"]
    with pytest.raises(ValueError):
        selected_prediction(diagnosis, {"action": "pool=8"})


@pytest.mark.parametrize("fault", ["duplicate", "name_only", "unproposed", "hold"])
def test_structured_contract(fault):
    from forkos.director.controls import BASE
    from forkos.director.hypotheses import propose

    class Fake:
        async def complete(self, system, context, schema):
            if system == DIAGNOSE:
                actions = [s for s in context["available_actions"] if s != "hold"]
                assert schema["properties"]["binding_control"]["enum"] == actions
                assert schema["properties"]["alternative_control"]["enum"] == actions
                return {
                    "service": "uncertain",
                    "metric": "fps",
                    "binding_control": "threads=4",
                    "direction": "increase",
                    "alternative_service": "uncertain",
                    "alternative_control": {
                        "duplicate": "threads=4",
                        "name_only": "pool",
                    }.get(fault, "pool=4"),
                    "alternative_direction": "decrease",
                }
            assert schema["properties"]["action"]["enum"] == [
                "threads=4",
                "pool=4",
                "hold",
            ]
            return {
                "action": "threads=6" if fault == "unproposed" else "hold",
                "driver": "uncertain",
                "required_direction": "increase",
                "first_effect": "increase",
                "second_effect": "decrease",
            }

    task = propose(
        Fake(),
        GOAL,
        [{"config": BASE, "metrics": {"fps": 20}, "failed": ["min_fps"]}],
        [],
        {"load": "normal", "screening": [], "preceding_windows": [], "experiments": []},
    )
    if fault == "hold":
        assert asyncio.run(task)["decision"] == "hold"
    else:
        with pytest.raises(ValueError):
            asyncio.run(task)


@pytest.mark.parametrize("reverse", [False, True])
def test_review_is_independent_and_preserves_the_answer(reverse):
    from forkos.director.selection import choice, comparison, review_fields

    diagnosis = {
        "service": "a",
        "binding_control": "knob=2",
        "direction": "decrease",
        "alternative_service": "b",
        "alternative_control": "limit=8",
        "alternative_direction": "increase",
        "metric": "throughput",
    }
    evidence = {
        "observations": [],
        "now": {
            "settings": {"knob": 1, "limit": 4},
            "measured": {"throughput": 7, "components": {"a": 2, "b": 5}},
        },
        "experiments": [
            {
                "action": "knob=5",
                "prediction": {
                    "metric": "throughput",
                    "direction": "increase",
                    "hypothesis": "primary",
                },
                "claim": "hidden",
                "before": 8,
                "after": [7, 7],
                "all_limits_met": False,
                "direction_matched": False,
            }
        ],
        "preceding_windows": [],
        "outside_limits": ["min_throughput"],
        "constraints": ["throughput >= 10"],
        "manual": {},
    }
    result = comparison(evidence, diagnosis, reverse)
    assert result == comparison(
        evidence,
        {**diagnosis, "direction": "increase", "alternative_direction": "decrease"},
        reverse,
    )
    assert all(
        key not in json.dumps(result)
        for key in ("primary", "alternative", "binding_control", "hidden")
    )
    slots = review_fields(result)["action"]["enum"]
    order = ["limit=8", "knob=2"] if reverse else ["knob=2", "limit=8"]
    assert slots == [*order, "hold"]
    for c in result["candidates"]:
        assert len(c["previous_tests"]) == (1 if c["action"] == "knob=2" else 0)
    response = {
        "driver": "b",
        "required_direction": "increase",
        "first_effect": "increase",
        "second_effect": "decrease",
    }
    # Keep even a choice that contradicts the model's own forecast.
    assert choice(result, {**response, "action": order[0]}) == "increase"
    assert choice(result, {**response, "action": order[1]}) == "decrease"
    assert choice(result, {**response, "action": "hold"}) is None
    with pytest.raises(ValueError):
        choice(result, {**response, "action": "knob=4"})


def test_replay_uses_reviewed_forecast_when_order_reverses():
    from benchmarks.hypothesis_audit import decisions, reviewed_prediction

    diag = {
        "binding_control": "a=1",
        "alternative_control": "b=2",
        "service": "aa",
        "alternative_service": "bb",
        "direction": "increase",
        "alternative_direction": "increase",
        "metric": "speed",
    }
    review = {
        "candidates": [{"action": "b=2"}, {"action": "a=1"}],
        "completed_tests": [{"action": "a=3"}],
    }
    output = {
        "action": "b=2",
        "required_direction": "decrease",
        "driver": "bb",
        "first_effect": "decrease",
        "second_effect": "increase",
    }
    prediction, claims = reviewed_prediction(diag, output, review)
    assert prediction["direction"] == "decrease"
    assert prediction["hypothesis"] == "alternative"
    assert claims["alternative"] == "bb / b=2 would decrease speed."
    messages = [
        {"phase": "diagnosis", "output": diag},
        {"phase": "ranking", "output": output, "input": review},
    ]
    result = decisions(messages)[0]
    assert result["position"] == 1 and result["original_position"] == 2
    assert result["changed_control"] and result["retry"]
    with pytest.raises(ValueError):
        reviewed_prediction(diag, {**output, "action": "c=1"}, review)


def test_order_probe_changes_only_two_orders():
    from benchmarks.selection_probe import variants

    request = {
        "input": {"candidates": [{"action": "a"}, {"action": "b"}], "reading": 4},
        "schema": {"properties": {"action": {"enum": ["a", "b", "hold"]}}},
        "system": "fixed",
    }
    pairs = set()
    for metadata, probe in variants([request]):
        candidates = probe["input"]["candidates"]
        options = probe["schema"]["properties"]["action"]["enum"]
        pairs.add((candidates[0]["action"], options[0]))
        if metadata["swap_text"]:
            candidates.reverse()
        if metadata["swap_enum"]:
            options[:2] = options[:2][::-1]
        assert probe == request
    assert pairs == {("a", "a"), ("a", "b"), ("b", "a"), ("b", "b")}


def test_matched_order_counts_do_not_mix_schema_and_candidates():
    from benchmarks.order_report import summarize

    probes = [
        {
            "decision": 1,
            "swap_text": x,
            "swap_enum": y,
            "text_first": "b" if x else "a",
            "enum_first": "b" if y else "a",
            "answer": {"action": "b" if x else "a"},
        }
        for x in (True, False)
        for y in (False, True)
    ]
    live = [{"session": "s", "action": "a"}]
    result = summarize(probes, live)
    assert (
        result["live_matches"] == 1
        and result["candidate_first"] == 4
        and result["enum_first"] == 2
    )
    assert result["flips"] == {"candidates_only": 1, "enum_only": 0, "both": 1}
    with pytest.raises(ValueError):
        summarize(probes[:-1], live)
