"""End-to-end loopback test using real services and local Ollama. No policy fixtures."""

import json
import os
import sys
import time
from pathlib import Path

import httpx

PARALLEL = os.getenv("FORKOS_PARALLEL") == "1"
ROOT = "http://127.0.0.1:8770/api/control"
client = httpx.Client(timeout=320, trust_env=False)
out = Path("results")
out.mkdir(exist_ok=True)
checks = []


def state():
    return client.get(ROOT).raise_for_status().json()


def act(operation, value=""):
    r = client.post(ROOT + "/" + operation, json={"value": value})
    if r.is_error:
        raise RuntimeError(r.text)
    return r.json()


def until(label, test, timeout=660):
    start = time.monotonic()
    while True:
        s = state()
        if test(s):
            h = s["history"]
            result = {
                "step": label,
                "seconds": round(time.monotonic() - start, 2),
                "seq": h[-1]["seq"] if h else 0,
                "health": s["health"],
                "revision": s["revision"],
                "priority": s["priority"],
                "config": s["config"],
                "load": s["load"],
                "sample": h[-1] if h else None,
            }
            checks.append(result)
            (out / "checks.json").write_text(json.dumps(checks, indent=2))
            print(
                label,
                result["seconds"],
                result["seq"],
                s["health"],
                s["config"],
                flush=True,
            )
            return s
        if s["stage"] == "error" or time.monotonic() - start > timeout:
            print(
                "Failure",
                label,
                s["stage"],
                s["health"],
                s["events"][-6:],
                s["history"][-2:],
            )
            raise AssertionError(label)
        time.sleep(0.4)


def stable(s):
    if s["health"] != "stable" or s["revision"] != s["active"] or len(s["history"]) < 2:
        return False
    return all(
        not h["failed"] and h["revision"] == s["active"] and h["config"] == s["config"]
        for h in s["history"][-2:]
    )


