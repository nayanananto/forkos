"""Domain-independent experiments and private episodic memory for one policy on one VM."""
import json

from .spec import SPACE

INSTRUCTION = (
    "Design one new experiment to satisfy every current limit. Choose the move on each "
    "axis yourself. The move map gives the exact value of every option. Relative moves "
    "explore the outer boundary first and refine gaps as measurements accumulate. "
    "Use your observations to distinguish useful changes from regressions. "
    "Past trials were measured under other conditions and can fail here. "
    "Return one untested combination and a brief, testable prediction in JSON."
)


def axis(values, history):
    """No metric or actuator names. Each legal value has exactly one representation."""
    here = values.index(history[-1])
    tried = {values.index(v) for v in history}
    result = {"hold": history[-1]}
    for direction, label in ((-1, "lower"), (1, "higher")):
        side = list(range(here+direction, -1 if direction == -1 else len(values), direction))
        if not side:
            continue
        unseen = [i for i in side if i not in tried]
        # Probe an unmeasured boundary, then the interior furthest from known levels.
        if side[-1] in unseen:
            choice = side[-1]
        elif unseen:
            choice = max(unseen, key=lambda i: min(abs(i-j) for j in tried))
        else:
            choice = side[0]
        result[label] = values[choice]
    for index, value in enumerate(values):
        if value not in result.values():
            result[f"level_{index}"] = value
    return result


def menu(rows, explicit=True):
    directions = {k: axis(domain, [r["config"][k] for r in rows]) for k,domain in SPACE.items()}
    if not explicit:  # Replay the first experiment with relative labels.
        return directions
    # The model must include the actual target in its structured answer.
    def token(label, value):
        if label.startswith("level_"):
            return f"set_{value}"
        return f"{label}_{value}"
    return {k:{token(op,v):v for op,v in options.items()} for k,options in directions.items()}


def schema(moves):
    props = {k: {"type":"string", "enum":list(moves[k])} for k in SPACE}
    props["prediction"] = {"type":"string","maxLength":160}
    return {"type":"object","properties":props,"required":list(props),"additionalProperties":False}


def decode(answer, moves):
    if (not isinstance(answer,dict) or set(answer) != set(SPACE) | {"prediction"}
            or not isinstance(answer["prediction"],str) or len(answer["prediction"])>160
            or any(not isinstance(answer[k],str) or answer[k] not in moves[k] for k in SPACE)):
        raise ValueError("invalid experimental action")
    return {key:moves[key][answer[key]] for key in SPACE}


def experience(completed):
    """Called after final checks. Retain only measured actions proposed by this model."""
    outcomes = []
    for action in completed["actions"]:
        if action["source"]!="agent" or not action["accepted"]:
            continue
        cfg = action["config"]
        trial = next(x for x in completed["trials"][1:] if x["config"]==cfg)
        checks = [c["metrics"] for c in completed["checks"] if c["config"]==cfg]
        outcomes.append((cfg, [trial["metrics"], *checks]))
    if not outcomes:
        return None
    return (completed["limits"], completed["trials"][0]["metrics"], outcomes)


def relative(a,b):
    return abs(a-b)/max(abs(a),abs(b),1)


def recall(bank, entry, limits):
    """Two nearest past episodes by entry telemetry and target distance, never by score."""
    fields = [k[4:] for k in limits]
    def distance(episode):
        previous, initial, _ = episode
        return sum(relative(initial[k],entry[k]) for k in fields) + sum(
            relative(previous[k],limits[k]) for k in limits)

    def vector(metrics):
        return [metrics[k] for k in fields]
    past = []
    for goals, initial, outcomes in sorted(reversed(bank), key=distance)[:2]:
        past.append({"limits":[goals[k] for k in limits],"entry":vector(initial),
                     "measured":[{"values":[cfg[k] for k in SPACE],
                                  "samples":[vector(x) for x in samples]}
                                 for cfg,samples in outcomes]})
    return {"control_order":list(SPACE),"limit_order":list(limits),
            "sample_order":fields,"episodes":past}


def messages(rows, limits, docs, left, memory):
    payload = {
        "workload":"FFmpeg x264 720p + HTTP sales API backed by PostgreSQL",
        "limits":limits, "fields":docs,
        "own_history":recall(memory,rows[0]["metrics"],limits),
        "current_trials":[dict(settings=r["config"], observed=r["metrics"]) for r in rows],
        "untried_levels":{k:[v for v in levels if all(r["config"][k]!=v for r in rows)]
                          for k,levels in SPACE.items()},
        "moves_from_last_trial":menu(rows), "proposals_left":left,
    }
    return [dict(role="system",content=INSTRUCTION),
            dict(role="user",content=json.dumps(payload,separators=(",",":")))]
