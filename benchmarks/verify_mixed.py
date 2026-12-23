"""Audit the saved JSON and compare matched controllers. No network or live services needed."""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import random
from statistics import median
from .mixed.control import traditional, route
from .mixed import explore
from .mixed.spec import SPACE, BASE

ARMS = ["default","traditional","bayes","agent","hybrid"]
NAMES = ["CPU contention","Database traffic","Memory and writes","Combined load","Light load"]
REQUESTS = [140,480,260,380,120]
LIMITS = [(95,20,86,420,23),(160,12,82,415,16),(115,17,78,505,23),
          (110,15,82,475,23),(75,20,94,420,24)]
DIGEST = "bdbd181c33f2ed1b31c972991882db3cf4d192569092138a7d29e973cd9debe8"
SYSTEM = ("Choose one untested configuration for the concurrent Linux services to meet all limits. "
          "Use only these observations and the field reference. Return the settings and a short "
          "falsifiable prediction about a measured outcome. Return JSON only.")
METRICS = set("fps kib_frame p95_ms pool_wait_ms sql_ms requests errors hits frames video_s "
              "cpu_pct by_cpu pss_mib elapsed_s".split())


def require(ok, why):
    if not ok:
        raise ValueError(why)


def legal(cfg):
    return (isinstance(cfg,dict) and set(cfg)==set(SPACE) and
            all(type(cfg[k]) is type(v[0]) and cfg[k] in v for k,v in SPACE.items()))


def check_measurement(item, phase, stream):
    m = item["metrics"]
    require(legal(item["config"]) and item["stream"]==stream, "control or input stream")
    require(set(m)==METRICS and set(m["by_cpu"])=={"background","video","db","api"}, "metric schema")
    require(all(math.isfinite(v) and v>=0 for k,v in m.items() if k!="by_cpu"), "invalid telemetry")
    require(m["requests"]==REQUESTS[phase] and m["hits"]+m["errors"]<=m["requests"],"request count")
    require(m["errors"] or m["hits"]<m["requests"],"no live SQL work")
    require(m["video_s"]>0 and m["frames"]>0 and m["kib_frame"]>0, "no live encoder")
    require(abs(m["fps"]*m["video_s"]-m["frames"])<.2,"frame rate")
    require(abs(sum(m["by_cpu"].values())-m["cpu_pct"])<.01,"CPU accounting")
    misses = []
    loss = 0.
    for k,limit in zip(("fps","p95_ms","cpu_pct","pss_mib","kib_frame","errors"),(*LIMITS[phase],0)):
        delta = (limit-m[k]) if k=="fps" else (m[k]-limit)
        if delta>0:
            misses.append(("min_" if k=="fps" else "max_")+k)
            loss += delta/max(1,limit)
    require(item["failed"]==misses and abs(item["loss"]-loss)<=.000001, "score does not match metrics")


def memory_from_completed(history, current, limits):
    """Rebuild the saved episodes from measured events, independently of the agent."""
    names = [k[4:] for k in limits]
    def vector(m):
        return [m[k] for k in names]
    target = vector(current) + list(limits.values())
    ranked = []
    for row in reversed(history):
        entry = vector(row["trials"][0]["metrics"])
        past = [row["limits"][k] for k in limits]
        score = sum(abs(x-y)/max(1,abs(x),abs(y)) for x,y in zip(target,entry+past))
        accepted = [act for act in row["actions"] if act["accepted"]]
        records = []
        for act, trial in zip(accepted, row["trials"][1:]):
            if "model" in act:
                checks = [c for c in row["checks"] if c["config"]==trial["config"]]
                records.append(dict(values=[trial["config"][k] for k in SPACE],
                                    samples=[vector(z["metrics"]) for z in [trial,*checks]]))
        if records:
            ranked.append((score,dict(entry=entry,limits=past,measured=records)))
    return dict(control_order=list(SPACE),limit_order=list(limits),sample_order=names,
                episodes=[x for _,x in sorted(ranked,key=lambda item:item[0])[:2]])


