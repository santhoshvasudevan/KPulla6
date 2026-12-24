#!/usr/bin/env python3
"""Production-build signed-in synthetic measurement for saved linked ranges #171."""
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
CONTROL_RUN_ROOT = (
    Path("/Users/santhosh/Documents/Projects/Ganesha/KPulla6")
    / ".orchestration"
    / "runs"
    / "kpulla6-171"
)
PROTECTED_PORTS = (8000, 5173, 8002, 18176, 18177, 18270, 18271)
BACKEND_PORT = int(os.environ.get("KPULLA6_171_BACKEND_PORT", "18272"))
FRONTEND_PORT = int(os.environ.get("KPULLA6_171_FRONTEND_PORT", "18273"))
ORIGIN = f"http://127.0.0.1:{FRONTEND_PORT}"
BACKEND_ORIGIN = f"http://127.0.0.1:{BACKEND_PORT}"
HIT_USER = os.environ.get("KPULLA6_171_HIT_USER", "ready171hit")
NONE_USER = os.environ.get("KPULLA6_171_NONE_USER", "ready171none")
PASSWORD = os.environ.get("KPULLA6_171_PASSWORD", "Ready171-local-only")
PYTHON = BACKEND / ".venv" / "bin" / "python3"
TIMEOUT_MS = 20000
SAVED_GATE_S = 2.0
CURRENT_GATE_S = 5.0
SESSION = ""
MEASURED_TARGETS = ("1Y", "3Y", "5Y", "ALL")
CORRECTNESS_RANGES = ("7D", "30D", "YTD", "1Y", "3Y", "5Y", "ALL")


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


def score_sample(result: dict, *, require_saved: bool) -> dict:
    saved_ms = result.get("lastSavedReadyMs")
    current_ms = result.get("lastCurrentReadyMs")
    saved_s = None if saved_ms is None else saved_ms / 1000.0
    current_s = None if current_ms is None else current_ms / 1000.0
    scrolled = result.get("scrollY") not in (0, 0.0, None) and result.get("scrollY") != 0
    if result.get("scrollY") not in (0, 0.0):
        scrolled = True
    saved_ok = bool(
        require_saved
        and saved_s is not None
        and saved_s < SAVED_GATE_S
        and not result.get("error")
        and not scrolled
        and not (result.get("usedIndependentFallback") and saved_ms is None)
    )
    current_ok = bool(
        current_s is not None
        and current_s < CURRENT_GATE_S
        and not result.get("error")
        and not scrolled
    )
    return {
        "savedSeconds": saved_s,
        "currentSeconds": current_s,
        "savedMilestone": "n/a" if not require_saved else (saved_s if saved_s is not None else "miss"),
        "savedUnderTwo": saved_ok,
        "currentUnderFive": current_ok,
        "fallbackErasedMiss": bool(result.get("usedIndependentFallback") and saved_ok),
    }


def resolve_run_dir(evidence_dir: str | None, run_id: str | None = None) -> tuple[Path, Path, Path, str]:
    rid = run_id or new_run_id()
    if evidence_dir:
        evidence = Path(evidence_dir).expanduser().resolve()
        run_dir = evidence.parent if evidence.name == "evidence" else evidence
        if evidence.name != "evidence":
            evidence = run_dir / "evidence"
    else:
        run_dir = (CONTROL_RUN_ROOT / f"run-{rid}").resolve()
        evidence = run_dir / "evidence"
    logs = run_dir / "logs"
    if dir_is_populated(evidence) or dir_is_populated(logs):
        raise SystemExit(f"refusing populated output directory: {run_dir}")
    if BACKEND_PORT in PROTECTED_PORTS or FRONTEND_PORT in PROTECTED_PORTS:
        raise SystemExit("refusing live, preview, or #170 ports")
    if BACKEND_PORT == FRONTEND_PORT:
        raise SystemExit("refusing identical backend and frontend ports")
    if (WORKTREE / ".env").exists() or (BACKEND / ".env").exists():
        raise SystemExit("refusing checkout .env")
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
            raise SystemExit("refusing to start: #171 ports already in use")
        env = os.environ.copy()
        env["DJANGO_TEST_USE_SQLITE"] = "1"
        env["KPULLA6_SAVED_DASHBOARD_PAIR"] = "1"
        env["KPULLA6_171_EVIDENCE"] = str(self.evidence)
        env["KPULLA6_171_BACKEND_PORT"] = str(BACKEND_PORT)
        env["KPULLA6_171_FRONTEND_PORT"] = str(FRONTEND_PORT)
        env["KPULLA6_171_BACKEND_ORIGIN"] = BACKEND_ORIGIN
        env["KPULLA6_171_DIST"] = str(self.dist)
        env.pop("DATABASE_URL", None)
        env.pop("KPULLA6_DB_TARGET", None)
        self.logs.mkdir(parents=True, exist_ok=True)
        backend_log = (self.logs / "backend.log").open("w")
        self.backend = subprocess.Popen(
            [str(PYTHON), str(SCRIPTS / "saved_dashboard_linked_171_serve.py")],
            cwd=str(BACKEND),
            env=env,
            stdout=backend_log,
            stderr=subprocess.STDOUT,
        )
        wait_http(f"{BACKEND_ORIGIN}/api/v1/health", timeout_s=90)
        frontend_log = (self.logs / "frontend.log").open("w")
        self.frontend = subprocess.Popen(
            ["node", str(SCRIPTS / "saved_dashboard_linked_171_frontend.mjs")],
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
        "viewport": "1440x900",
    }
    write_json(evidence / "build.json", payload)
    return payload, dist


