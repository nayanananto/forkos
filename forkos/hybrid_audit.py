"""Verify a matched group from its raw traces and summarize it without an LLM."""
import argparse
from collections import Counter
import json
from pathlib import Path
from .adaptive_audit import audit, check, misses


def read(p):
    return json.loads(p.read_text(encoding="utf8"))


def verify_group(folder):
    design = read(folder / "design.json")
    policies = design["order"]
    check(len(set(policies)) == len(policies) > 0, "arm identities")
    scopes, identities, summaries = set(), set(), []
    warm_order = None
    for arm in policies:
        cold = folder / arm
        check(read(cold / "schedule.json") == design["phases"], "schedule mismatch")
        totals = audit(cold)
        parent = read(cold / "agent.json")
        for replay in range(1 + int(design["replay"])):
            path = folder / (arm + ("-stream" if replay else ""))
            s = read(path / "agent.json")
            check(s["arm"] == arm and s["seed"] == design["seed"] and not s["active"], "arm mismatch")
            check(s["model"] == {"classic":"bisection","coordinated":"coordinated"}.get(arm,design["model"]),
                  "model mismatch")
            identities.add((s["input_hash"], s["platform"]))
            rows = s["segments"]
            trace = [json.loads(line) for line in (path / "trace.jsonl").read_text(encoding="utf8").splitlines()]
            events = [e for e in trace if e["kind"] == "reading"]
            check(len(events) == s["windows"] and [e["sequence"] for e in events] ==
                  list(range(1, len(events)+1)), "missing measurement")
            models = [e for e in trace if e["kind"] == "model"]
            check(s["calls"] <= 8 and len(models) == s["inferences"] and
                  sum(e["tokens"] for e in models) == s["tokens"], "budget or token mismatch")
            gates = [e for e in trace if e["kind"] == "intervention"]
            for i,event in enumerate(trace):
                if event["kind"] == "trial_timeout":
                    check(i+2 < len(trace) and trace[i+1]["kind"] == "applied"
                          and trace[i+1]["reason"].startswith("Roll back ")
                          and trace[i+2]["kind"] == "reading" and
                          trace[i+1]["config"] == trace[i+2]["config"], "timeout rollback")
            if arm in ("classic", "coordinated"):
                check(not models and not gates, "classical policy invoked a model")
            if arm == "hybrid":
                triggered = {e["phase"]:e["t"] for e in gates}
                check(len(triggered) == len(gates) and all(e["phase"] in triggered and
                      triggered[e["phase"]] <= e["t"] for e in models), "ungated intervention")
            if replay:
                check(s["parent"] == parent["id"], "wrong parent")
                check(len(rows) == len(s["jobs"]) == len(parent["segments"]), "replay length")
                def contract(r):
                    return (r["sample"]["index"], tuple(sorted(r["goal"].items())))
                order = [contract(r) for r in rows]
                check(Counter(order) == Counter(map(contract, parent["segments"])), "replay mix")
                if warm_order is None:
                    warm_order = order
                check(order == warm_order, "replay order")
                for n, (j,r) in enumerate(zip(s["jobs"], rows), 1):
                    check(j["number"] == r["phase_id"] == n and j["config"] == r["config"] and
                          j["failed"] == r["failed"] and j["index"] == r["sample"]["index"], "job mismatch")
            else:
                start = design.get("starting_profile") or dict(preset="medium",threads=0,cpu=0,weight=100,crf=23)
                check(trace[0]["config"] == start == events[0]["config"], "starting configuration")
            for e in events:
                check(e["scope"] not in scopes, "reused measurement")
                scopes.add(e["scope"])
                ref = rows if replay else s["phases"]
                g = ref[e["phase"] - 1]["goal"]
                check(18 <= e["config"]["crf"] <= g.get("max_crf",24), "CRF range")
                check(misses(e, g) == e["failed"], "incorrect measurement")
                if "stress" in e:
                    stress = g.get("stress","none")
                    check(e["stress"] == stress and
                          e["resident_bytes"] == (600 << 20 if stress == "resident" else 0) and
                          e["staged_bytes"] == (32 << 20 if stress == "io" else 0), "pressure trace")
            scored = [e for e in events if e["stage"] == ("job" if replay else "score")]
            check(len(scored) == len(rows), "score count")
            for e,r in zip(scored, rows):
                m, c = r["sample"], r["config"]
                idx = m["index"]
                check(r["failed"] == e["failed"] == misses(m, r["goal"]) and c == e["config"] and
                      all(e[k] == m[k] for k in ("scope","bytes","ssim","cpu","peak_mib","fps")), "score data")
                check(m["frames"] == 250 and m["clip_seconds"] == 10 and m["busy"] == (3 <= idx <= 6)
                      and m["offset"] == idx % 5 * 60, "workload")
                stress = r["goal"].get("stress","none")
                check(m.get("stress","none") == stress and
                      m.get("resident_bytes",0) == (600 << 20 if stress == "resident" else 0) and
                      m.get("staged_bytes",0) == (32 << 20 if stress == "io" else 0), "load")
                lim = m["limits"]
                check((lim["quota"],lim["weight"],lim["high"]) ==
                      (m["cores"] * c["cpu"],c["weight"],1024 if c["cpu"] else 0), "readback")
            passed = sum(not r["failed"] for r in rows)
            if replay:
                check((s["status"] == "completed") == (passed == len(rows)), "replay status")
            summaries.append(dict(arm=arm, mode="replay" if replay else "cold",
                   passed=passed, total=len(rows), seconds=s["elapsed"], tokens=s["tokens"],
                   calls=len(models), model_seconds=round(sum(e["seconds"] for e in models),2),
                   interventions=[e["trigger"] for e in gates],
                   errors=sum(e["kind"]=="planner_error" for e in trace),
                   timeouts=sum(e["kind"]=="trial_timeout" for e in trace),
                   rollbacks=sum(e["kind"]=="applied" and e["reason"].startswith("Roll back ") for e in trace),
                   measurements=len(events), failures=sum(bool(e["failed"]) for e in events),
                   phases=[] if replay else totals["phases"]))
    check(len(identities) == 1, "mismatched input or platform")
    return summaries


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("groups", type=Path, nargs="+")
    args = parser.parse_args()
    for folder in args.groups:
        for r in verify_group(folder):
            print(folder, r["arm"], r["mode"], f'{r["passed"]}/{r["total"]}',
                  r["seconds"], "s", r["calls"], "calls", r["interventions"], r["errors"], "errors")
