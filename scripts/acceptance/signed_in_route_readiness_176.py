#!/usr/bin/env python3
"""Reproducible signed-in readiness benchmark for the six remaining #176 routes."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

WORKTREE = Path(__file__).resolve().parents[2]
BACKEND = WORKTREE / "backend"
FRONTEND = WORKTREE / "frontend"
SCRIPTS = Path(__file__).resolve().parent
LOCAL_RUN_ROOT = WORKTREE / ".orchestration" / "runs" / "signed-in-route-readiness-176"
PROTECTED_PORTS = (8000, 5173, 8002, 18176, 18177)
LIVE_PORTS = set(PROTECTED_PORTS)
BACKEND_PORT = int(os.environ.get("KPULLA6_176_BACKEND_PORT", "18196"))
FRONTEND_PORT = int(os.environ.get("KPULLA6_176_FRONTEND_PORT", "18197"))
ORIGIN = f"http://127.0.0.1:{FRONTEND_PORT}"
BACKEND_ORIGIN = f"http://127.0.0.1:{BACKEND_PORT}"
USERNAME = os.environ.get("KPULLA6_176_USERNAME", "ready176")
PASSWORD = os.environ.get("KPULLA6_176_PASSWORD", "Ready176-local-only")
PYTHON = BACKEND / ".venv" / "bin" / "python3"
TIMEOUT_MS = 20000
GATE_S = 5.0
DELAY_MS = 800
PROBE_AT_MS = 200

# Set once per process in main(); unique by default so reruns never reuse a session.
SESSION = ""

ROUTES = [
    {
        "route": "transactions",
        "path": "/transactions",
        "warmSource": "/settings",
    },
    {
        "route": "cash",
        "path": "/cash",
        "warmSource": "/transactions",
    },
    {
        "route": "fixed-deposits",
        "path": "/fixed-deposits",
        "warmSource": "/cash",
    },
    {
        "route": "settings",
        "path": "/settings",
        "warmSource": "/fixed-deposits",
    },
    {
        "route": "asset-detail",
        "path": "/assets/AAPL",
        "warmSource": "/assets",
    },
    {
        "route": "fd-detail",
        "path": None,
        "warmSource": "/fixed-deposits",
    },
]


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
        out = subprocess.check_output(
            ["ps", "-p", str(pid), "-o", "comm="],
            text=True,
        ).strip()
    except subprocess.CalledProcessError:
        return None
    return out or None


def listener_identity(port: int) -> dict:
    pid = listener_pid(port)
    return {
        "listening": pid is not None,
        "pid": pid,
        "command": listener_command(pid),
    }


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
        env_run = os.environ.get("KPULLA6_176_RUN_DIR")
        if env_run:
            run_dir = Path(env_run).expanduser().resolve()
        else:
            run_dir = (LOCAL_RUN_ROOT / f"run-{rid}").resolve()
        evidence = run_dir / "evidence"
    logs = run_dir / "logs"
    if dir_is_populated(evidence) or dir_is_populated(logs):
        raise SystemExit(f"refusing populated output directory: {run_dir}")
    if BACKEND_PORT in LIVE_PORTS or FRONTEND_PORT in LIVE_PORTS:
        raise SystemExit("refusing live or preview ports")
    if BACKEND_PORT == FRONTEND_PORT:
        raise SystemExit("refusing identical backend and frontend ports")
    return run_dir, evidence, logs, rid


class Stack:
    def __init__(self, evidence: Path, logs: Path):
        self.backend = None
        self.frontend = None
        self.evidence = evidence
        self.logs = logs

    def start(self):
        if listener_pid(BACKEND_PORT) or listener_pid(FRONTEND_PORT):
            raise SystemExit("refusing to start: #176 ports already in use")
        env = os.environ.copy()
        env["DJANGO_TEST_USE_SQLITE"] = "1"
        env["KPULLA6_176_EVIDENCE_DIR"] = str(self.evidence)
        env["KPULLA6_176_BACKEND_PORT"] = str(BACKEND_PORT)
        env["KPULLA6_176_FRONTEND_PORT"] = str(FRONTEND_PORT)
        env["KPULLA6_176_BACKEND_ORIGIN"] = BACKEND_ORIGIN
        env["KPULLA6_176_USERNAME"] = USERNAME
        env["KPULLA6_176_PASSWORD"] = PASSWORD
        env.pop("DATABASE_URL", None)
        env.pop("KPULLA6_DB_TARGET", None)
        env["KPULLA6_SAVED_DASHBOARD_PAIR"] = ""
        self.logs.mkdir(parents=True, exist_ok=True)
        backend_log = (self.logs / "backend.log").open("w")
        self.backend = subprocess.Popen(
            [str(PYTHON), str(SCRIPTS / "signed_in_route_readiness_176_serve.py")],
            cwd=str(BACKEND),
            env=env,
            stdout=backend_log,
            stderr=subprocess.STDOUT,
        )
        wait_http(f"{BACKEND_ORIGIN}/api/v1/health", timeout_s=60)
        frontend_log = (self.logs / "frontend.log").open("w")
        self.frontend = subprocess.Popen(
            ["node", str(SCRIPTS / "signed_in_route_readiness_176_frontend.mjs")],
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


def build_frontend(evidence: Path, logs: Path) -> dict:
    env = os.environ.copy()
    env.pop("VITE_SAVED_DASHBOARD_PAIR", None)
    env.pop("VITE_API_BASE_URL", None)
    env["VITE_SAVED_DASHBOARD_PAIR"] = ""
    log = logs / "frontend-build.log"
    logs.mkdir(parents=True, exist_ok=True)
    code = run_logged(
        ["npm", "run", "build"],
        cwd=str(FRONTEND),
        env=env,
        log_path=log,
        check=True,
    )
    dist = FRONTEND / "dist"
    assets = sorted((dist / "assets").glob("*")) if (dist / "assets").exists() else []
    hashes = {p.name: sha256_file(p) for p in [dist / "index.html", *assets] if p.is_file()}
    payload = {
        "exit_code": code,
        "saved_pair_client_flag": env.get("VITE_SAVED_DASHBOARD_PAIR", ""),
        "dist_hashes": hashes,
        "built_at": utc_now(),
    }
    write_json(evidence / "build.json", payload)
    return payload


def login(evidence: Path) -> None:
    env = os.environ.copy()
    env["PLAYWRIGHT_MCP_VIEWPORT_SIZE"] = "1440x900"
    subprocess.run(
        ["playwright-cli", f"-s={SESSION}", "close"],
        capture_output=True,
        text=True,
        check=False,
    )
    subprocess.check_call(
        [
            "playwright-cli",
            f"-s={SESSION}",
            "open",
            f"{ORIGIN}/login",
            "--persistent",
        ],
        env=env,
    )
    playwright(["resize", "1440", "900"])
    login_js = evidence / "login.js"
    login_js.write_text(
        f"""async (page) => {{
  await page.goto("{ORIGIN}/login", {{ waitUntil: "domcontentloaded", timeout: 20000 }});
  await page.fill("#login-identifier", {json.dumps(USERNAME)});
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
    write_json(evidence / "login.json", {k: result.get(k) for k in ("currency", "scope", "path")})
    if result.get("currency") != "EUR" or result.get("scope") != "all":
        raise SystemExit(f"login context mismatch: {result}")


def load_seed(evidence: Path) -> dict:
    return json.loads((evidence / "seed.json").read_text())


def sample_spec(route_spec: dict, mode: str, repeat: int, seed: dict, extra: dict | None = None) -> dict:
    path = route_spec["path"] or f"/fixed-deposits/{seed['fd_id']}"
    spec = {
        "origin": ORIGIN,
        "backendOrigin": BACKEND_ORIGIN,
        "route": route_spec["route"],
        "path": path,
        "mode": mode,
        "repeat": repeat,
        "timeoutMs": TIMEOUT_MS,
        "pollMs": 25,
        "warmSource": route_spec.get("warmSource"),
        "assetSymbol": seed["asset_symbol"],
        "fdId": seed["fd_id"],
        "fdAccount": seed["fd_account"],
        "fdInstitution": "Synthetic Bank",
    }
    if extra:
        spec.update(extra)
    return spec


def run_sample(
    route_spec: dict,
    mode: str,
    repeat: int,
    seed: dict,
    evidence: Path,
    extra: dict | None = None,
    filename_prefix: str | None = None,
) -> dict:
    spec = sample_spec(route_spec, mode, repeat, seed, extra)
    template = (SCRIPTS / "signed_in_route_readiness_176_observe.js").read_text()
    stem = filename_prefix or f"{route_spec['route']}-{mode}-{repeat}"
    sample_js = evidence / "samples" / f"{stem}.js"
    sample_js.parent.mkdir(parents=True, exist_ok=True)
    sample_js.write_text(template.replace("SPEC_PLACEHOLDER", json.dumps(spec)))
    raw = playwright(["run-code", f"--filename={sample_js}"])
    result = parse_run_code(raw)
    seconds = None
    if result.get("lastDefaultReadyMs") is not None:
        seconds = result["lastDefaultReadyMs"] / 1000.0
    record = {
        "route": route_spec["route"],
        "mode": mode,
        "repeat": repeat,
        "path": spec["path"],
        "error": result.get("error"),
        "errorMessage": result.get("errorMessage"),
        "lastDefaultReadyMs": result.get("lastDefaultReadyMs"),
        "lastDefaultReadySeconds": seconds,
        "underFiveSeconds": bool(seconds is not None and seconds < GATE_S and not result.get("error")),
        "clock": result.get("clock"),
        "pollMs": result.get("pollMs"),
        "clockOverheadMs": result.get("clockOverheadMs"),
        "readiness": result.get("readiness"),
        "sections": result.get("sections"),
        "reads": result.get("reads"),
        "early": result.get("early"),
        "context": result.get("context"),
        "requests": result.get("requests"),
        "failedRequests": result.get("failedRequests"),
        "invalidScoped": result.get("invalidScoped"),
    }
    write_json(evidence / "samples" / f"{stem}.json", record)
    return record


def run_gating_checks(seed: dict, evidence: Path) -> dict:
    delay = run_sample(
        ROUTES[0],
        "fresh",
        0,
        seed,
        evidence,
        extra={
            "delayApi": "/portfolio/reconciliation-report",
            "delayMs": DELAY_MS,
            "probeAtMs": PROBE_AT_MS,
        },
        filename_prefix="check-delay-coverage",
    )
    failed = run_sample(
        ROUTES[0],
        "fresh",
        0,
        seed,
        evidence,
        extra={"failApi": "/portfolio/reconciliation-report"},
        filename_prefix="check-fail-coverage",
    )
    pending_fail = run_sample(
        ROUTES[2],
        "fresh",
        0,
        seed,
        evidence,
        extra={"failApi": "/fixed-deposit-pending-payouts"},
        filename_prefix="check-fail-fd-pending",
    )
    checks = {
        "passthrough": "All requests continue except the deliberate injected delay or 500.",
        "delay": {
            "api": "/portfolio/reconciliation-report",
            "delayMs": DELAY_MS,
            "probeAtMs": PROBE_AT_MS,
            "earlyReady": (delay.get("early") or {}).get("ready"),
            "earlyCoverage": ((delay.get("early") or {}).get("sections") or {}).get("coverage"),
            "lastDefaultReadyMs": delay.get("lastDefaultReadyMs"),
            "error": delay.get("error"),
            "passed": bool(
                delay.get("early")
                and delay["early"].get("ready") is False
                and delay["early"].get("sections", {}).get("coverage") is False
                and delay.get("error") is None
                and delay.get("lastDefaultReadyMs") is not None
                and delay["lastDefaultReadyMs"] >= DELAY_MS
            ),
        },
        "failCoverage": {
            "api": "/portfolio/reconciliation-report",
            "error": failed.get("error"),
            "lastDefaultReadyMs": failed.get("lastDefaultReadyMs"),
            "passed": bool(failed.get("error") or not failed.get("underFiveSeconds")),
        },
        "failFdPending": {
            "api": "/fixed-deposit-pending-payouts",
            "error": pending_fail.get("error"),
            "lastDefaultReadyMs": pending_fail.get("lastDefaultReadyMs"),
            "passed": bool(pending_fail.get("error") or not pending_fail.get("underFiveSeconds")),
        },
    }
    checks["passed"] = bool(
        checks["delay"]["passed"] and checks["failCoverage"]["passed"] and checks["failFdPending"]["passed"]
    )
    write_json(evidence / "gating-checks.json", checks)
    if not checks["passed"]:
        raise SystemExit(f"gating checks failed: {json.dumps(checks)}")
    return checks


def summarize(samples: list[dict]) -> dict:
    by_key = {}
    misses = []
    for sample in samples:
        key = f"{sample['route']}:{sample['mode']}"
        by_key.setdefault(key, []).append(sample)
        if sample.get("error") or not sample.get("underFiveSeconds"):
            misses.append(
                {
                    "route": sample["route"],
                    "mode": sample["mode"],
                    "repeat": sample["repeat"],
                    "seconds": sample.get("lastDefaultReadySeconds"),
                    "error": sample.get("error"),
                }
            )
    routes = {}
    for key, rows in by_key.items():
        values = [
            row["lastDefaultReadySeconds"]
            for row in rows
            if row.get("lastDefaultReadySeconds") is not None and not row.get("error")
        ]
        routes[key] = {
            "n": len(rows),
            "ready": sum(1 for row in rows if row.get("underFiveSeconds")),
            "errors": sum(1 for row in rows if row.get("error")),
            "minSeconds": min(values) if values else None,
            "maxSeconds": max(values) if values else None,
            "samplesSeconds": [
                row.get("lastDefaultReadySeconds") for row in rows
            ],
        }
    ranked = sorted(
        misses,
        key=lambda row: (
            0 if row.get("error") else 1,
            -(row.get("seconds") or 0),
        ),
    )
    return {
        "gateSeconds": GATE_S,
        "sampleCount": len(samples),
        "missCount": len(misses),
        "clock": "inert same-session page performance.now; lastDefaultReadyMs is first full conjunction",
        "pollMs": 25,
        "routes": routes,
        "rankedMisses": ranked,
        "hosted": "Cologne/Ireland Direct unverified",
    }


def snapshot_listeners(path: Path) -> dict:
    protected = {str(port): listener_identity(port) for port in PROTECTED_PORTS}
    payload = {
        "captured_at": utc_now(),
        "protected_ports": list(PROTECTED_PORTS),
        "protected": protected,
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
        before_listening = bool((before_ports.get(key) or {}).get("listening"))
        after_listening = bool((after_ports.get(key) or {}).get("listening"))
        if before_listening != after_listening:
            return False
    return True


def run_self_check() -> int:
    """Portability checks without starting the synthetic stack."""
    rid = new_run_id()
    run_dir, evidence, logs, resolved_id = resolve_run_dir(None, run_id=rid)
    if resolved_id != rid:
        raise SystemExit("self-check: run id mismatch")
    if not str(run_dir).startswith(str(LOCAL_RUN_ROOT.resolve())):
        raise SystemExit(f"self-check: default run is not under {LOCAL_RUN_ROOT}")
    if evidence.exists() or logs.exists():
        raise SystemExit("self-check: default unique run should not exist yet")

    populated_run = Path("/tmp") / f"kpulla6-176-populated-{rid}"
    populated_evidence = populated_run / "evidence"
    populated_evidence.mkdir(parents=True, exist_ok=True)
    (populated_evidence / "marker.txt").write_text("occupied\n")
    try:
        resolve_run_dir(str(populated_evidence))
        raise SystemExit("self-check: populated evidence-dir was not refused")
    except SystemExit as exc:
        if "refusing populated output directory" not in str(exc):
            raise

    prior_env = os.environ.get("KPULLA6_176_PRIOR_EVIDENCE")
    prior = Path(prior_env).expanduser().resolve() if prior_env else None
    if prior is None:
        prior = Path("/tmp") / f"kpulla6-176-orch-evidence-{rid}" / "evidence"
        prior.mkdir(parents=True, exist_ok=True)
        (prior / "summary.json").write_text("{}\n")
    if prior.exists() and dir_is_populated(prior):
        try:
            resolve_run_dir(str(prior))
            raise SystemExit("self-check: preexisting orchestration evidence was not refused")
        except SystemExit as exc:
            if "refusing populated output directory" not in str(exc):
                raise

    before = {
        "protected": {str(port): {"listening": True, "pid": 1, "command": "old"} for port in PROTECTED_PORTS}
    }
    after = {
        "protected": {str(port): {"listening": True, "pid": 2, "command": "new"} for port in PROTECTED_PORTS}
    }
    if not protected_listeners_unchanged(before, after):
        raise SystemExit("self-check: PID churn incorrectly treated as listener mismatch")
    after_missing = {
        "protected": {
            str(port): {"listening": port != PROTECTED_PORTS[0], "pid": None, "command": None}
            for port in PROTECTED_PORTS
        }
    }
    if protected_listeners_unchanged(before, after_missing):
        raise SystemExit("self-check: lost protected listener was not detected")

    print(
        json.dumps(
            {
                "selfCheck": True,
                "defaultRunRoot": str(LOCAL_RUN_ROOT),
                "sampleRunDir": str(run_dir),
                "populatedRefused": True,
                "pidChurnOk": True,
            },
            indent=2,
        )
    )
    return 0


def main() -> int:
    global SESSION
    parser = argparse.ArgumentParser()
    parser.add_argument("--skip-build", action="store_true")
    parser.add_argument("--sanity-only", action="store_true")
    parser.add_argument("--checks-only", action="store_true")
    parser.add_argument("--skip-checks", action="store_true")
    parser.add_argument("--self-check", action="store_true")
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument(
        "--evidence-dir",
        help=(
            "Independent empty evidence directory. Default writes a unique ignored run under "
            ".orchestration/runs/signed-in-route-readiness-176/run-<stamp>/evidence."
        ),
    )
    args = parser.parse_args()

    if args.self_check:
        return run_self_check()

    run_id = new_run_id()
    run_dir, evidence, logs, run_id = resolve_run_dir(args.evidence_dir, run_id=run_id)
    SESSION = os.environ.get("KPULLA6_176_SESSION") or f"signed-in-176-{run_id}"
    evidence.mkdir(parents=True, exist_ok=True)
    logs.mkdir(parents=True, exist_ok=True)
    if (WORKTREE / ".env").exists() or (FRONTEND / ".env").exists() or (BACKEND / ".env").exists():
        raise SystemExit("refusing: .env present")

    before = snapshot_listeners(evidence / "listeners-before.json")
    write_json(
        evidence / "run.json",
        {
            "run_id": run_id,
            "run_dir": str(run_dir),
            "evidence": str(evidence),
            "logs": str(logs),
            "session": SESSION,
            "created_at": utc_now(),
        },
    )

    if not args.skip_build:
        build_frontend(evidence, logs)

    source_hashes = {
        "HEAD": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=WORKTREE, text=True).strip(),
        "branch": subprocess.check_output(
            ["git", "branch", "--show-current"], cwd=WORKTREE, text=True
        ).strip(),
        "serve.py": sha256_file(SCRIPTS / "signed_in_route_readiness_176_serve.py"),
        "frontend.mjs": sha256_file(SCRIPTS / "signed_in_route_readiness_176_frontend.mjs"),
        "observe.js": sha256_file(SCRIPTS / "signed_in_route_readiness_176_observe.js"),
        "runner.py": sha256_file(SCRIPTS / "signed_in_route_readiness_176.py"),
    }
    write_json(evidence / "source.json", source_hashes)

    stack = Stack(evidence, logs)
    samples = []
    try:
        stack.start()
        login(evidence)
        seed = load_seed(evidence)
        write_json(
            evidence / "machine.json",
            {
                "python": sys.version.split()[0],
                "node": subprocess.check_output(["node", "-v"], text=True).strip(),
                "viewport": "1440x900",
                "browser": "playwright-cli chromium headless",
                "session": SESSION,
                "run_id": run_id,
                "origin": ORIGIN,
                "backend": BACKEND_ORIGIN,
                "database": "sqlite :memory:",
                "clock": "inert same-session browser page performance.now; elapsed from before fresh goto or warm click",
                "pollMs": 25,
                "timeoutMs": TIMEOUT_MS,
                "gateSeconds": GATE_S,
                "originAllowlist": [ORIGIN, BACKEND_ORIGIN],
                "default_run_root": str(LOCAL_RUN_ROOT),
            },
        )
        if not args.skip_checks:
            checks = run_gating_checks(seed, evidence)
            print(json.dumps({"gatingChecks": checks["passed"]}, indent=2), flush=True)
            if args.checks_only:
                return 0
        sanity = run_sample(ROUTES[0], "fresh", 0, seed, evidence)
        write_json(evidence / "sanity.json", sanity)
        if sanity.get("error") or sanity.get("lastDefaultReadySeconds") is None:
            raise SystemExit(f"sanity failed: {sanity.get('error')}")
        if args.sanity_only:
            print(json.dumps({"sanity": sanity["lastDefaultReadySeconds"]}, indent=2))
            return 0
        for route_spec in ROUTES:
            for mode in ("fresh", "warm"):
                for repeat in range(1, args.repeats + 1):
                    sample = run_sample(route_spec, mode, repeat, seed, evidence)
                    samples.append(sample)
                    print(
                        f"{sample['route']} {sample['mode']} #{sample['repeat']}: "
                        f"{sample.get('lastDefaultReadySeconds')} error={sample.get('error')}",
                        flush=True,
                    )
        summary = summarize(samples)
        write_json(evidence / "summary.json", summary)
        write_json(evidence / "samples.json", samples)
        print(json.dumps(summary, indent=2))
        return 0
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
                "compare_mode": "protected listening presence; PID churn is not a mismatch",
            },
        )


if __name__ == "__main__":
    raise SystemExit(main())