def check_model(log, rows, limits, docs, slot, seed, history=None, explicit=True):
    payload = log["request"]
    require(payload["model"]=="qwen3:14b" and not payload["think"],"wrong model")
    require(set(payload)=={"model","messages","format","options","stream","think","keep_alive"},
            "unexpected inference fields")
    require(payload["options"]==dict(num_ctx=8192,num_thread=4,num_predict=180,
                                     temperature=.2, seed=seed+slot), "model sampling settings")
    schema={k:dict(type="string" if k=="preset" else "integer",enum=v) for k,v in SPACE.items()}
    schema["prediction"]=dict(type="string",maxLength=160)
    if history is not None:
        moves = explore.menu(rows,explicit=explicit)
        for key,levels in SPACE.items():
            require(sorted(moves[key].values())==sorted(levels),"missing control level")
            schema[key]=dict(type="string",enum=list(moves[key]))
    require(payload["format"]==dict(type="object",properties=schema,
                                    required=list(schema),additionalProperties=False),
            "unexpected schema instructions")
    messages = payload["messages"]
    require(len(messages)==2 and messages[0]==dict(role="system",content=SYSTEM if history is None else explore.INSTRUCTION),"system message")
    expected = dict(workload="FFmpeg x264 720p + HTTP sales API backed by PostgreSQL",
                    limits=limits,allowed_values=SPACE, fields=docs,proposals_left=3-slot,
                    observations=[dict(settings=r["config"], observed=r["metrics"]) for r in rows])
    if history is not None:
        expected.pop("allowed_values")
        expected["own_history"]=memory_from_completed(history,rows[0]["metrics"],limits)
        expected["current_trials"]=expected.pop("observations")
        expected["moves_from_last_trial"]=moves
        expected["untried_levels"]={k:[v for v in vals if v not in {r["config"][k] for r in rows}]
                                      for k,vals in SPACE.items()}
    require(set(messages[1])=={"role","content"} and messages[1]["role"]=="user" and json.loads(messages[1]["content"])==expected, "unexpected context")
    if "error" in log:
        return None
    resp=log["response"]
    require(resp["model"]==payload["model"] and resp["done"] and resp["eval_count"]>0,"model response")
    answer = json.loads(resp["message"]["content"])
    prediction = answer.pop("prediction")
    if history is not None:
        require(set(answer)==set(SPACE) and all(answer[k] in moves[k] for k in SPACE), "unknown move")
        answer={k:moves[k][answer[k]] for k in SPACE}
    require(isinstance(prediction,str) and len(prediction)<=160 and legal(answer),"unvalidated model response")
    return answer


def verify_row(row, docs, replay_bayes=False, history=None, explicit=True):
    arm, phase, seed = row["arm"],row["phase"],row["seed"]
    limits = row["limits"]
    trials, checks = row["trials"], row["checks"]
    expected = dict(zip(["min_fps","max_p95_ms","max_cpu_pct","max_pss_mib","max_kib_frame","max_errors"],
                        (*LIMITS[phase],0)))
    require(limits==expected and len(checks)==2,"change in contract")
    require(len(row["actions"])<=3 and trials[0]["config"]==row["entry"],"budget or starting point")
    require(arm!="default" or (not row["actions"] and row["entry"]==BASE),"default control changed")
    for item in trials:
        check_measurement(item,phase,seed)
    n, calls = 1, 0
    rng = random.Random(seed)
    for slot,action in enumerate(row["actions"]):
        past = trials[:n]
        require(all(t["failed"] for t in past),"proposal after success")
        source=route("agent" if arm=="explorer" else arm,past,calls)
        require(action["source"]==source,"incorrect routing")
        x=action["config"]
        if source=="agent":
            calls+=1
            require(x==check_model(action["model"],past,limits,docs,slot,seed,history,explicit),"changed model choice")
        else:
            require("model" not in action and legal(x),"invalid numerical action")
            if source=="traditional":
                require(x==traditional(past,limits),"different traditional proposal")
            elif replay_bayes:
                from .mixed.search import bayes
                require(x==bayes(past,SPACE,rng),"different GP proposal")
        accepted=bool(x and all(x!=r["config"] for r in past))
        require(accepted==action["accepted"],"proposal handling")
        if accepted:
            require(n<len(trials) and trials[n]["config"]==x,"unmeasured or edited action")
            n+=1
    require(n==len(trials) and (arm=="default" or len(row["actions"])==3 or not trials[-1]["failed"]),
            "unlogged or abandoned search")
    chosen = min(trials,key=lambda t:t["loss"])["config"]
    for offset,item in enumerate(checks,1):
        check_measurement(item,phase,seed+offset)
        require(item["config"]==chosen,"checks must use the selected profile")
    passed=all(not c["failed"] for c in checks)
    require(row["passed"]==passed and row["next_config"]==(chosen if passed else row["entry"]),"carryover")


def verify(folder, count=5, replay_bayes=False):
    plan = json.loads((folder/"plan.json").read_text())
    rep=plan["rep"]
    models=json.loads((folder/"models.json").read_text())["models"]
    require(any(m["digest"]==DIGEST and m["name"]=="qwen3:14b" for m in models),"model digest")
    docs=plan["docs"]
    require(set(docs)==set(SPACE)|set("cpu_pct pss_mib p95_ms sql_ms pool_wait_ms hits kib_frame fps encoder_help".split()),
            "unexpected documentation fields")
    # Hash of the inspected neutral field reference plus pinned libx264 help.
    reference=hashlib.sha256(json.dumps(docs,sort_keys=True).encode()).hexdigest()
    require(reference=="7543b35a57a93611988598d47c6ba5140fb0bb4833b1e871a9afffb78fbae362",
            "reference changed, inspect before comparing runs")
    rows = [json.loads(s) for s in (folder/"trace.jsonl").read_text().splitlines()]
    require(plan.get("protocol") in (None,"explore-v1","explore-v2"),"unknown protocol")
    paired=plan.get("protocol") is not None
    width=6 if paired else 5
    require(len(rows)==width*count,"incomplete paired schedule")
    order=list(range(4))
    random.Random(887+rep).shuffle(order)
    order.append(4)
    current={arm:BASE for arm in [*ARMS,"explorer"]}
    histories={"explorer":[],"hybrid":[]} if paired else {}
    for i in range(count):
        j=(i+rep)%5
        arms=ARMS[j:]+ARMS[:j]
        if paired:
            arms.insert(arms.index("agent")+(i+rep)%2,"explorer")
        require(plan["schedule"][i]==dict(index=order[i],arms=arms,seed=50000+100*rep+10*i,
                                          limits=rows[i*width]["limits"]),"execution differs from schedule")
        for a, row in zip(arms,rows[i*width:i*width+width]):
            require(row["arm"]==a and row["phase"]==order[i] and row["seed"]==50000+100*rep+10*i,
                    "order or stream seed")
            require(row["entry"]==current[a],"history mismatch")
            verify_row(row,docs,replay_bayes,histories.get(a),plan.get("protocol")=="explore-v2")
            if a in histories:
                histories[a].append(row)
            current[a]=row["next_config"]
            row["rep"]=rep
    return rows