def main():
    for _ in range(60):
        try:
            if state()["stage"] == "offline":
                break
        except httpx.RequestError:
            pass
        time.sleep(1)
    strategy = "parallel" if PARALLEL else "hybrid"
    act("start", strategy)
    try:
        start = until("balanced", stable, 150)
        first = start["history"][-1]
        if "--browser" in sys.argv:
            import shutil

            from playwright.sync_api import sync_playwright

            with sync_playwright() as pw:
                browser = pw.chromium.launch(
                    executable_path=shutil.which("google-chrome"), headless=True
                )
                page = browser.new_page(viewport={"width": 1440, "height": 960})
                errors = []
                page.on("pageerror", lambda err: errors.append(str(err)))
                page.goto(ROOT.split("/api")[0] + "/control")
                page.locator("#readiness.ready").wait_for(timeout=15000)
                assert (
                    page.locator(f"#strategy [data-strategy={strategy}]").get_attribute(
                        "aria-pressed"
                    )
                    == "true"
                )
                assert page.locator(
                    "#strategy [data-strategy=traditional]"
                ).is_disabled()
                page.locator("#instruction").fill(
                    "Prioritize the API and keep CPU below 82%"
                )
                page.locator("#send").click()
                page.locator("#focus").get_by_text("API", exact=True).first.wait_for(
                    timeout=20000
                )
                page.locator("#health.stable").wait_for(timeout=70000)
                page.screenshot(path=str(out / "desktop.png"))
                page.set_viewport_size({"width": 390, "height": 844})
                assert page.evaluate(
                    "document.documentElement.scrollWidth<=window.innerWidth"
                )
                page.screenshot(path=str(out / "mobile.png"), full_page=True)
                assert not errors, errors
                browser.close()
        else:
            act("priority", "Prioritize the API and keep CPU below 82%")
        s = until("API priority", stable)
        assert (
            s["priority"]["priority"] == "api"
            and s["priority"]["limits"]["max_cpu_pct"] == 82
        )
        act("load", "traffic")
        until("traffic", stable)
        act("load", "normal")
        until("traffic cleared", stable)
        for mode in ("cpu", "combined"):
            act("load", mode)
            until(
                mode,
                lambda s, mode=mode: (
                    stable(s)
                    and s["load"] == mode
                    and s["history"][-1]["metrics"]["by_cpu"]["extra"] > 0
                ),
            )
        act("load", "normal")
        until("pressure cleared", stable)
        s = act("priority", "My priority is video encoding. The web API is secondary.")
        assert s["priority"]["priority"] == "video"
        assert s["events"][-1]["detail"]["parser"] == "LLM language parser"
        video = until("video", stable)
        assert video["history"][-1]["metrics"]["fps"] > first["metrics"]["fps"]
        act("load", "compression")
        until(
            "gzip",
            lambda s: stable(s) and s["history"][-1]["metrics"]["by_cpu"]["extra"] > 0,
        )
        act("load", "normal")
        until("gzip detached", stable)
        # Give the model a live, in-domain stretch target. Measure either outcome.
        test = act("priority", "Prioritize video at 150 FPS")
        version = test["revision"]
        act("review")

        def event(s, name):
            return any(
                e["title"] == name and e["revision"] == version for e in s["events"]
            )

        def finished_review(s):
            return event(s, "Model returned") or (
                PARALLEL and event(s, "Review cancelled")
            )

        until(
            "manual review",
            lambda s: (
                event(s, "LLM intervention")
                and (s["owner"] == "llm" or s.get("parallel_review"))
            ),
        )
        until("review finished", finished_review, 640)
        resolved = until(
            "stretch outcome", lambda s: s["health"] == "limited" or stable(s)
        )
        assert resolved["owner"] == "traditional" and stable(resolved)
        # Feasible, multi-objective request with no manual intervention.
        test = act("priority", "Prioritize the API and maintain 100 FPS")
        version = test["revision"]
        automatic = until("dual target review", lambda s: event(s, "LLM intervention"))
        assert any(
            e["revision"] == version
            and e["title"] == "LLM intervention"
            and e["detail"]["automatic"]
            for e in automatic["events"]
        )
        until("dual target review finished", finished_review, 640)
        outcome = until("dual target verified", stable)
        assert outcome["history"][-1]["metrics"]["fps"] >= 100
        assert outcome["history"][-1]["metrics"]["p95_ms"] <= 28
        assert outcome["owner"] == "traditional"
        actor = next(
            e["source"]
            for e in outcome["events"]
            if e["revision"] == version and e["title"] == "Verified"
        )
        print("Dual target verified by", actor)
        # Save a second browser view with the handoff visible, including operator vs automatic.
        if "--browser" in sys.argv:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(
                    executable_path=shutil.which("google-chrome"), headless=True
                )
                page = browser.new_page(viewport={"width": 1440, "height": 1050})
                page.on("pageerror", lambda err: errors.append(str(err)))
                page.goto(ROOT.split("/api")[0] + "/control")
                marker = ".overlap" if PARALLEL else ".llm"
                page.locator(f"#strip {marker}").first.wait_for()
                page.locator("#trad.on").wait_for()
                page.locator("#outcome").wait_for()
                assert page.locator("#outcomeMeta").inner_text().startswith("Automatic")
                page.locator("#filter").select_option("llm")
                assert page.locator("#events .traditional").count() == 0
                title = (
                    "Model returned"
                    if event(outcome, "Model returned")
                    else "Review cancelled"
                )
                page.get_by_text(title, exact=True).first.click()
                page.locator("#events details[open] pre").first.wait_for()
                page.screenshot(path=str(out / "handoff.png"), full_page=True)
                page.goto(ROOT.split("/api")[0] + "/control/recorded")
                page.locator("#llm.on").wait_for()
                assert not page.locator("#toggle").is_visible()
                for label in (
                    "Model response",
                    "Trial result",
                    "Dual target",
                    "Unmet",
                    "Recovery",
                ):
                    page.get_by_role("button", name=label, exact=True).click()
                    if label == "Unmet":
                        assert page.locator("#health").inner_text() == "Outside target"
                assert page.locator("#health").inner_text() == "Within target"
                assert state()["revision"] == version
                assert not errors, errors
                browser.close()
        # Intentionally infeasible. Trigger the same feedback and escalation as a real conflict.
        test = act("priority", "Prioritize video at 600 fps")
        version = test["revision"]
        s = until(
            "automatic escalation",
            lambda s: event(s, "LLM intervention") and event(s, "Settings applied"),
        )
        assert any(
            e["title"] == "LLM intervention"
            and e["revision"] == version
            and e["detail"]["automatic"]
            for e in s["events"]
        )
        assert any(
            e["revision"] == version
            and e["source"] == "traditional"
            and e["title"] == "Settings applied"
            for e in s["events"]
        )
        back = until("infeasible review finished", finished_review, 640)
        assert not stable(back)
        until("unresolved", lambda s: s["health"] == "limited")
        assert (
            sum(
                h["revision"] == version
                and (h["owner"] == "llm" or h.get("parallel_review", False))
                and h["metrics"]["requests"] > 0
                for h in back["history"]
            )
            > 0
        )
        act("priority", "Balance everything")
        recovered = until("recovered", stable)
        assert recovered["priority"]["priority"] == "balanced"
        assert any("verified profile" in e["note"] for e in recovered["events"])
        assert all(
            h["pids"][k] == first["pids"][k]
            for h in recovered["history"]
            for k in ["api", "postgres"]
        )
        assert all(
            h["metrics"]["sent"] and h["metrics"]["requests"]
            for h in recovered["history"]
        )
        assert (
            recovered["history"][-1]["totals"]["queries"] > first["totals"]["queries"]
        )
        assert (
            client.post(ROOT + "/priority", json={"value": "CPU 150%"}).status_code
            == 409
        )
        assert client.post(ROOT + "/load", json={"value": "bogus"}).status_code == 409
        assert (
            client.post(
                ROOT + "/stop", json={}, headers={"Origin": "https://unrelated.invalid"}
            ).status_code
            == 403
        )
        assert state()["revision"] == recovered["revision"]
    finally:
        act("stop")
        until("workers stopped", lambda s: s["stage"] == "offline", 75)


if __name__ == "__main__":
    main()
