#!/usr/bin/env python3
"""Production-build signed-in synthetic check for changed-date delivery #172."""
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
    / "kpulla6-172"
)
PROTECTED_PORTS = (8000, 5173, 8002, 18176, 18177, 18270, 18271, 18272, 18273)
BACKEND_PORT = int(os.environ.get("KPULLA6_172_BACKEND_PORT", "18274"))
FRONTEND_PORT = int(os.environ.get("KPULLA6_172_FRONTEND_PORT", "18275"))
ORIGIN = f"http://127.0.0.1:{FRONTEND_PORT}"
BACKEND_ORIGIN = f"http://127.0.0.1:{BACKEND_PORT}"
HIT_USER = os.environ.get("KPULLA6_172_HIT_USER", "ready172hit")
PASSWORD = os.environ.get("KPULLA6_172_PASSWORD", "Ready172-local-only")
PYTHON = BACKEND / ".venv" / "bin" / "python3"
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
        run_dir = (CONTROL_RUN_ROOT / f"run-{rid}").resolve()
        evidence = run_dir / "evidence"
    logs = run_dir / "logs"
    if dir_is_populated(evidence) or dir_is_populated(logs):
        raise SystemExit(f"refusing populated output directory: {run_dir}")
    if BACKEND_PORT in PROTECTED_PORTS or FRONTEND_PORT in PROTECTED_PORTS:
        raise SystemExit("refusing live, preview, or earlier saved-dashboard ports")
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
            raise SystemExit("refusing to start: #172 ports already in use")
        env = os.environ.copy()
        env["DJANGO_TEST_USE_SQLITE"] = "1"
        env["KPULLA6_SAVED_DASHBOARD_PAIR"] = "1"
        env["KPULLA6_172_EVIDENCE"] = str(self.evidence)
        env["KPULLA6_172_BACKEND_PORT"] = str(BACKEND_PORT)
        env["KPULLA6_172_FRONTEND_PORT"] = str(FRONTEND_PORT)
        env["KPULLA6_172_BACKEND_ORIGIN"] = BACKEND_ORIGIN
        env["KPULLA6_172_DIST"] = str(self.dist)
        env.pop("DATABASE_URL", None)
        env.pop("KPULLA6_DB_TARGET", None)
        self.logs.mkdir(parents=True, exist_ok=True)
        backend_log = (self.logs / "backend.log").open("w")
        self.backend = subprocess.Popen(
            [str(PYTHON), str(SCRIPTS / "saved_dashboard_patch_172_serve.py")],
            cwd=str(BACKEND),
            env=env,
            stdout=backend_log,
            stderr=subprocess.STDOUT,
        )
        wait_http(f"{BACKEND_ORIGIN}/api/v1/health", timeout_s=90)
        frontend_log = (self.logs / "frontend.log").open("w")
        self.frontend = subprocess.Popen(
            ["node", str(SCRIPTS / "saved_dashboard_patch_172_frontend.mjs")],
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
    template = (SCRIPTS / "saved_dashboard_patch_172_observe.js").read_text()
    sample_js = evidence / "samples" / f"{stem}.js"
    sample_js.parent.mkdir(parents=True, exist_ok=True)
    sample_js.write_text(template.replace("SPEC_PLACEHOLDER", json.dumps(spec)))
    result = parse_run_code(playwright(["run-code", f"--filename={sample_js}"]))
    write_json(evidence / "samples" / f"{stem}.json", result)
    return result


def commit_payload(seed: dict, *, day: str, quantity: str) -> dict:
    return {
        "portfolio_id": seed["portfolio_id"],
        "asset_symbol": "AAPL",
        "date": day,
        "type": "BUY",
        "quantity": quantity,
        "price_per_share": "100",
        "currency": "EUR",
        "fees": "0",
    }


def series_bytes(payload) -> int:
    return len(json.dumps(payload, sort_keys=True, separators=(",", ":")))


def _points(payload):
    if isinstance(payload, list):
        return payload, "list"
    if isinstance(payload, dict) and isinstance(payload.get("points"), list):
        return payload["points"], "points"
    return None, None


def replay_patch(base_payload, patch):
    points, shape = _points(base_payload)
    if points is None or not isinstance(patch, dict) or patch.get("kind") != "daily-dated":
        return None
    if shape != patch.get("shape"):
        return None
    by_date = {point["date"]: point for point in points}
    for operation in patch.get("operations") or []:
        day = operation.get("date")
        if operation.get("op") == "remove":
            by_date.pop(day, None)
            continue
        by_date[day] = operation.get("point")
    rebuilt = [by_date[day] for day in patch.get("dates") or []]
    if shape == "list":
        return rebuilt
    return {"points": rebuilt, "warnings": (patch.get("envelope") or {}).get("warnings")}


def summarize_probe(probe: dict, base_performance=None) -> dict:
    patch_body = ((probe.get("patchCheck") or {}).get("body") or {})
    full_body = ((probe.get("fullCheck") or {}).get("body") or {})
    independent = ((probe.get("independent") or {}).get("body"))
    delivery = patch_body.get("delivery")
    replay_equal = None
    if delivery == "patch":
        replayed = replay_patch(base_performance, patch_body.get("performance_patch"))
        replay_equal = replayed == independent == full_body.get("performance")
    elif delivery in {"full", "unchanged"}:
        replay_equal = patch_body.get("performance") == independent
    missing = ((probe.get("missing") or {}).get("body") or {})
    wrong = ((probe.get("wrongFormat") or {}).get("body") or {})
    return {
        "delivery": delivery,
        "fallback_reason": patch_body.get("fallback_reason"),
        "patch_check_bytes": (probe.get("patchCheck") or {}).get("bytes"),
        "full_check_bytes": (probe.get("fullCheck") or {}).get("bytes"),
        "pair_get_bytes": (probe.get("pair") or {}).get("bytes"),
        "series_bytes": series_bytes(independent),
        "patch_bytes": series_bytes(patch_body.get("performance_patch")) if patch_body.get("performance_patch") else None,
        "replay_equal": replay_equal,
        "missing_delivery": missing.get("delivery"),
        "missing_reason": missing.get("fallback_reason"),
        "missing_has_performance": missing.get("performance") is not None,
        "wrong_format_delivery": wrong.get("delivery"),
        "wrong_format_reason": wrong.get("fallback_reason"),
        "full_path_has_no_delivery": "delivery" not in full_body,
        "linked_delivery": ((patch_body.get("linked_range") or {}).get("delivery")),
    }


def self_check() -> int:
    if BACKEND_PORT != 18274 or FRONTEND_PORT != 18275:
        print("port contract failed")
        return 1
    if BACKEND_PORT in PROTECTED_PORTS or FRONTEND_PORT in PROTECTED_PORTS:
        print("protected port overlap")
        return 1
    source = Path(__file__).read_text()
    if "saved_dashboard_patch_172_serve.py" not in source:
        print("runner lost the disposable server")
        return 1
    print(json.dumps({"ports": [BACKEND_PORT, FRONTEND_PORT], "user": HIT_USER}))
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
    SESSION = f"kpulla6-172-{rid}"
    build, dist = build_frontend(evidence, logs)
    stack = Stack(evidence, logs, dist)
    summary = {"run_id": rid, "build": build, "failures": []}
    try:
        stack.start()
        seed = json.loads((evidence / "seed.json").read_text())
        login(evidence, HIT_USER)
        patch_obs = run_observe(
            evidence,
            {
                "origin": ORIGIN,
                "mode": "patch",
                "range": "1Y",
                "expectDelivery": "patch",
                "timeoutMs": 12000,
                "commitPayload": commit_payload(seed, day=seed["valuation_date"], quantity="1"),
            },
            "patch-1y",
        )
        summary["patch"] = patch_obs
        held_after_patch = int((patch_obs.get("after") or {}).get("version") or 0)
        probe_patch = run_observe(
            evidence,
            {
                "origin": ORIGIN,
                "mode": "probe",
                "range": "1Y",
                "probe": {
                    "heldVersion": max(held_after_patch - 1, 1),
                    "missingVersion": 0,
                    "range": "1Y",
                    "linkedRange": "3Y",
                },
            },
            "probe-after-patch",
        )
        summary["probe_after_patch"] = summarize_probe(
            probe_patch.get("probe") or {},
            (patch_obs.get("base") or {}).get("performance"),
        )

        full_obs = run_observe(
            evidence,
            {
                "origin": ORIGIN,
                "mode": "full",
                "range": "1Y",
                "expectDelivery": "changed",
                "timeoutMs": 12000,
                "commitPayload": commit_payload(seed, day=seed["backdate"], quantity="5"),
            },
            "full-or-patch-backdated",
        )
        summary["backdated"] = full_obs
        held_after_backdate = int((full_obs.get("after") or {}).get("version") or 0)
        probe_backdated = run_observe(
            evidence,
            {
                "origin": ORIGIN,
                "mode": "probe",
                "range": "1Y",
                "probe": {
                    "heldVersion": max(held_after_backdate - 1, 1),
                    "missingVersion": 1,
                    "range": "1Y",
                    "linkedRange": "3Y",
                },
            },
            "probe-after-backdated",
        )
        summary["probe_after_backdated"] = summarize_probe(
            probe_backdated.get("probe") or {},
            (full_obs.get("base") or {}).get("performance"),
        )

        linked_obs = run_observe(
            evidence,
            {
                "origin": ORIGIN,
                "mode": "linked",
                "range": "3Y",
                "expectDelivery": "changed",
                "timeoutMs": 12000,
                "commitPayload": commit_payload(seed, day=seed["valuation_date"], quantity="1"),
            },
            "linked-3y",
        )
        summary["linked"] = linked_obs

        failures = []
        patch_deliveries = {row.get("delivery") for row in patch_obs.get("checks") or []}
        if patch_obs.get("error") or "patch" not in patch_deliveries:
            failures.append("default 1Y browser path did not observe a patch delivery")
        if patch_obs.get("independentPerformanceReads"):
            failures.append("patch path issued an independent Value History read")
        if not summary["probe_after_patch"].get("replay_equal"):
            failures.append("patch replay did not match the full calculator payload")
        if summary["probe_after_backdated"].get("missing_delivery") != "full":
            failures.append("missing retained base did not fall back to the full payload")
        if summary["probe_after_backdated"].get("missing_reason") != "missing_retained":
            failures.append("missing retained base did not report missing_retained")
        if summary["probe_after_patch"].get("wrong_format_reason") != "wrong_format":
            failures.append("wrong payload format did not fall back")
        if not summary["probe_after_patch"].get("full_path_has_no_delivery"):
            failures.append("check without accept_patch changed the full path")
        backdated_deliveries = {row.get("delivery") for row in full_obs.get("checks") or []}
        if full_obs.get("error") or not ({"full", "patch"} & backdated_deliveries):
            failures.append("backdated browser path did not apply a full replacement or patch")
        if not summary["probe_after_backdated"].get("replay_equal"):
            failures.append("prepared-range or backdated replay did not match the calculator")
        if linked_obs.get("error"):
            failures.append("linked 3Y browser path did not apply the new version")
        if (linked_obs.get("after") or {}).get("scrollY") not in (0, 0.0):
            failures.append("linked 3Y observation scrolled the page")
        linked_deliveries = {row.get("linkedDelivery") for row in linked_obs.get("checks") or []}
        if "patch" not in linked_deliveries and "full" not in linked_deliveries:
            failures.append("linked 3Y check did not return a patch or full replacement")
        summary["failures"] = failures
        summary["protected_listeners"] = {
            str(port): listener_pid(port) for port in (8000, 5173, 8002)
        }
        write_json(evidence / "summary.json", summary)
        print(json.dumps({"run_id": rid, "failures": failures, "evidence": str(evidence)}))
        return 1 if failures else 0
    finally:
        stack.stop()
        subprocess.run(["playwright-cli", f"-s={SESSION}", "close"], capture_output=True, text=True, check=False)
        subprocess.run(["playwright-cli", f"-s={SESSION}", "delete-data"], capture_output=True, text=True, check=False)


if __name__ == "__main__":
    raise SystemExit(main())
