"""Single-turn independent decisions via pinned, local Ollama. No suggested actions."""
import json
import time
import httpx
from .spec import SPACE
from . import explore

MODEL = "qwen3:14b"
SYSTEM = ("Choose one untested configuration for the concurrent Linux services to meet all limits. "
          "Use only these observations and the field reference. Return the settings and a short "
          "falsifiable prediction about a measured outcome. Return JSON only.")
SCHEMA = {"type": "object", "properties": {
    **{k: {"type": "integer" if isinstance(v[0], int) else "string", "enum": v}
       for k,v in SPACE.items()},
    "prediction": {"type":"string","maxLength":160}},
    "required":[*SPACE, "prediction"], "additionalProperties":False}


def messages(rows, goal, docs, left):
    data = {"workload":"FFmpeg x264 720p + HTTP sales API backed by PostgreSQL",
            "limits":goal, "allowed_values":SPACE, "fields":docs, "proposals_left":left,
            "observations":[{"settings":r["config"],"observed":r["metrics"]} for r in rows]}
    return [{"role":"system","content":SYSTEM},
            {"role":"user","content":json.dumps(data,separators=(",",":"))}]


def validate(obj):
    if not isinstance(obj,dict) or set(obj)!=set(SCHEMA["required"]):
        raise ValueError("bad response keys")
    if not isinstance(obj["prediction"], str) or len(obj["prediction"])>160:
        raise ValueError("bad prediction")
    if any(type(obj[k]) is not type(v[0]) or obj[k] not in v for k,v in SPACE.items()):
        raise ValueError("invalid settings")
    return {k:obj[k] for k in SPACE}


async def decide(history, goal, docs, left, seed, memory=None):
    if memory is None:
        prompt, output = messages(history,goal,docs,left), SCHEMA
    else:
        moves = explore.menu(history)
        prompt = explore.messages(history,goal,docs,left,memory)
        output = explore.schema(moves)
    payload = dict(model=MODEL, messages=prompt, format=output,
                   stream=False,think=False,keep_alive="45m",
                   options=dict(num_ctx=8192,num_thread=4,num_predict=180,temperature=.2,seed=seed))
    entry = dict(request=payload)
    start = time.monotonic()
    proposal = None
    try:
        async with httpx.AsyncClient(timeout=300,trust_env=False) as client:
            reply = await client.post("http://127.0.0.1:11434/api/chat",json=payload)
            reply.raise_for_status()
            result = reply.json()
            entry["response"] = result
            if result["model"]!=MODEL or not result["done"] or result.get("done_reason")=="length":
                raise ValueError("incomplete model response")
            answer = json.loads(result["message"]["content"])
            proposal = validate(answer) if memory is None else explore.decode(answer, moves)
    except (ValueError, KeyError, TypeError, httpx.HTTPError) as err:
        entry["error"] = type(err).__name__
    entry["seconds"] = round(time.monotonic()-start,3)
    return proposal, entry
