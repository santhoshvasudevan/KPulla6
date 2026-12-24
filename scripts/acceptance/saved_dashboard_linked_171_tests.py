#!/usr/bin/env python3
"""Negative controls for the #171 linked-range readiness runner."""
from __future__ import annotations

import importlib.util
from pathlib import Path

RUNNER = Path(__file__).resolve().parent / "saved_dashboard_linked_171.py"


def load_runner():
    spec = importlib.util.spec_from_file_location("saved_dashboard_linked_171", RUNNER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main() -> int:
    runner = load_runner()
    failures = []

    fallback = {
        "lastSavedReadyMs": None,
        "lastCurrentReadyMs": 400,
        "usedIndependentFallback": True,
        "error": None,
        "scrollY": 0,
    }
    scored = runner.score_sample(fallback, require_saved=True)
    if scored["savedUnderTwo"] or scored["savedMilestone"] != "miss":
        failures.append("fallback was counted as a saved pass")

    late_saved = {
        "lastSavedReadyMs": 2500,
        "lastCurrentReadyMs": 2600,
        "usedIndependentFallback": False,
        "error": None,
        "scrollY": 0,
    }
    scored = runner.score_sample(late_saved, require_saved=True)
    if scored["savedUnderTwo"]:
        failures.append("2.500s saved sample was treated as under 2.000s")

    scrolled = {
        "lastSavedReadyMs": 200,
        "lastCurrentReadyMs": 300,
        "usedIndependentFallback": False,
        "error": None,
        "scrollY": 40,
    }
    scored = runner.score_sample(scrolled, require_saved=True)
    if scored["savedUnderTwo"] or scored["currentUnderFive"]:
        failures.append("scrolled sample was counted ready")

    honest = {
        "lastSavedReadyMs": 180,
        "lastCurrentReadyMs": 220,
        "usedIndependentFallback": False,
        "error": None,
        "scrollY": 0,
    }
    scored = runner.score_sample(honest, require_saved=True)
    if not scored["savedUnderTwo"] or not scored["currentUnderFive"]:
        failures.append("honest saved/current sample was rejected")

    source = RUNNER.read_text()
    if 'KPULLA6_171_BACKEND_PORT", "18272"' not in source or 'KPULLA6_171_FRONTEND_PORT", "18273"' not in source:
        failures.append("runner does not own ports 18272/18273")
    if 'KPULLA6_170_BACKEND_PORT' in source or '18270' == str(runner.BACKEND_PORT):
        failures.append("runner reused #170 ports")
    observer = (Path(__file__).resolve().parent / "saved_dashboard_linked_171_observe.js").read_text()
    if "performance.now" not in observer:
        failures.append("observer lost the inert monotonic clock")
    if "node.click()" not in observer or "scrollYAfterClick" not in observer:
        failures.append("observer click can scroll the page")

    if failures:
        for item in failures:
            print(f"FAIL {item}")
        return 1
    print("linked-range runner controls passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
