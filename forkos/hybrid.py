"""Selective local inference on top of the measured FFmpeg controller."""
import asyncio
from math import ceil, floor, log, log2
import httpx

from classic_feedback import choose
from .adaptive import Adaptive, EncodingProposal, ToolError, gaps, refine, signature
from .adaptive_stream import Stream


def loss(row, goal):
    """Fractional boundary violations. Scale quality by allowed SSIM loss."""
    m = row["sample"]
    def scale(k, d):
        if k == "ssim":
            return max(1e-5, 1 - goal["min_ssim"])
        return max(1, m[k] + d)
    return sum(abs(d) / scale(k, d) for k, d in gaps(m, goal).items())


def route(rows, goal):
    """Ignore re-measurements of the rollback state when comparing trials."""
    first = rows[0]["config"]
    attempts = [r for r in rows if r["config"] != first]
    last = attempts[-1] if attempts else rows[-1]
    missed = set(last["failed"])
    try:
        candidate = choose(rows, goal)
    except ValueError:
        return "interval_exhausted", None
    if "quality" in missed and "bytes_above_max" in missed:
        return "opposing_quality_size", candidate
    if "fps" in missed and (last["sample"]["fps"] < .75 * goal["min_fps"]
                            or "quality" in missed or "memory" in missed):
        return "coupled_or_severe_shortfall", candidate
    if attempts:
        previous = attempts[-2] if len(attempts) > 1 else rows[0]
        if loss(last, goal) >= .90 * loss(previous, goal):
            return "no_progress", candidate
    return "bisection", candidate


PRESETS = ("medium", "fast", "faster", "veryfast", "superfast", "ultrafast")


def size_correction(last, goal, seen):
    """Keep the measured speed gain when only excess bytes remain.

    Leave a margin inside the band. Do not extrapolate outside the allowed
    range or spend another slot on an already measured configuration.
    """
    m, c = last["sample"], last["config"]
    if (set(last["failed"]) != {"bytes_above_max"} or m["ssim"] <= goal["min_ssim"]
            or not c["cpu"] or not c["threads"]):
        return None
    target = max(goal["min_bytes"], .94 * goal["max_bytes"])
    step = max(1, ceil(6 * log2(m["bytes"] / target)))
    if c["crf"] + step > goal.get("max_crf", 24):
        return None
    cfg = dict(c, crf=c["crf"]+step, cpu=min(c["cpu"], goal["max_cpu"]))
    return None if signature(cfg) in seen else cfg


