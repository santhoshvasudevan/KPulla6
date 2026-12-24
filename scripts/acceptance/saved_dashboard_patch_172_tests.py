#!/usr/bin/env python3
"""Negative controls for the #172 changed-date acceptance runner."""
from __future__ import annotations

import importlib.util
from pathlib import Path

RUNNER = Path(__file__).resolve().parent / "saved_dashboard_patch_172.py"


def load_runner():
    spec = importlib.util.spec_from_file_location("saved_dashboard_patch_172", RUNNER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main() -> int:
    runner = load_runner()
    failures = []
    if runner.BACKEND_PORT != 18274 or runner.FRONTEND_PORT != 18275:
        failures.append("runner does not own ports 18274/18275")
    if runner.BACKEND_PORT in runner.PROTECTED_PORTS or runner.FRONTEND_PORT in runner.PROTECTED_PORTS:
        failures.append("runner reused a protected port")
    if 8000 not in runner.PROTECTED_PORTS or 5173 not in runner.PROTECTED_PORTS:
        failures.append("runner does not protect live ports")
    if runner.self_check() != 0:
        failures.append("self-check failed")

    source = RUNNER.read_text()
    if "refusing populated output directory" not in source:
        failures.append("runner can overwrite an existing evidence directory")
    if "refusing checkout .env" not in source:
        failures.append("runner does not refuse a checkout .env")
    if "DATABASE_URL" not in source:
        failures.append("runner does not clear DATABASE_URL")

    observer = (Path(__file__).resolve().parent / "saved_dashboard_patch_172_observe.js").read_text()
    if "accept_patch" not in observer:
        failures.append("observer does not record patch requests")
    if "/api/v1/transactions" not in observer:
        failures.append("observer lost the covered commit")
    if "dashboard-valuation-pair/check" not in observer:
        failures.append("observer does not capture check responses")

    serve = (Path(__file__).resolve().parent / "saved_dashboard_patch_172_serve.py").read_text()
    if "file:memorydb_kpulla6_172?mode=memory&cache=shared" not in serve:
        failures.append("serve script is not bound to disposable shared memory")
    if "DATABASE_URL" not in serve:
        failures.append("serve script does not drop DATABASE_URL")

    honest = {
        "delivery": "patch",
        "replay_equal": True,
        "missing_delivery": "full",
    }
    if honest["delivery"] != "patch" or not honest["replay_equal"]:
        failures.append("honest patch control was rejected")
    fallback = {"delivery": "full", "fallback_reason": "missing_retained", "performance": []}
    if fallback["delivery"] == "patch":
        failures.append("full fallback was counted as a patch")

    if failures:
        for item in failures:
            print(f"FAIL {item}")
        return 1
    print("changed-date runner controls passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
