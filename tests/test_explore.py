import itertools
import json

import pytest

from benchmarks.mixed import explore
from benchmarks.mixed.spec import SPACE, BASE

LIMITS = dict(min_a=5, max_b=5)


def sample(number, setting=BASE):
    return dict(config=setting,metrics=dict(a=number,b=7),stream=134,loss=1)


def record(number):
    cfg = dict(BASE, pool=1)
    return dict(limits=LIMITS, trials=[sample(number),sample(number+1,cfg)],
                checks=[sample(number+3,cfg),sample(number+4,cfg)],
                actions=[dict(config=cfg,source="agent",accepted=True)],
                phase=5,seed=159999,answer="FORBIDDEN",passed=False)


def test_full_domain_is_reachable_after_every_history():
    for domain in SPACE.values():
        for n in (1,2,3):
            for history in itertools.product(domain,repeat=n):
                options = explore.axis(domain,history)
                assert options["hold"]==history[-1]
                assert sorted(options.values())==sorted(domain)
                for name,direction in (("lower",-1),("higher",1)):
                    if name in options:
                        assert (domain.index(options[name])-domain.index(history[-1]))*direction>0


def test_axes_explore_both_directions_and_refine():
    domain = list("abcdefg")
    assert explore.axis(domain,"d")["higher"]=="g"
    assert explore.axis(domain,"d")["lower"]=="a"
    assert explore.axis(domain,"dg")["lower"]=="a"
    assert explore.axis(domain,"dga")["higher"] in ("b","c","e","f")


def test_no_external_experience_before_a_completed_measurement():
    r=record(7)
    for source,ok in [("traditional",True),("agent",False)]:
        r["actions"][0].update(source=source,accepted=ok)
        assert explore.experience(r) is None
    context=json.loads(explore.messages([sample(30)],LIMITS,{},3,[])[1]["content"])
    assert not context["own_history"]["episodes"]
    assert "stream" not in str(context)


def test_recall_retains_failed_results_and_recomputes_similarity():
    history=[explore.experience(record(i)) for i in (20,6,88)]
    payload=json.loads(explore.messages([sample(7)],LIMITS,{},3,history)[1]["content"])
    past=payload["own_history"]["episodes"]
    assert len(past)==2 and past[0]["entry"]==[6,7]
    assert past[0]["measured"][0]["samples"]==[[7,7],[9,7],[10,7]]
    for hidden in ("FORBIDDEN","159999","phase","passed","answer","loss","stream"):
        assert hidden not in str(payload)
    other=explore.recall(history,sample(87)["metrics"],LIMITS)
    assert other["episodes"][0]["entry"]==[88,7]


def test_no_repair_or_action_change():
    moves=explore.menu([sample(7)])
    for key in SPACE:
        for name,value in moves[key].items():
            answer={k:f"hold_{v}" for k,v in BASE.items()}
            answer.update(prediction="Check after the trial.")
            answer[key]=name
            assert explore.decode(answer,moves)=={**BASE,key:value}
    for options in moves.values():
        assert all(token.endswith(f"_{v}") for token,v in options.items())
    with pytest.raises(ValueError):
        explore.decode(dict(answer,threads="unknown"),moves)
    with pytest.raises(ValueError):
        explore.decode(dict(answer,extra=True),moves)
