#!/usr/bin/env python3
"""Clock-honesty tests for the #170 saved Dashboard readiness runner."""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

RUNNER = Path(__file__).resolve().parent / "saved_dashboard_readiness_170.py"
OBSERVE = Path(__file__).resolve().parent / "saved_dashboard_readiness_170_observe.js"
SERVE = Path(__file__).resolve().parent / "saved_dashboard_readiness_170_serve.py"


def load_runner():
    spec = importlib.util.spec_from_file_location("saved_dashboard_readiness_170", RUNNER)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def sample_record():
    return {
        "scenario": "post-commit",
        "nav": {"wall": 1_700_000_000_120, "monotonic": 55.0},
        "commitHttp": {
            "started": 1_700_000_000_000,
            "finished": 1_700_000_000_040,
            "startedClock": 10.0,
            "finishedClock": 40.0,
            "text": '{"id": 8, "asset_symbol": "AAPL"}',
        },
        "clockMarks": {
            "postStartClock": 10.0,
            "postEndClock": 40.0,
            "navStartClock": 55.0,
        },
        "lastSavedReadySeconds": 1.2,
        "lastCurrentReadySeconds": 1.2,
        "pairVersion": 7,
    }


def commit_event():
    return {
        "transaction_id": 8,
        "generation": 6,
        "committed_monotonic": 100.0,
        "committed_wall": 1_700_000_000.010,
        "anchor": "django.db.transaction.on_commit",
    }


def worker_event():
    return {
        "generation": 6,
        "claimed_monotonic": 100.04,
        "build_started_monotonic": 100.94,
        "published_monotonic": 101.10,
        "result": {"published": True, "version": 7},
    }


def test_http_to_nav_is_measured_not_zero(runner) -> None:
    stages = runner.build_stage_clocks(
        sample_record(), commit_event=commit_event(), worker_event=worker_event()
    )
    assert stages["http_confirm_to_navigation_s"] == 0.015
    assert stages["commit_to_navigation_s"] == 0.015
    assert stages["commit_to_navigation_s"] != 0
    record = sample_record()
    record["stages"] = stages
    record["commitToNavigationSeconds"] = stages["commit_to_navigation_s"]
    assert runner.clock_honesty_errors(record) == []


def test_claim_uses_on_commit_not_http(runner) -> None:
    early = worker_event()
    early["claimed_monotonic"] = 99.997
    stages = runner.build_stage_clocks(
        sample_record(), commit_event=commit_event(), worker_event=early
    )
    assert abs(stages["commit_to_claim_s"] - (-0.003)) < 1e-12
    # Negative same-process deltas stay visible; they are not clipped to zero.
    assert stages["commit_to_claim_s"] < 0


def test_fabricated_zero_is_rejected(runner) -> None:
    record = sample_record()
    record["clockMarks"] = {
        "postStartClock": 10.0,
        "postEndClock": 40.0,
        "navStartClock": 40.0,
    }
    record["nav"] = {"wall": record["commitHttp"]["finished"], "monotonic": 40.0}
    stages = runner.build_stage_clocks(
        record, commit_event=commit_event(), worker_event=worker_event()
    )
    record["stages"] = stages
    record["commitToNavigationSeconds"] = stages["commit_to_navigation_s"]
    errors = runner.clock_honesty_errors(record)
    assert errors, "fabricated zero must fail honesty"


def test_generation_match_not_first_later_event(runner) -> None:
    workers = [
        {"generation": 5, "result": {"published": True, "version": 6}, "claimed_monotonic": 1},
        {"generation": 6, "result": {"published": True, "version": 7}, "claimed_monotonic": 2},
    ]
    matched = runner.match_worker_event(workers, 6, 7)
    assert matched["generation"] == 6
    commits = [
        {"transaction_id": 7, "generation": 5},
        {"transaction_id": 8, "generation": 6},
    ]
    assert runner.match_commit_event(commits, 8)["generation"] == 6
    assert runner.parse_transaction_id({"text": '{"id": 8, "asset_symbol": "AAPL"'}) == 8


def test_sources_forbid_old_clock_bugs() -> None:
    runner_src = RUNNER.read_text()
    observe_src = OBSERVE.read_text()
    serve_src = SERVE.read_text()
    assert ("nav_wall" + " =") not in runner_src
    assert "commit_wall_after" not in runner_src
    assert "commitThenNavigate" in observe_src
    assert "commitThenNavigate" in runner_src
    assert "on_commit" in serve_src
    assert "commit-events.jsonl" in serve_src
    spec_fresh_second_job = "commit_change(" in runner_src
    assert not spec_fresh_second_job, "fresh post-commit must not launch a separate commit job"


def main() -> int:
    runner = load_runner()
    tests = [
        test_http_to_nav_is_measured_not_zero,
        test_claim_uses_on_commit_not_http,
        test_fabricated_zero_is_rejected,
        test_generation_match_not_first_later_event,
    ]
    for test in tests:
        test(runner)
        print(f"PASS {test.__name__}", flush=True)
    test_sources_forbid_old_clock_bugs()
    print("PASS test_sources_forbid_old_clock_bugs")
    runner.run_clock_self_check()
    print("PASS run_clock_self_check")
    print(json.dumps({"passed": len(tests) + 2}))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except AssertionError as exc:
        print(f"FAIL {exc}", file=sys.stderr)
        raise SystemExit(1)