def login(evidence: Path, username: str) -> None:
    env = os.environ.copy()
    env["PLAYWRIGHT_MCP_VIEWPORT_SIZE"] = "1440x900"
    subprocess.run(["playwright-cli", f"-s={SESSION}", "close"], capture_output=True, text=True, check=False)
    subprocess.run(["playwright-cli", f"-s={SESSION}", "delete-data"], capture_output=True, text=True, check=False)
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
  await page.waitForSelector("#dashboard-performance[data-dashboard-ready='true']", {{ timeout: 20000 }});
  await page.waitForSelector("[data-testid='dashboard-metric-sheet-anchor'][data-dashboard-ready='true']", {{ timeout: 20000 }});
  const currency = await page.locator("#sidebar-display-currency").inputValue();
  const scope = await page.locator("#sidebar-portfolio-view").inputValue();
  return {{ currency, scope, path: new URL(page.url()).pathname, scrollY: await page.evaluate(() => window.scrollY) }};
}}
"""
    )
    result = parse_run_code(playwright(["run-code", f"--filename={login_js}"]))
    write_json(evidence / f"login-{username}.json", result)
    if result.get("currency") != "EUR" or result.get("scope") != "all" or result.get("scrollY") != 0:
        raise SystemExit(f"login context mismatch: {result}")


def run_observe(evidence: Path, spec: dict, stem: str) -> dict:
    template = (SCRIPTS / "saved_dashboard_linked_171_observe.js").read_text()
    sample_js = evidence / "samples" / f"{stem}.js"
    sample_js.parent.mkdir(parents=True, exist_ok=True)
    sample_js.write_text(template.replace("SPEC_PLACEHOLDER", json.dumps(spec)))
    return parse_run_code(playwright(["run-code", f"--filename={sample_js}"]))


def transition_plan() -> list[tuple[str, str]]:
    """Five real transitions to each measured target, including 1Y after another range."""
    plan = []
    current = "1Y"
    counts = {code: 0 for code in MEASURED_TARGETS}
    order = []
    while any(counts[code] < 5 for code in MEASURED_TARGETS):
        for target in ("3Y", "1Y", "5Y", "1Y", "ALL", "1Y"):
            if counts[target] >= 5:
                continue
            if target == current:
                continue
            order.append((current, target))
            counts[target] += 1
            current = target
            if all(counts[code] >= 5 for code in MEASURED_TARGETS):
                break
    return order


def self_check() -> int:
    plan = transition_plan()
    counts = {code: 0 for code in MEASURED_TARGETS}
    previous = "1Y"
    for frm, target in plan:
        if frm != previous or frm == target:
            print("transition plan is not a real range change")
            return 1
        counts[target] += 1
        previous = target
    if any(counts[code] != 5 for code in MEASURED_TARGETS):
        print(f"transition counts {counts}")
        return 1
    if BACKEND_PORT in PROTECTED_PORTS or FRONTEND_PORT != 18273:
        print("port contract failed")
        return 1
    print(json.dumps({"transitions": len(plan), "counts": counts, "ports": [BACKEND_PORT, FRONTEND_PORT]}))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--self-check", action="store_true")
    parser.add_argument("--evidence-dir")
    parser.add_argument("--run-id")
    args = parser.parse_args()
    if args.self_check:
        return self_check()

    global SESSION
    run_dir, evidence, logs, rid = resolve_run_dir(args.evidence_dir, args.run_id)
    evidence.mkdir(parents=True, exist_ok=True)
    logs.mkdir(parents=True, exist_ok=True)
    SESSION = f"kpulla6-171-{rid}"
    build, dist = build_frontend(evidence, logs)
    stack = Stack(evidence, logs, dist)
    samples = []
    correctness = []
    request_counts = []
    try:
        stack.start()
        login(evidence, HIT_USER)
        precondition_requests = None
        for index, (frm, target) in enumerate(transition_plan(), start=1):
            spec = {
                "origin": ORIGIN,
                "target": target,
                "fromRange": frm,
                "sample": index,
                "timeoutMs": TIMEOUT_MS,
                "pollMs": 25,
                "requireSaved": True,
            }
            result = run_observe(evidence, spec, f"transition-{index}-{frm}-to-{target}")
            scored = score_sample(result, require_saved=True)
            record = {
                "index": index,
                "from": frm,
                "to": target,
                "result": result,
                "score": scored,
            }
            samples.append(record)
            request_counts.append(
                {
                    "index": index,
                    "to": target,
                    "request_count": len(result.get("requests") or []),
                    "paths": [row.get("path") for row in (result.get("requests") or [])],
                }
            )
            write_json(evidence / "samples" / f"transition-{index}.json", record)

        for range_code in CORRECTNESS_RANGES:
            spec = {
                "origin": ORIGIN,
                "target": range_code,
                "sample": range_code,
                "timeoutMs": TIMEOUT_MS,
                "pollMs": 25,
                "requireSaved": True,
            }
            result = run_observe(evidence, spec, f"correctness-{range_code}")
            correctness.append(
                {
                    "range": range_code,
                    "selectedRange": result.get("selectedRange"),
                    "metricTitle": result.get("metricTitle"),
                    "chart": result.get("chart"),
                    "metric": result.get("metric"),
                    "scrollY": result.get("scrollY"),
                    "error": result.get("error"),
                    "saved": result.get("lastSavedReadyMs") is not None,
                }
            )

        login(evidence, NONE_USER)
        no_saved = run_observe(
            evidence,
            {
                "origin": ORIGIN,
                "target": "3Y",
                "sample": "no-saved",
                "timeoutMs": TIMEOUT_MS,
                "pollMs": 25,
                "requireSaved": False,
            },
            "no-saved-3Y",
        )
        no_saved_score = score_sample(no_saved, require_saved=False)
    finally:
        stack.stop()
        subprocess.run(["playwright-cli", f"-s={SESSION}", "close"], capture_output=True, text=True, check=False)

    misses = [
        sample
        for sample in samples
        if not sample["score"]["savedUnderTwo"] or not sample["score"]["currentUnderFive"]
    ]
    correctness_fail = [
        row
        for row in correctness
        if row.get("selectedRange") != row.get("range") or not row.get("saved") or row.get("scrollY") != 0
    ]
    summary = {
        "task": "kpulla6-171",
        "run_id": rid,
        "ports": {"backend": BACKEND_PORT, "frontend": FRONTEND_PORT},
        "viewport": "1440x900",
        "clock": "inert-page performance.now from range click",
        "gates": {"saved_s": SAVED_GATE_S, "current_s": CURRENT_GATE_S},
        "build": {"dist_hashes": build.get("dist_hashes"), "flag": "VITE_SAVED_DASHBOARD_PAIR=1"},
        "samples": samples,
        "correctness": correctness,
        "request_counts_excluding_preconditioning": request_counts,
        "no_saved": {"result": no_saved, "score": no_saved_score, "savedMilestone": "n/a"},
        "misses": [
            {
                "index": sample["index"],
                "from": sample["from"],
                "to": sample["to"],
                "score": sample["score"],
                "error": sample["result"].get("error"),
            }
            for sample in misses
        ],
        "correctness_failures": correctness_fail,
        "protected_ports_untouched": {
            str(port): listener_pid(port) for port in (8000, 5173, 8002, 18176, 18177)
        },
    }
    write_json(evidence / "summary.json", summary)
    write_json(run_dir / "summary.json", summary)
    print(json.dumps({"misses": len(misses), "correctness_failures": len(correctness_fail), "samples": len(samples)}))
    if misses or correctness_fail:
        return 1
    if no_saved.get("lastSavedReadyMs") is not None:
        print("no-saved user produced a saved milestone")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
