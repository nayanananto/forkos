"""Selective local inference on top of the measured FFmpeg controller."""
import asyncio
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


class Selective:
    """Allow one bounded model planning episode per phase, then use feedback."""
    async def plan(self, allow_browse):
        s = self.state
        goal = s["goal"]
        seen = {signature(r["config"]) for r in self.observed}
        candidate = self.cache.get(self.key())
        source = "verified_memory"
        if not candidate or signature(candidate) in seen:
            reason, candidate = route(self.observed, goal)
            source = "bisection"
            if self.rule is not None:
                next_point = refine(self.rule, goal, self.observed, seen.union(self.rejected))
                if next_point:
                    candidate, source = next_point, "feedback"
            if (reason != "bisection" and source != "feedback"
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