def coordinated(rows, goal):
    """Combine speed, memory and size corrections instead of serializing them.

    Step sizes are starting estimates. Only measurements can accept a change.
    No profile, workload index, phase number or calibration table is consulted.
    """
    seen = {signature(r["config"]) for r in rows}
    # Try the most promising measured state first. Repeated entry/rollback
    # measurements do not receive extra votes.
    recent = {signature(r["config"]): r for r in rows}
    # A cheaper preset can simultaneously increase FPS and inflate files.
    # Use a bracket when the two ends of the search miss in opposite ways.
    slow = [PRESETS.index(r["config"]["preset"]) for r in recent.values()
            if "fps" in r["failed"]]
    large = [PRESETS.index(r["config"]["preset"]) for r in recent.values()
             if "fps" not in r["failed"] and "bytes_above_max" in r["failed"]]
    ceiling = min(large) if large else len(PRESETS)
    lower = max((i for i in slow if i < ceiling), default=-1)
    for r in sorted(recent.values(), key=lambda x: loss(x, goal)):
        m, c = r["sample"], r["config"]
        failed = set(r["failed"])
        cap = goal["max_cpu"]
        if c["cpu"] and "cpu" in failed:
            cap = min(cap, c["cpu"] - 2)
        elif "fps" in failed:
            cap -= 1  # allow a sampling margin for a saturated scope
        cap = max(30, cap)
        threads = max(1, min(6, ceil(cap * m["cores"]/100)))
        speed = goal["min_fps"] / max(.1, m["fps"])
        step = max(0, ceil(log(speed * 1.10, 1.30))) if speed > 1 else 0
        if "memory" in failed:
            if "fps" not in failed and m["fps"] > 1.25 * goal["min_fps"]:
                threads = max(1, threads - 1)
            step = max(1, step)
        pos = PRESETS.index(c["preset"])
        target = max(goal["min_bytes"], min(m["bytes"], goal["max_bytes"]))
        if step and "bytes_above_max" in failed:
            # Leave space for the file-size penalty when switching presets.
            target = (goal["min_bytes"] + goal["max_bytes"]) / 2
            step = max(1, round(log(max(1, speed * 1.10), 1.30)))
        ratio = m["bytes"] / target
        # Six CRF points per doubling is only a rough prior. Bound each jump.
        distance = min(4, ceil(6 * abs(log2(max(.01,ratio)))))
        delta = distance if ratio > 1 else -distance
        if "quality" in failed and delta <= 0:
            delta = min(-1, delta)
        max_crf = goal.get("max_crf", 24)
        crf = min(max_crf, max(18, c["crf"] + delta))
        if step == 0 and delta == 0:
            continue
        indices = [pos+step, pos+step+1, pos+step-1] if step else [pos]
        if lower >= 0 and large:
            indices = [ceiling-1, (lower+ceiling)//2, lower] + [i for i in indices if i < ceiling]
        for i in indices:
            preset = PRESETS[min(len(PRESETS)-1, i)]
            candidate = dict(c, threads=threads, cpu=cap, preset=preset, crf=crf)
            if i in slow and crf < max_crf and "quality" not in failed and m["ssim"] > goal["min_ssim"]:
                candidate["crf"] += 1
            if signature(candidate) not in seen:
                return candidate
    return None


def conflict_step(rows, goal, seen):
    """When quality conflicts with size, keep promising new presets across rollback."""
    original = rows[0]
    conflict = {"quality", "bytes_above_max"}
    if not conflict.issubset(original["failed"]):
        return None
    active = next((r for r in reversed(rows) if r["config"] != original["config"]), original)
    m, c = active["sample"], active["config"]
    if "quality" in active["failed"] and m["bytes"] < goal["max_bytes"]:
        target = max(goal["min_bytes"], .96 * goal["max_bytes"])
        step = max(1, ceil(6 * log2(target/m["bytes"])))
        cfg = dict(c, crf=max(18, c["crf"]-step))
        if signature(cfg) not in seen:
            return cfg
    if not conflict.issubset(active["failed"]):
        return None
    # Independent numerical alternative. Budget a preset change from FPS headroom.
    tried = {r["config"]["preset"] for r in rows}
    steps = max(1, floor(log(max(1,m["fps"]/goal["min_fps"]), 1.30)))
    pos = max(0, PRESETS.index(c["preset"]) - steps)
    options = [p for p in PRESETS if p not in tried]
    if options:
        preset = min(options, key=lambda p: abs(PRESETS.index(p) - pos))
        return dict(c, preset=preset, threads=c["threads"] or 2, cpu=max(30,goal["max_cpu"]-1))
    return None


class Selective:
    """Allow one bounded model planning episode per phase, then use feedback."""
    enable_model = True

    async def plan(self, allow_browse):
        s = self.state
        goal = s["goal"]
        seen = {signature(r["config"]) for r in self.observed}
        seen.update(self.rejected)
        candidate = self.cache.get(self.key())
        source = "verified_memory"
        if not candidate or signature(candidate) in seen:
            reason, candidate = route(self.observed, goal)
            if candidate and signature(candidate) in seen:
                reason, candidate = "interval_exhausted", None
            source = "bisection"
            # A one-knob hypothesis cannot fix independent violations together.
            entry = self.observed[0]["config"]
            last = next((r for r in reversed(self.observed) if r["config"] != entry), self.observed[-1])
            failed = set(last["failed"])
            compression = size_correction(last, goal, seen)
            alternate = conflict_step(self.observed, goal, seen)
            if alternate:
                candidate, source = alternate, "conflict_feedback"
                reason = "opposing_quality_size" if not s["attempt"] else "bisection"
            elif compression:
                candidate, source, reason = compression, "size_correction", "bisection"
            elif "memory" in failed or "fps" in failed or reason == "no_progress":
                joint = coordinated(self.observed, goal)
                if joint:
                    candidate, source = joint, "coordinated"
            if self.rule is not None and source == "bisection":
                next_point = refine(self.rule, goal, self.observed, seen)
                # A hypothesis about file size must agree with the encoder's
                # direction before we use it for more than the initial trial.
                contradictory = (self.rule.adjust == "crf" and self.rule.metric in ("bytes", "ssim")
                                 and self.rule.effect_of_increasing_adjust == "raises")
                if next_point and not contradictory:
                    candidate, source = next_point, "feedback"
            # Spend a first numerical trial on a measurable coupled error, then
            # escalate only if it persists. Do not wait on an empty search space.
            if (self.enable_model and reason != "bisection" and source != "feedback"
                    and (s["attempt"] > 0 or candidate is None or reason == "opposing_quality_size")
                    and getattr(self, "last_intervention", None) != self.phase):
                self.last_intervention = self.phase
                self.log_event("intervention", trigger=reason, attempt=s["attempt"] + 1,
                               classical_alternative=candidate)
                try:
                    return await asyncio.wait_for(super().plan(False), timeout=360)
                except (ValueError, httpx.HTTPError, asyncio.TimeoutError, ToolError, KeyError) as exc:
                    # The parent already counted this planning slot. Never actuate unvalidated output.
                    self.log_event("planner_error", error=type(exc).__name__)
                    self.rule = None
            else:
                s["calls"] += 1
        else:
            s["calls"] += 1
        if candidate is None or signature(candidate) in seen:
            self.log_event("abstain", reason="No untested feedback point")
            raise ValueError("No remaining candidate")
        choice = EncodingProposal(**candidate, reason=source)
        self.provenance = source
        self.log_event("proposal", source=source, config=candidate)
        return choice


class Hybrid(Selective, Adaptive):
    pass


class HybridStream(Selective, Stream):
    pass


class Coordinated(Hybrid):
    enable_model = False


class CoordinatedStream(HybridStream):
    enable_model = False
