#!/usr/bin/env python3
"""Production-build signed-in synthetic measurement for saved default Dashboard #170."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import signal
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

WORKTREE = Path(__file__).resolve().parents[2]
BACKEND = WORKTREE / "backend"
FRONTEND = WORKTREE / "frontend"
SCRIPTS = Path(__file__).resolve().parent
LOCAL_RUN_ROOT = WORKTREE / ".orchestration" / "runs" / "saved-dashboard-readiness-170"
PROTECTED_PORTS = (8000, 5173, 8002, 18176, 18177)
BACKEND_PORT = int(os.environ.get("KPULLA6_170_BACKEND_PORT", "18270"))
FRONTEND_PORT = int(os.environ.get("KPULLA6_170_FRONTEND_PORT", "18271"))
ORIGIN = f"http://127.0.0.1:{FRONTEND_PORT}"
BACKEND_ORIGIN = f"http://127.0.0.1:{BACKEND_PORT}"
HIT_USER = os.environ.get("KPULLA6_170_HIT_USER", "ready170hit")
NONE_USER = os.environ.get("KPULLA6_170_NONE_USER", "ready170none")
PASSWORD = os.environ.get("KPULLA6_170_PASSWORD", "Ready170-local-only")
PYTHON = BACKEND / ".venv" / "bin" / "python3"
TIMEOUT_MS = 20000
SAVED_GATE_S = 2.0
CURRENT_GATE_S = 5.0
DELAY_MS = 800
PROBE_AT_MS = 200
SESSION = ""


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    digest.update(path.read_bytes())
    return digest.hexdigest()


def write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2) + "\n")
    tmp.replace(path)


def listener_pid(port: int) -> int | None:
    try:
        out = subprocess.check_output(
            ["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-t"],
            text=True,
        ).strip()
    except subprocess.CalledProcessError:
        return None
    if not out:
        return None
    return int(out.splitlines()[0])


def listener_command(pid: int | None) -> str | None:
    if pid is None:
        return None
    try:
        out = subprocess.check_output(["ps", "-p", str(pid), "-o", "comm="], text=True).strip()
    except subprocess.CalledProcessError:
        return None
    return out or None


def listener_identity(port: int) -> dict:
    pid = listener_pid(port)
    return {"listening": pid is not None, "pid": pid, "command": listener_command(pid)}


def dir_is_populated(path: Path) -> bool:
    if not path.exists():
        return False
    try:
        next(path.iterdir())
    except StopIteration:
        return False
    return True


def new_run_id() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def wait_http(url: str, timeout_s: float = 30.0) -> None:
    deadline = time.time() + timeout_s
    last = None
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as resp:
                if 200 <= resp.status < 500:
                    return
        except Exception as exc:  # noqa: BLE001
            last = exc
        time.sleep(0.2)
    raise SystemExit(f"timeout waiting for {url}: {last}")


def run_logged(cmd, *, cwd=None, env=None, log_path: Path, check=True):
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("w") as log:
        proc = subprocess.run(
            cmd,
            cwd=cwd,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            text=True,
            check=False,
        )
    if check and proc.returncode != 0:
        raise SystemExit(f"command failed ({proc.returncode}): {' '.join(cmd)}")
    return proc.returncode


def playwright(args, log_path: Path | None = None) -> str:
    if not SESSION:
        raise SystemExit("browser session is not configured")
    cmd = ["playwright-cli", f"-s={SESSION}", *args]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    text = (proc.stdout or "") + (proc.stderr or "")
    if log_path is not None:
        log_path.write_text(text)
    if proc.returncode != 0:
        raise SystemExit(f"playwright-cli failed ({proc.returncode}): {text[-2000:]}")
    return text


def parse_run_code(raw: str):
    text = raw.strip()
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end < 0:
        raise SystemExit(f"could not parse playwright result: {text[-1000:]}")
    return json.loads(text[start : end + 1])


def resolve_run_dir(evidence_dir: str | None, run_id: str | None = None) -> tuple[Path, Path, Path, str]:
    rid = run_id or new_run_id()
    if evidence_dir:
        evidence = Path(evidence_dir).expanduser().resolve()
        run_dir = evidence.parent if evidence.name == "evidence" else evidence
        if evidence.name != "evidence":
            evidence = run_dir / "evidence"
    else:
        env_run = os.environ.get("KPULLA6_170_RUN_DIR")
        if env_run:
            run_dir = Path(env_run).expanduser().resolve()
        else:
            run_dir = (LOCAL_RUN_ROOT / f"run-{rid}").resolve()
        evidence = run_dir / "evidence"
    logs = run_dir / "logs"
    if dir_is_populated(evidence) or dir_is_populated(logs):
        raise SystemExit(f"refusing populated output directory: {run_dir}")
    if BACKEND_PORT in PROTECTED_PORTS or FRONTEND_PORT in PROTECTED_PORTS:
        raise SystemExit("refusing live or preview ports")
    if BACKEND_PORT == FRONTEND_PORT:
        raise SystemExit("refusing identical backend and frontend ports")
    return run_dir, evidence, logs, rid


class Stack:
    def __init__(self, evidence: Path, logs: Path, dist: Path):
        self.backend = None
        self.frontend = None
        self.evidence = evidence
        self.logs = logs
        self.dist = dist

    def start(self):
        if listener_pid(BACKEND_PORT) or listener_pid(FRONTEND_PORT):
            raise SystemExit("refusing to start: #170 ports already in use")
        env = os.environ.copy()
        env["DJANGO_TEST_USE_SQLITE"] = "1"
        env["KPULLA6_SAVED_DASHBOARD_PAIR"] = "1"
        env["KPULLA6_170_EVIDENCE"] = str(self.evidence)
        env["KPULLA6_170_BACKEND_PORT"] = str(BACKEND_PORT)
        env["KPULLA6_170_FRONTEND_PORT"] = str(FRONTEND_PORT)
        env["KPULLA6_170_BACKEND_ORIGIN"] = BACKEND_ORIGIN
        env["KPULLA6_170_DIST"] = str(self.dist)
        env.pop("DATABASE_URL", None)
        env.pop("KPULLA6_DB_TARGET", None)
        self.logs.mkdir(parents=True, exist_ok=True)
        backend_log = (self.logs / "backend.log").open("w")
        self.backend = subprocess.Popen(
            [str(PYTHON), str(SCRIPTS / "saved_dashboard_readiness_170_serve.py")],
            cwd=str(BACKEND),
            env=env,
            stdout=backend_log,
            stderr=subprocess.STDOUT,
        )
        wait_http(f"{BACKEND_ORIGIN}/api/v1/health", timeout_s=90)
        frontend_log = (self.logs / "frontend.log").open("w")
        self.frontend = subprocess.Popen(
            ["node", str(SCRIPTS / "saved_dashboard_readiness_170_frontend.mjs")],
            cwd=str(WORKTREE),
            env=env,
            stdout=frontend_log,
            stderr=subprocess.STDOUT,
        )
        wait_http(ORIGIN + "/", timeout_s=20)

    def stop(self):
        for proc in (self.frontend, self.backend):
            if proc is None:
                continue
            if proc.poll() is None:
                proc.send_signal(signal.SIGTERM)
                try:
                    proc.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)


def build_frontend(evidence: Path, logs: Path) -> tuple[dict, Path]:
    dist = evidence / "dist-flag-on"
    env = os.environ.copy()
    env.pop("VITE_API_BASE_URL", None)
    env["VITE_SAVED_DASHBOARD_PAIR"] = "1"
    log = logs / "frontend-build.log"
    logs.mkdir(parents=True, exist_ok=True)
    code = run_logged(
        ["npm", "run", "build", "--", "--outDir", str(dist), "--emptyOutDir"],
        cwd=str(FRONTEND),
        env=env,
        log_path=log,
        check=True,
    )
    assets = sorted((dist / "assets").glob("*")) if (dist / "assets").exists() else []
    hashes = {p.name: sha256_file(p) for p in [dist / "index.html", *assets] if p.is_file()}
    payload = {
        "exit_code": code,
        "saved_pair_client_flag": "1",
        "dist": str(dist),
        "dist_hashes": hashes,
        "built_at": utc_now(),
    }
    write_json(evidence / "build.json", payload)
    return payload, dist


def login(evidence: Path, username: str) -> None:
    env = os.environ.copy()
    env["PLAYWRIGHT_MCP_VIEWPORT_SIZE"] = "1440x900"
    subprocess.run(
        ["playwright-cli", f"-s={SESSION}", "close"],
        capture_output=True,
        text=True,
        check=False,
    )
    subprocess.run(
        ["playwright-cli", f"-s={SESSION}", "delete-data"],
        capture_output=True,
        text=True,
        check=False,
    )
    subprocess.check_call(
        ["playwright-cli", f"-s={SESSION}", "open", f"{ORIGIN}/login", "--persistent"],
        env=env,
    )
    playwright(["resize", "1440", "900"])
    login_js = evidence / f"login-{username}.js"
    login_js.write_text(
        f"""async (page) => {{
  await page.goto("{ORIGIN}/login", {{ waitUntil: "domcontentloaded", timeout: 20000 }});
  await page.fill("#login-identifier", {json.dumps(username)});
  await page.fill("#login-password", {json.dumps(PASSWORD)});
  await Promise.all([
    page.waitForURL("**/dashboard", {{ timeout: 20000 }}),
    page.click("button[type=submit]"),
  ]);
  await page.waitForSelector("#sidebar-display-currency:not([disabled])", {{ timeout: 20000 }});
  const currency = await page.locator("#sidebar-display-currency").inputValue();
  const scope = await page.locator("#sidebar-portfolio-view").inputValue();
  return {{ currency, scope, path: new URL(page.url()).pathname, scrollY: await page.evaluate(() => window.scrollY) }};
}}
"""
    )
    result = parse_run_code(playwright(["run-code", f"--filename={login_js}"]))
    write_json(
        evidence / f"login-{username}.json",
        {k: result.get(k) for k in ("currency", "scope", "path")},
    )
    if result.get("currency") != "EUR" or result.get("scope") != "all":
        raise SystemExit(f"login context mismatch: {result}")


def load_seed(evidence: Path) -> dict:
    return json.loads((evidence / "seed.json").read_text())


def sample_spec(mode: str, repeat: int, extra: dict | None = None) -> dict:
    spec = {
        "origin": ORIGIN,
        "backendOrigin": BACKEND_ORIGIN,
        "path": "/dashboard",
        "mode": mode,
        "sample": repeat,
        "timeoutMs": TIMEOUT_MS,
        "pollMs": 25,
        "warmSource": "/settings",
        "scenario": "unchanged",
    }
    if extra:
        spec.update(extra)
    return spec


def run_sample(
    mode: str,
    repeat: int,
    evidence: Path,
    extra: dict | None = None,
    filename_prefix: str | None = None,
) -> dict:
    spec = sample_spec(mode, repeat, extra)
    template = (SCRIPTS / "saved_dashboard_readiness_170_observe.js").read_text()
    stem = filename_prefix or f"{spec.get('scenario')}-{mode}-{repeat}"
    sample_js = evidence / "samples" / f"{stem}.js"
    sample_js.parent.mkdir(parents=True, exist_ok=True)
    sample_js.write_text(template.replace("SPEC_PLACEHOLDER", json.dumps(spec)))
    raw = playwright(["run-code", f"--filename={sample_js}"])
    result = parse_run_code(raw)
    saved_s = None if result.get("lastSavedReadyMs") is None else result["lastSavedReadyMs"] / 1000.0
    current_s = None if result.get("lastCurrentReadyMs") is None else result["lastCurrentReadyMs"] / 1000.0
    no_saved = bool(spec.get("noSaved"))
    record = {
        "mode": mode,
        "repeat": repeat,
        "scenario": spec.get("scenario"),
        "error": result.get("error"),
        "savedError": result.get("savedError"),
        "lastSavedReadyMs": result.get("lastSavedReadyMs"),
        "lastCurrentReadyMs": result.get("lastCurrentReadyMs"),
        "lastSavedReadySeconds": saved_s,
        "lastCurrentReadySeconds": current_s,
        "savedMilestone": "n/a" if no_saved else saved_s,
        "savedUnderTwo": False if no_saved else bool(saved_s is not None and saved_s < SAVED_GATE_S and not result.get("savedError")),
        "currentUnderFive": bool(current_s is not None and current_s < CURRENT_GATE_S and not result.get("error")),
        "clock": result.get("clock"),
        "scrollY": result.get("scrollY"),
        "freshness": result.get("freshness"),
        "reads": result.get("reads"),
        "competing": result.get("competing"),
        "early": result.get("early"),
        "healthCoverage": result.get("healthCoverage"),
        "healthReview": result.get("healthReview"),
        "valueText": result.get("valueText"),
        "sawUpdating": result.get("sawUpdating"),
        "documentId": result.get("documentId"),
        "documentPreserved": result.get("documentPreserved"),
        "warmActivation": result.get("warmActivation"),
        "pairVersion": result.get("pairVersion"),
        "groups": result.get("groups"),
        "commit": spec.get("commit"),
        "stages": spec.get("stages"),
        "commitToNavigationSeconds": None,
        "commitHttp": result.get("commitHttp"),
        "nav": result.get("nav"),
        "clockMarks": result.get("clockMarks"),
    }
    write_json(evidence / "samples" / f"{stem}.json", record)
    return record


def prepare_warm(evidence: Path, stem: str) -> dict:
    spec = sample_spec("warm", 0, {"prepareWarmOnly": True, "scenario": "prepare-warm"})
    template = (SCRIPTS / "saved_dashboard_readiness_170_observe.js").read_text()
    sample_js = evidence / "samples" / f"{stem}.js"
    sample_js.parent.mkdir(parents=True, exist_ok=True)
    sample_js.write_text(template.replace("SPEC_PLACEHOLDER", json.dumps(spec)))
    result = parse_run_code(playwright(["run-code", f"--filename={sample_js}"]))
    write_json(evidence / "samples" / f"{stem}.json", result)
    if not result.get("prepared"):
        raise SystemExit(f"warm prepare failed: {result}")
    return result


def commit_payload(seed: dict) -> dict:
    return {
        "portfolio_id": seed["portfolio_id"],
        "asset_symbol": "AAPL",
        "date": seed.get("valuation_date"),
        "type": "BUY",
        "quantity": "1",
        "price_per_share": "100",
        "currency": "EUR",
        "fees": "0",
    }


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows = []
    for line in path.read_text().splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def worker_events(evidence: Path) -> list[dict]:
    return read_jsonl(evidence / "worker-events.jsonl")


def commit_events(evidence: Path) -> list[dict]:
    return read_jsonl(evidence / "commit-events.jsonl")


def parse_transaction_id(commit_http: dict | None) -> int | None:
    if not commit_http:
        return None
    text = commit_http.get("text") or ""
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        if start < 0:
            return None
        try:
            payload = json.loads(text[start:] + ("}" if not text.rstrip().endswith("}") else ""))
        except json.JSONDecodeError:
            marker = '"id":'
            idx = text.find(marker)
            if idx < 0:
                return None
            digits = []
            for char in text[idx + len(marker) :]:
                if char.isdigit():
                    digits.append(char)
                elif digits:
                    break
            return int("".join(digits)) if digits else None
    txn_id = payload.get("id") if isinstance(payload, dict) else None
    return int(txn_id) if txn_id is not None else None


def ms_delta(later, earlier):
    if later is None or earlier is None:
        return None
    return (later - earlier) / 1000.0


def seconds_delta(later, earlier):
    if later is None or earlier is None:
        return None
    return later - earlier


def bracket(lower, upper, *, method: str, limit: str) -> dict:
    return {
        "lower_s": lower,
        "upper_s": upper,
        "method": method,
        "limit": limit,
        "exact": False,
    }


def match_commit_event(events: list[dict], transaction_id: int | None) -> dict | None:
    if transaction_id is None:
        return events[-1] if events else None
    matched = [row for row in events if row.get("transaction_id") == transaction_id]
    return matched[-1] if matched else None


def match_worker_event(events: list[dict], generation, pair_version) -> dict | None:
    published = [row for row in events if (row.get("result") or {}).get("published")]
    if generation is not None:
        by_generation = [row for row in published if row.get("generation") == generation]
        if by_generation:
            return by_generation[-1]
    if pair_version is not None:
        by_version = [
            row for row in published if (row.get("result") or {}).get("version") == pair_version
        ]
        if by_version:
            return by_version[-1]
    return None


def build_stage_clocks(
    record: dict,
    *,
    commit_event: dict | None,
    worker_event: dict | None,
) -> dict:
    """Build diagnostic stage clocks without fabricating zero or clipping negatives."""
    nav = record.get("nav") or {}
    marks = record.get("clockMarks") or {}
    http = record.get("commitHttp") or {}
    http_to_nav = ms_delta(marks.get("navStartClock"), marks.get("postEndClock"))
    post_to_nav = ms_delta(marks.get("navStartClock"), marks.get("postStartClock"))
    nav_to_saved = record.get("lastSavedReadySeconds")
    nav_to_current = record.get("lastCurrentReadySeconds")
    commit_wall_estimate = seconds_delta(nav.get("wall") / 1000.0 if nav.get("wall") is not None else None, (commit_event or {}).get("committed_wall"))
    stages = {
        "clock_method": {
            "commit_anchor": "django.db.transaction.on_commit on the disposable server",
            "navigation": "inert same-session performance.now at goto/click, plus Date.now wall",
            "claim_build_publish": "same disposable-server process time.monotonic",
            "cross_process": "HTTP confirm-to-navigation is same-browser-clock; wall estimate is labeled uncertain",
            "no_waiting_on_publish": True,
        },
        "nav": {
            "wall_ms": nav.get("wall"),
            "monotonic_ms": nav.get("monotonic"),
        },
        "http_confirm_to_navigation_s": http_to_nav,
        "commit_to_navigation_bracket_s": bracket(
            http_to_nav,
            post_to_nav,
            method="same-browser-clock; commit is inside the POST window",
            limit="on_commit precedes HTTP confirmation; navigation is observed after confirmation in the same evaluation",
        ),
        "commit_to_navigation_wall_estimate_s": commit_wall_estimate,
        "commit_to_navigation_wall_estimate_limit": "same-host wall clocks; not a same-process monotonic measurement",
        "commit_to_claim_s": None,
        "claim_to_build_s": None,
        "build_to_publish_s": None,
        "claim_to_publish_s": None,
        "commit_to_publish_s": None,
        "publish_to_current_bracket_s": None,
        "navigation_to_saved_s": nav_to_saved,
        "navigation_to_current_s": nav_to_current,
        "commit_event": commit_event,
        "worker_event": worker_event,
        "transaction_id": parse_transaction_id(http) if http else None,
        "generation": None if commit_event is None else commit_event.get("generation"),
    }
    if commit_event is not None and worker_event is not None:
        committed = commit_event.get("committed_monotonic")
        claimed = worker_event.get("claimed_monotonic")
        build_started = worker_event.get("build_started_monotonic")
        published = worker_event.get("published_monotonic")
        stages["commit_to_claim_s"] = seconds_delta(claimed, committed)
        stages["claim_to_build_s"] = seconds_delta(build_started, claimed)
        stages["build_to_publish_s"] = seconds_delta(published, build_started)
        stages["claim_to_publish_s"] = seconds_delta(published, claimed)
        stages["commit_to_publish_s"] = seconds_delta(published, committed)
        if nav_to_current is not None and http_to_nav is not None and post_to_nav is not None:
            commit_to_current_lower = http_to_nav + nav_to_current
            commit_to_current_upper = post_to_nav + nav_to_current
            publish_delta = stages["commit_to_publish_s"]
            if publish_delta is not None:
                stages["publish_to_current_bracket_s"] = bracket(
                    commit_to_current_lower - publish_delta,
                    commit_to_current_upper - publish_delta,
                    method="same-process commit-to-publish subtracted from browser commit-to-current bracket",
                    limit="browser and server monotonic clocks are not assumed identical",
                )
    if http_to_nav is not None:
        stages["commit_to_navigation_s"] = http_to_nav
        stages["commit_to_navigation_s_meaning"] = (
            "measured HTTP-confirm-to-navigation on the inert browser clock; "
            "true source commit precedes HTTP confirmation"
        )
    else:
        stages["commit_to_navigation_s"] = None
    return stages


def wait_for_stage_events(
    evidence: Path,
    prior_commit_count: int,
    prior_worker_count: int,
    transaction_id: int | None,
    pair_version,
    timeout_s: float = 3.0,
) -> None:
    """Wait only after UI observation so diagnostics can bind the same generation."""
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        commits = commit_events(evidence)[prior_commit_count:]
        workers = worker_events(evidence)[prior_worker_count:]
        commit_event = match_commit_event(commits, transaction_id)
        generation = None if commit_event is None else commit_event.get("generation")
        worker_event = match_worker_event(workers, generation, pair_version)
        if commit_event is not None and worker_event is not None:
            return
        time.sleep(0.05)


def attach_stages(record: dict, evidence: Path, prior_commit_count: int, prior_worker_count: int) -> dict:
    txn_id = parse_transaction_id(record.get("commitHttp"))
    wait_for_stage_events(
        evidence,
        prior_commit_count,
        prior_worker_count,
        txn_id,
        record.get("pairVersion"),
    )
    commits = commit_events(evidence)
    workers = worker_events(evidence)
    new_commits = commits[prior_commit_count:]
    new_workers = workers[prior_worker_count:]
    commit_event = match_commit_event(new_commits or commits, txn_id)
    generation = None if commit_event is None else commit_event.get("generation")
    worker_event = match_worker_event(new_workers or workers, generation, record.get("pairVersion"))
    stages = build_stage_clocks(record, commit_event=commit_event, worker_event=worker_event)
    record["stages"] = stages
    record["commit"] = {
        "transaction_id": txn_id,
        "generation": generation,
        "anchor": None if commit_event is None else commit_event.get("anchor"),
        "committed_monotonic": None if commit_event is None else commit_event.get("committed_monotonic"),
        "committed_wall": None if commit_event is None else commit_event.get("committed_wall"),
        "http": record.get("commitHttp"),
        "http_is_not_commit_anchor": True,
    }
    record["commitToNavigationSeconds"] = stages.get("commit_to_navigation_s")
    record["httpConfirmToNavigationSeconds"] = stages.get("http_confirm_to_navigation_s")
    return record


def clock_honesty_errors(record: dict) -> list[str]:
    errors = []
    if record.get("scenario") != "post-commit":
        return errors
    nav = record.get("nav") or {}
    http = record.get("commitHttp") or {}
    stages = record.get("stages") or {}
    if nav.get("wall") is None or nav.get("monotonic") is None:
        errors.append("missing measured navigation wall/monotonic")
    if http.get("finishedClock") is None and http.get("finished") is None:
        errors.append("missing HTTP confirmation timestamp")
    commit_to_nav = stages.get("commit_to_navigation_s")
    http_to_nav = stages.get("http_confirm_to_navigation_s")
    if commit_to_nav == 0 or commit_to_nav == 0.0:
        errors.append("fabricated zero commit-to-navigation")
    if http_to_nav is not None and http_to_nav < 0:
        errors.append("negative HTTP-confirm-to-navigation")
    if record.get("commitToNavigationSeconds") == 0 or record.get("commitToNavigationSeconds") == 0.0:
        errors.append("fabricated zero commitToNavigationSeconds")
    if stages.get("commit_to_claim_s") is not None and http.get("finished") is not None:
        # Claim may precede HTTP confirmation; that is allowed. HTTP must not be the claim origin.
        if stages.get("commit_event") in (None, {}):
            errors.append("claim stage missing on_commit anchor")
    wall_estimate = stages.get("commit_to_navigation_wall_estimate_s")
    if wall_estimate == 0 or wall_estimate == 0.0:
        errors.append("wall estimate equals zero")
    return errors


def run_gating_checks(evidence: Path) -> dict:
    delay = run_sample(
        "fresh",
        0,
        evidence,
        extra={"delayApi": "/portfolio/dashboard-valuation-pair", "delayMs": DELAY_MS, "probeAtMs": PROBE_AT_MS},
        filename_prefix="check-delay-pair",
    )
    failed = run_sample(
        "fresh",
        0,
        evidence,
        extra={"failApi": "/portfolio/dashboard-valuation-pair", "noSaved": False},
        filename_prefix="check-fail-pair",
    )
    dropped = run_sample(
        "fresh",
        0,
        evidence,
        extra={
            "dropGroup": "net_contributions",
            "delayApi": "/portfolio/net-contributions",
            "delayMs": DELAY_MS,
            "probeAtMs": PROBE_AT_MS,
        },
        filename_prefix="check-missing-group-delay",
    )
    malformed = run_sample(
        "fresh",
        0,
        evidence,
        extra={
            "dropGroup": "reconciliation",
            "malformedGroup": True,
            "failApi": "/portfolio/reconciliation-report",
        },
        filename_prefix="check-malformed-group-fail",
    )
    stale = run_sample(
        "fresh",
        0,
        evidence,
        extra={"stalePair": True, "staleVersion": 1, "minPairVersion": 99},
        filename_prefix="check-stale-group",
    )
    checks = {
        "delay": {
            "earlySavedReady": (delay.get("early") or {}).get("savedReady"),
            "lastSavedReadyMs": delay.get("lastSavedReadyMs"),
            "passed": bool(
                delay.get("early")
                and delay["early"].get("savedReady") is False
                and delay.get("lastSavedReadyMs") is not None
                and delay["lastSavedReadyMs"] >= DELAY_MS
            ),
        },
        "failPair": {
            "error": failed.get("error"),
            "freshness": failed.get("freshness"),
            "currentUnderFive": failed.get("currentUnderFive"),
            "passed": bool(
                (not failed.get("freshness"))
                and (failed.get("currentUnderFive") or failed.get("error"))
            ),
        },
        "missingGroupDelay": {
            "earlySavedReady": (dropped.get("early") or {}).get("savedReady"),
            "savedError": dropped.get("savedError"),
            "lastSavedReadyMs": dropped.get("lastSavedReadyMs"),
            "currentUnderFive": dropped.get("currentUnderFive"),
            "passed": bool(
                dropped.get("early")
                and dropped["early"].get("savedReady") is False
                and dropped.get("lastSavedReadyMs") is None
                and dropped.get("currentUnderFive")
            ),
        },
        "malformedGroupFail": {
            "error": malformed.get("error"),
            "currentUnderFive": malformed.get("currentUnderFive"),
            "passed": bool(malformed.get("error") and not malformed.get("currentUnderFive")),
        },
        "staleGroup": {
            "error": stale.get("error"),
            "savedError": stale.get("savedError"),
            "pairVersion": stale.get("pairVersion"),
            "passed": bool(
                stale.get("lastCurrentReadyMs") is None and stale.get("lastSavedReadyMs") is None
            ),
        },
        "partialShell": {
            "earlySavedReady": (delay.get("early") or {}).get("savedReady"),
            "earlyShell": (delay.get("early") or {}).get("shell"),
            "passed": bool(delay.get("early") and delay["early"].get("savedReady") is False),
        },
    }
    checks["passed"] = bool(
        checks["delay"]["passed"]
        and checks["failPair"]["passed"]
        and checks["missingGroupDelay"]["passed"]
        and checks["malformedGroupFail"]["passed"]
        and checks["staleGroup"]["passed"]
        and checks["partialShell"]["passed"]
    )
    write_json(evidence / "gating-checks.json", checks)
    if not checks["passed"]:
        raise SystemExit(f"gating checks failed: {json.dumps(checks)}")
    return checks


def summarize(samples: list[dict], nosaved: dict) -> dict:
    misses = []
    for sample in samples:
        saved_miss = sample.get("savedMilestone") != "n/a" and not sample.get("savedUnderTwo")
        current_miss = not sample.get("currentUnderFive")
        if saved_miss or current_miss or sample.get("error"):
            misses.append(
                {
                    "scenario": sample.get("scenario"),
                    "mode": sample.get("mode"),
                    "repeat": sample.get("repeat"),
                    "savedSeconds": sample.get("lastSavedReadySeconds"),
                    "currentSeconds": sample.get("lastCurrentReadySeconds"),
                    "error": sample.get("error") or sample.get("savedError"),
                }
            )
    return {
        "savedGateSeconds": SAVED_GATE_S,
        "currentGateSeconds": CURRENT_GATE_S,
        "sampleCount": len(samples),
        "missCount": len(misses),
        "clock": "inert same-session page performance.now; navigation starts the clock",
        "noSaved": nosaved,
        "rankedMisses": misses,
        "hosted": "Cologne/Ireland Direct unverified; local synthetic only",
        "readinessClaim": False,
    }


def snapshot_listeners(path: Path) -> dict:
    payload = {
        "captured_at": utc_now(),
        "protected_ports": list(PROTECTED_PORTS),
        "protected": {str(port): listener_identity(port) for port in PROTECTED_PORTS},
        "task_backend": listener_identity(BACKEND_PORT),
        "task_frontend": listener_identity(FRONTEND_PORT),
    }
    write_json(path, payload)
    return payload


def protected_listeners_unchanged(before: dict, after: dict) -> bool:
    before_ports = before.get("protected") or {}
    after_ports = after.get("protected") or {}
    for port in PROTECTED_PORTS:
        key = str(port)
        if bool((before_ports.get(key) or {}).get("listening")) != bool(
            (after_ports.get(key) or {}).get("listening")
        ):
            return False
    return True


def run_clock_self_check() -> None:
    honest = {
        "scenario": "post-commit",
        "nav": {"wall": 1_700_000_000_120, "monotonic": 50.0},
        "commitHttp": {
            "started": 1_700_000_000_000,
            "finished": 1_700_000_000_040,
            "startedClock": 10.0,
            "finishedClock": 40.0,
            "text": '{"id": 8}',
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
    commit_event = {
        "transaction_id": 8,
        "generation": 6,
        "committed_monotonic": 100.0,
        "committed_wall": 1_700_000_000.010,
        "anchor": "django.db.transaction.on_commit",
    }
    worker_event = {
        "generation": 6,
        "claimed_monotonic": 100.04,
        "build_started_monotonic": 100.94,
        "published_monotonic": 101.10,
        "result": {"published": True, "version": 7},
    }
    stages = build_stage_clocks(honest, commit_event=commit_event, worker_event=worker_event)
    honest["stages"] = stages
    honest["commitToNavigationSeconds"] = stages["commit_to_navigation_s"]
    if abs(stages["http_confirm_to_navigation_s"] - 0.015) > 1e-12:
        raise SystemExit(f"self-check: expected 15ms HTTP-to-nav, got {stages['http_confirm_to_navigation_s']}")
    if abs(stages["commit_to_claim_s"] - 0.04) > 1e-12:
        raise SystemExit("self-check: claim must use on_commit monotonic, not HTTP")
    if abs(stages["claim_to_publish_s"] - 1.06) > 1e-12:
        raise SystemExit("self-check: claim-to-publish mismatch")
    errors = clock_honesty_errors(honest)
    if errors:
        raise SystemExit(f"self-check: honest sample rejected: {errors}")

    fabricated = dict(honest)
    fabricated["nav"] = {"wall": honest["commitHttp"]["finished"], "monotonic": 40.0}
    fabricated["clockMarks"] = {
        "postStartClock": 10.0,
        "postEndClock": 40.0,
        "navStartClock": 40.0,
    }
    fabricated_stages = build_stage_clocks(
        fabricated, commit_event=commit_event, worker_event=worker_event
    )
    fabricated["stages"] = fabricated_stages
    fabricated["commitToNavigationSeconds"] = fabricated_stages["commit_to_navigation_s"]
    if not clock_honesty_errors(fabricated):
        raise SystemExit("self-check: fabricated zero commit-to-navigation was not rejected")

    negative_claim_http = dict(honest)
    negative_claim_http["commitHttp"] = dict(honest["commitHttp"])
    # Claim before HTTP finished must stay measurable from on_commit, not become a clipped zero.
    early_claim = dict(worker_event)
    early_claim["claimed_monotonic"] = 100.005
    early_stages = build_stage_clocks(
        negative_claim_http, commit_event=commit_event, worker_event=early_claim
    )
    if abs(early_stages["commit_to_claim_s"] - 0.005) > 1e-12:
        raise SystemExit("self-check: early claim was not measured from on_commit")

    source = (SCRIPTS / "saved_dashboard_readiness_170.py").read_text()
    if ("nav_wall" + " =") in source:
        raise SystemExit("self-check: runner still assigns a synthetic navigation wall")
    observe = (SCRIPTS / "saved_dashboard_readiness_170_observe.js").read_text()
    if "commitThenNavigate" not in observe:
        raise SystemExit("self-check: observer missing same-evaluation commitThenNavigate")
    if "page.goto(\"about:blank\")" in observe and "postCommit" not in observe:
        raise SystemExit("self-check: fresh post-commit path still drops signed-in context")


def run_self_check() -> int:
    rid = new_run_id()
    run_dir, evidence, logs, resolved_id = resolve_run_dir(None, run_id=rid)
    if resolved_id != rid:
        raise SystemExit("self-check: run id mismatch")
    if not str(run_dir).startswith(str(LOCAL_RUN_ROOT.resolve())):
        raise SystemExit(f"self-check: default run is not under {LOCAL_RUN_ROOT}")
    populated = Path("/tmp") / f"kpulla6-170-populated-{rid}" / "evidence"
    populated.mkdir(parents=True, exist_ok=True)
    (populated / "marker.txt").write_text("occupied\n")
    try:
        resolve_run_dir(str(populated))
        raise SystemExit("self-check: populated evidence-dir was not refused")
    except SystemExit as exc:
        if "refusing populated output directory" not in str(exc):
            raise
    run_clock_self_check()
    print(json.dumps({"selfCheck": True, "defaultRunRoot": str(LOCAL_RUN_ROOT), "clockHonesty": True}, indent=2))
    return 0


def main() -> int:
    global SESSION
    parser = argparse.ArgumentParser()
    parser.add_argument("--skip-build", action="store_true")
    parser.add_argument("--sanity-only", action="store_true")
    parser.add_argument("--self-check", action="store_true")
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--evidence-dir")
    args = parser.parse_args()
    if args.self_check:
        return run_self_check()

    run_id = new_run_id()
    run_dir, evidence, logs, run_id = resolve_run_dir(args.evidence_dir, run_id=run_id)
    SESSION = os.environ.get("KPULLA6_170_SESSION") or f"saved-dashboard-170-{run_id}"
    evidence.mkdir(parents=True, exist_ok=True)
    logs.mkdir(parents=True, exist_ok=True)
    if (WORKTREE / ".env").exists() or (FRONTEND / ".env").exists() or (BACKEND / ".env").exists():
        raise SystemExit("refusing: .env present")

    before = snapshot_listeners(evidence / "listeners-before.json")
    write_json(
        evidence / "run.json",
        {"run_id": run_id, "run_dir": str(run_dir), "session": SESSION, "created_at": utc_now()},
    )
    dist = evidence / "dist-flag-on"
    if not args.skip_build:
        _build, dist = build_frontend(evidence, logs)
    source_hashes = {
        "HEAD": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=WORKTREE, text=True).strip(),
        "serve.py": sha256_file(SCRIPTS / "saved_dashboard_readiness_170_serve.py"),
        "frontend.mjs": sha256_file(SCRIPTS / "saved_dashboard_readiness_170_frontend.mjs"),
        "observe.js": sha256_file(SCRIPTS / "saved_dashboard_readiness_170_observe.js"),
        "runner.py": sha256_file(SCRIPTS / "saved_dashboard_readiness_170.py"),
        "inventory": sha256_file(WORKTREE / "docs/performance/dashboard-refresh-inventory.md"),
    }
    write_json(evidence / "source.json", source_hashes)

    stack = Stack(evidence, logs, dist)
    samples = []
    nosaved = {"savedMilestone": "n/a", "note": "no saved result is N/A, not a pass"}
    try:
        stack.start()
        login(evidence, HIT_USER)
        seed = load_seed(evidence)
        run_gating_checks(evidence)
        sanity = run_sample("fresh", 0, evidence, filename_prefix="sanity")
        write_json(evidence / "sanity.json", sanity)
        if sanity.get("error") or sanity.get("lastCurrentReadySeconds") is None:
            raise SystemExit(f"sanity failed: {sanity}")
        if args.sanity_only:
            print(json.dumps(sanity, indent=2))
            return 0
        commit_index = 0
        last_pair_version = sanity.get("pairVersion") or 1
        clock_failures = []
        for scenario in ("unchanged", "post-commit"):
            for mode in ("fresh", "warm"):
                for repeat in range(1, args.repeats + 1):
                    extra = {"scenario": scenario}
                    prior_commit_count = len(commit_events(evidence))
                    prior_worker_count = len(worker_events(evidence))
                    if scenario == "post-commit":
                        commit_index += 1
                        extra["minPairVersion"] = int(last_pair_version) + 1
                        extra["commitThenNavigate"] = True
                        extra["commitPayload"] = commit_payload(seed)
                    try:
                        if mode == "warm":
                            prepare_warm(evidence, f"prepare-{scenario}-{mode}-{repeat}")
                            extra["warmPrepared"] = True
                        sample = run_sample(
                            mode,
                            repeat,
                            evidence,
                            extra=extra,
                            filename_prefix=f"{scenario}-{mode}-{repeat}",
                        )
                    except SystemExit as exc:
                        sample = {
                            "mode": mode,
                            "repeat": repeat,
                            "scenario": scenario,
                            "error": str(exc),
                            "savedError": str(exc),
                            "lastSavedReadySeconds": None,
                            "lastCurrentReadySeconds": None,
                            "savedMilestone": None,
                            "savedUnderTwo": False,
                            "currentUnderFive": False,
                        }
                    if scenario == "post-commit":
                        attach_stages(sample, evidence, prior_commit_count, prior_worker_count)
                        honesty = clock_honesty_errors(sample)
                        sample["clockHonestyErrors"] = honesty
                        if honesty:
                            clock_failures.append(
                                {
                                    "scenario": scenario,
                                    "mode": mode,
                                    "repeat": repeat,
                                    "errors": honesty,
                                }
                            )
                    write_json(
                        evidence / "samples" / f"{scenario}-{mode}-{repeat}.json",
                        sample,
                    )
                    if sample.get("pairVersion"):
                        last_pair_version = sample["pairVersion"]
                    samples.append(sample)
                    print(
                        f"{scenario} {mode} #{repeat}: saved={sample.get('lastSavedReadySeconds')} "
                        f"current={sample.get('lastCurrentReadySeconds')} "
                        f"commitToNav={sample.get('commitToNavigationSeconds')} error={sample.get('error')}",
                        flush=True,
                    )
        login(evidence, NONE_USER)
        nosaved_sample = run_sample(
            "fresh",
            1,
            evidence,
            extra={"noSaved": True, "scenario": "no-saved"},
            filename_prefix="no-saved-fresh-1",
        )
        nosaved = {
            "savedMilestone": "n/a",
            "currentSeconds": nosaved_sample.get("lastCurrentReadySeconds"),
            "currentUnderFive": nosaved_sample.get("currentUnderFive"),
            "error": nosaved_sample.get("error"),
            "note": "no saved result is N/A, not a pass",
        }
        summary = summarize(samples, nosaved)
        summary["clockHonestyFailures"] = clock_failures
        summary["allSamples"] = [
            {
                "scenario": sample.get("scenario"),
                "mode": sample.get("mode"),
                "repeat": sample.get("repeat"),
                "savedSeconds": sample.get("lastSavedReadySeconds"),
                "currentSeconds": sample.get("lastCurrentReadySeconds"),
                "commitToNavigationSeconds": sample.get("commitToNavigationSeconds"),
                "httpConfirmToNavigationSeconds": sample.get("httpConfirmToNavigationSeconds"),
                "stages": sample.get("stages"),
                "error": sample.get("error") or sample.get("savedError"),
            }
            for sample in samples
        ]
        summary["negativeControls"] = "gating-checks.json"
        summary["stageLimit"] = {
            "savedGateSeconds": SAVED_GATE_S,
            "currentGateSeconds": CURRENT_GATE_S,
            "commitToNavigation": "diagnostic; HTTP confirm-to-navigation measured; source commit bracketed",
        }
        write_json(evidence / "summary.json", summary)
        write_json(evidence / "samples.json", samples)
        print(json.dumps(summary, indent=2))
        if clock_failures:
            return 2
        return 0 if summary["missCount"] == 0 else 2
    finally:
        if SESSION:
            subprocess.run(
                ["playwright-cli", f"-s={SESSION}", "close"],
                capture_output=True,
                text=True,
                check=False,
            )
        stack.stop()
        after = snapshot_listeners(evidence / "listeners-after.json")
        write_json(
            evidence / "listeners-compare.json",
            {
                "before": before,
                "after": after,
                "liveUnchanged": protected_listeners_unchanged(before, after),
            },
        )


if __name__ == "__main__":
    raise SystemExit(main())
