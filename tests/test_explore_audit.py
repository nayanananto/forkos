"""The auditor must detect cross-policy hints, altered actuator choices and stale memory."""
import json

import pytest
from benchmarks.mixed import explore
from benchmarks.mixed.spec import BASE
from benchmarks.verify_mixed import check_model, history_stats, memory_from_completed


def episode(i):
    def reading(config, v):
        return dict(metrics=dict(x=v,y=v+1),config=config)
    own = dict(BASE,cache=16)
    other = dict(BASE,thread_noise=5)
    return dict(limits=dict(min_x=i,max_y=i+2),trials=[reading(BASE,i),reading(other,i),reading(own,i+3)],
                checks=[reading(own,i+3),reading(own,i+5)],actions=[
                    dict(source="traditional",accepted=True,config=other),
                    dict(source="agent",accepted=False,config=None,model={}),
                    dict(source="agent",accepted=True,config=own,model={})])


def fixture():
    history = [episode(i) for i in [3,25,7]]
    head = episode(5)
    rows = head["trials"][:1]
    limits = head["limits"]
    bank = [explore.experience(r) for r in history]
    messages = explore.messages(rows,limits,{},3,bank)
    moves = explore.menu(rows)
    reply = {k:f"hold_{v}" for k,v in BASE.items()}
    reply.update(cache=next(k for k,v in moves["cache"].items() if v==16),prediction="check")
    request=dict(model="qwen3:14b",messages=messages,format=explore.schema(moves),
                 options=dict(num_ctx=8192,num_thread=4,num_predict=180,temperature=.2,seed=11),
                 stream=False,think=False,keep_alive="45m")
    response=dict(model="qwen3:14b",done=True,eval_count=30,message=dict(content=json.dumps(reply)))
    return dict(request=request,response=response),rows,limits,history


def test_real_choice_is_reconstructible_from_its_own_prompts():
    log,rows,limits,history=fixture()
    cfg=check_model(log,rows,limits,{},0,11,history)
    assert cfg==dict(BASE,cache=16)
    assert history_stats(dict(config=cfg,model=log,accepted=True))==(2,2,True)
    assert history_stats(dict(config=cfg,model=log,accepted=False))==(2,2,False)
    assert memory_from_completed(history,rows[0]["metrics"],limits)==json.loads(
        log["request"]["messages"][1]["content"])["own_history"]


@pytest.mark.parametrize("modification",["hint","previous","mapping","schema","unavailable"])
def test_unauthorized_context_rejected(modification):
    log,rows,limits,history=fixture()
    data=json.loads(log["request"]["messages"][1]["content"])
    if modification=="hint":
        data["next_configuration"]=BASE
    if modification=="previous":
        data["own_history"]["episodes"][0]["measured"][0]["samples"][0][0]=1000
    if modification=="mapping":
        data["moves_from_last_trial"]["threads"]["hold_3"]=4
    if modification=="schema":
        log["request"]["format"]["properties"]["threads"]["default"]="lower"
    if modification=="unavailable":
        history=[]
    log["request"]["messages"][1]["content"]=json.dumps(data)
    with pytest.raises(ValueError):
        check_model(log,rows,limits,{},0,11,history)
