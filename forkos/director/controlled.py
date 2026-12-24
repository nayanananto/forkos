"""Bounded single-writer trials on the disposable Linux services."""

from .model import object_schema
from .review import screen

WARMUP = 4
SAMPLES = 2
ASSESS = (
    "Decide whether to deploy this configuration based on its measured results and the user's "
    "limits. Consider both observation windows. Report the names of any metrics outside their "
    "limits, using an empty list if there are none. Give your own deployment decision."
)
COMPARE = (
    "Choose the configuration to deploy based on the measured results and the user's limits. "
    "Consider both observation windows for each configuration. Select hold if neither is suitable."
)


def observations(limits, samples):
    return {
        "measurements": [
            {
                "metric": key[4:],
                ("minimum" if key.startswith("min_") else "maximum"): bound,
                "readings": [s["metrics"][key[4:]] for s in samples],
            }
            for key, bound in limits.items()
        ]
    }


def schema(context):
    keys = [m["metric"] for m in context["measurements"]]
    return object_schema(
        {
            "violations": {
                "type": "array",
                "items": {"type": "string", "enum": keys},
                "maxItems": len(keys),
            },
            "decision": {"type": "string", "enum": ["deploy", "reject"]},
        }
    )


async def vote(model, context):
    answer = await model.complete(ASSESS, context, schema(context))
    keys = {m["metric"] for m in context["measurements"]}
    issues = answer["violations"]
    if (
        not isinstance(issues, list)
        or len(issues) > len(keys)
        or any(k not in keys for k in issues)
        or answer["decision"] not in ("deploy", "reject")
    ):
        raise ValueError("Invalid measured verdict")
    return answer


def elected(ballots):
    # No override using the supervisor's own assessment, including when the model errs.
    choices = [name for name, reply in ballots.items() if reply["decision"] == "deploy"]
    return choices[0] if len(ballots) == 2 and len(choices) == 1 else "hold"


class TrialPair:
    def __init__(self, lab, proposals):
        self.origin = lab.cfg.copy()
        self.revision = lab.active
        self.proposals = proposals
        self.results = []
        self.stage = "ready"
        self.rows = []

    async def start(self, lab):
        item = self.proposals[len(self.results)]
        self.stage = "measuring"
        self.rows = []
        lab.model_trials += 1
        lab.event(
            "system",
            "Trial started",
            "Testing one nominated change on the same request stream.",
            proposal=item,
            warmup=WARMUP,
            windows=SAMPLES,
        )
        await lab.apply(
            item["config"],
            "system",
            "Temporary measurement of " + item["action"] + ".",
            reset_trace=True,
        )
        if self.revision == lab.revision:
            lab.health = "reviewing"

    async def sample(self, lab, sample):
        if self.revision != lab.revision or lab.stopping:
            return
        self.rows.append(sample)
        if self.stage == "measuring":
            if len(self.rows) < WARMUP + SAMPLES:
                return
            item = self.proposals[len(self.results)]
            tested = self.rows[WARMUP:]
            result = {
                **item,
                "epoch": sample["epoch"],
                "seq": [s["seq"] for s in tested],
                "readings": observations(lab.policy["limits"], tested),
            }
            self.results.append(result)
            lab.record("probe", probe=result)
            lab.event(
                "system",
                "Trial measured",
                "Recorded the last two windows after warmup.",
                **result,
            )
            self.stage = "restoring"
            self.rows = []
            await lab.apply(self.origin, "system", "Restore the pre-test settings.")
            return
        if self.stage != "restoring" or len(self.rows) < 2:
            return
        if len(self.results) < 2:
            await self.start(lab)
            return
        # Allow the live service to refill state after restoring the original settings.
        if not all(s["failed"] for s in self.rows[-2:]):
            if len(self.rows) < WARMUP + SAMPLES:
                return
            lab.pair = None
            lab.event(
                "system",
                "Review skipped",
                "The original problem is no longer sustained.",
            )
            return
        self.stage = "judging"
        lab.owner = "llm"
        lab.health = "reviewing"
        lab.event(
            "llm",
            "Measured review",
            "Reviewing the two anonymous results in separate calls.",
        )
        lab.launch_review()

    async def judge(self, model):
        ballots = {}
        for item in self.results:
            ballots[item["action"]] = await vote(model, item["readings"])
        pick = elected(ballots)
        ranked = [p for p in self.proposals if p["action"] == pick]
        return {
            "action": pick,
            "decision": "try" if ranked else "hold",
            "config": ranked[0]["config"] if ranked else self.origin,
            "ranked": ranked,
            "ballots": ballots,
            "observation": "Single deployment vote for " + pick + "."
            if ranked
            else "No unique deployment vote.",
        }


async def begin(lab, result):
    candidates = result["ranked"]
    if (
        len(candidates) != 2
        or candidates[0]["config"] == candidates[1]["config"]
        or lab.model_trials + lab.attempts > 2
        or not lab.trials[-1]["failed"]
        or lab.cfg != lab.request_cfg
        or set(lab.trials[-1]["failed"]) != lab.request_misses
    ):
        lab.event(
            "system",
            "Trials skipped",
            "The latest observations or experiment budget no longer allow a pair.",
        )
        return
    for item in candidates:
        accepted, checks = screen(
            [item], lab.trials, lab.policy, lab.mode, lab.rejected
        )
        if accepted is None:
            lab.event(
                "system",
                "Trials skipped",
                "A proposed experiment failed validation.",
                check=checks[-1],
            )
            return
    lab.event(
        "llm",
        "Experiments nominated",
        "Two different single-setting changes are available.",
        proposal=result,
    )
    lab.pair = TrialPair(lab, candidates)
    await lab.pair.start(lab)