def used_model_choice(row):
    return any("model" in a and a["accepted"] and a["config"]==row["checks"][0]["config"]
               for a in row["actions"])


def history_stats(action):
    """Count access and matches separately. A match does not prove a causal effect."""
    body=json.loads(action["model"]["request"]["messages"][1]["content"])
    memory=body.get("own_history",{})
    episodes=memory.get("episodes",[])
    old=[m["values"] for episode in episodes for m in episode["measured"]]
    values=[action["config"][k] for k in SPACE] if action["config"] else None
    return len(episodes),len(old),bool(action["accepted"] and values in old)


def summarize(rows):
    result=[]
    for a in [*ARMS,"explorer"]:
        group=[r for r in rows if r["arm"]==a]
        if not group:
            continue
        actions = [act for r in group for act in r["actions"] if "model" in act]
        models = [act["model"] for act in actions]
        stats = [history_stats(act) for act in actions]
        times=[sum(r["seconds"] for r in group if r["rep"]==rep) for rep in sorted({r["rep"] for r in group})]
        result.append(dict(arm=a,phases=len(group),passed=sum(r["passed"] for r in group),
                           stressed=sum(r["passed"] and r["phase"]!=4 for r in group),
                           checks=sum(not c["failed"] for r in group for c in r["checks"]),
                           calls=len(models),model_errors=sum("error" in m for m in models),
                           calls_with_history=sum(bool(t[0]) for t in stats),
                           exact_repeats_from_history=sum(t[2] for t in stats),
                           unique_proposals=len({tuple(x["config"][k] for k in SPACE)
                                                 for x in actions if x["accepted"]}),
                           phases_with_call=sum(any("model" in a for a in r["actions"]) for r in group),
                           chosen_from_model=sum(used_model_choice(r) for r in group),
                           passed_model_choice=sum(used_model_choice(r) and r["passed"] for r in group),
                           passes_without_call=sum(r["passed"] and not any("model" in a for a in r["actions"])
                                                   for r in group),
                           model_seconds=round(sum(m["seconds"] for m in models),1),
                           median_run_s=round(median(times),1),
                           proposals=sum(len(r["actions"]) for r in group),
                           rejected=sum(not act["accepted"] for r in group for act in r["actions"])))
    return result


def export(rows, out):
    out.mkdir(exist_ok=True,parents=True)
    summary=summarize(rows)
    for s in summary:
        print(s)
    with (out/"summary.csv").open("w",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(summary[0]))
        w.writeheader()
        w.writerows(summary)
    with (out/"model-decisions.csv").open("w",newline="") as f:
        w=csv.writer(f)
        w.writerow(["rep","controller","load","proposal","attempt_s","retrieved_episodes",
                    "retrieved_experiments","exact_match","accepted",*SPACE,"measured_in_checks",
                    "phase_pass","error"])
        for r in rows:
            for slot,a in enumerate(r["actions"],1):
                if "model" in a:
                    w.writerow([r["rep"],r["arm"],NAMES[r["phase"]],slot,a["model"]["seconds"],
                                *history_stats(a),a["accepted"],*((a["config"] or {}).get(k) for k in SPACE),
                                a["accepted"] and r["checks"][0]["config"]==a["config"],
                                r["passed"],a["model"].get("error","")])
    with (out/"measurements.csv").open("w",newline="") as f:
        w=csv.writer(f)
        metrics=sorted(METRICS-{"by_cpu"})
        w.writerow(["rep","controller","load","phase_pass","stage","stream",*SPACE,*metrics,"violations"])
        for r in rows:
            for stage in ("trials","checks"):
                for item in r[stage]:
                    w.writerow([r["rep"],r["arm"],NAMES[r["phase"]],r["passed"],stage,item["stream"],
                                *(item["config"][k] for k in SPACE),*(item["metrics"][k] for k in metrics),
                                " ".join(item["failed"])])


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("folders",nargs="+",type=Path)
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--bayes",action="store_true",help="Replay GP selection too (requires numpy)")
    args=p.parse_args()
    rows=[row for folder in args.folders for row in verify(folder,replay_bayes=args.bayes)]
    require(len({row["rep"] for row in rows})==len(args.folders),"duplicate repetition")
    export(rows,args.out)
