#!/usr/bin/env python3
"""Headless regression runner for the Godot 4.3 project (Issue #28).

One command imports the project, loads the main scene headless, and checks
the markers declared in tests/headless/cases.json:

    python3 tools/headless_regression/run_headless_regression.py

Exit codes: 0 = every case passed, 1 = at least one case failed,
2 = setup error (for example no Godot binary found). Per-case results are
printed as [PASS]/[FAIL] lines and the raw Godot logs are written to
build/headless-regression/ (gitignored) for QA evidence.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CASES = ROOT / "tests" / "headless" / "cases.json"
DEFAULT_LOG_DIR = ROOT / "build" / "headless-regression"


def find_godot(explicit: str | None) -> str | None:
    if explicit:
        return explicit
    env_bin = os.environ.get("GODOT_BIN")
    if env_bin:
        return env_bin
    for name in ("godot", "godot4", "Godot"):
        found = shutil.which(name)
        if found:
            return found
    return None


def run_step(label: str, cmd: list[str], cwd: Path, timeout: int) -> tuple[int, str]:
    print(f"[RUN] {label}: {' '.join(cmd)}", flush=True)
    try:
        proc = subprocess.run(
            cmd,
            cwd=cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            timeout=timeout,
            check=False,
        )
        return proc.returncode, proc.stdout or ""
    except subprocess.TimeoutExpired as exc:
        output = exc.stdout.decode(errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        return 124, output + f"\n[HEADLESS_REGRESSION] timeout after {timeout}s in step: {label}\n"
    except OSError as exc:
        return 127, f"[HEADLESS_REGRESSION] could not start step {label}: {exc}\n"


def maybe_unpack_assets(root: Path, skip: bool, timeout: int) -> tuple[bool, str]:
    """Extract packed assets only when no PNG assets are present yet.

    Fresh CI checkouts ship assets as assets.tar.gz.b64 (see
    tools/unpack_assets.py); a developer tree that already has the PNGs is
    left untouched. Use --skip-unpack to disable this entirely.
    """
    if skip:
        return True, "skipped via --skip-unpack"
    archive = root / "assets.tar.gz.b64"
    unpacker = root / "tools" / "unpack_assets.py"
    if not archive.is_file() or not unpacker.is_file():
        return True, "no packed asset archive found"
    has_png = any(
        "build" not in path.parts and ".godot" not in path.parts
        for path in root.rglob("*.png")
    )
    if has_png:
        return True, "PNG assets already present"
    code, output = run_step(
        "unpack-assets", [sys.executable, str(unpacker)], root, timeout
    )
    print(output, end="" if output.endswith("\n") else "\n")
    return code == 0, f"unpack_assets.py exit={code}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--godot", help="Path to the Godot 4.3 binary (default: $GODOT_BIN or PATH)")
    parser.add_argument("--project", type=Path, default=ROOT, help="Project root (default: repo root)")
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES, help="Cases JSON file")
    parser.add_argument("--log-dir", type=Path, default=DEFAULT_LOG_DIR, help="Where raw logs are written")
    parser.add_argument("--timeout", type=int, default=180, help="Per-step timeout in seconds")
    parser.add_argument("--quit-after", type=int, default=None, help="Frames before quitting (default: cases.json)")
    parser.add_argument("--skip-import", action="store_true", help="Skip the --import step")
    parser.add_argument("--skip-unpack", action="store_true", help="Do not extract assets.tar.gz.b64")
    args = parser.parse_args()

    root = args.project.resolve()
    try:
        cases = json.loads(args.cases.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[FAIL] load_cases: cannot read {args.cases}: {exc}")
        print("[HEADLESS_REGRESSION] FAIL setup")
        return 2

    godot = find_godot(args.godot)
    if not godot:
        print("[FAIL] godot_binary_found: pass --godot <path>, set GODOT_BIN, or put godot on PATH")
        print("[HEADLESS_REGRESSION] FAIL setup")
        return 2
    print(f"[INFO] godot={godot} project={root} cases={args.cases}")

    args.log_dir.mkdir(parents=True, exist_ok=True)
    results: list[tuple[str, bool, str]] = []

    unpack_ok, unpack_detail = maybe_unpack_assets(root, args.skip_unpack, args.timeout)
    results.append(("assets_available", unpack_ok, unpack_detail))

    import_log = ""
    if args.skip_import:
        results.append(("project_import", True, "skipped via --skip-import"))
    else:
        import_code, import_log = run_step(
            "import", [godot, "--headless", "--path", str(root), "--import"], root, args.timeout
        )
        (args.log_dir / "import.log").write_text(import_log, encoding="utf-8")
        results.append(("project_import", import_code == 0, f"exit={import_code}"))

    quit_after = args.quit_after or int(cases.get("quit_after_frames", 10))
    run_code, run_log = run_step(
        "run-main-scene",
        [godot, "--headless", "--path", str(root), "--quit-after", str(quit_after)],
        root,
        args.timeout,
    )
    (args.log_dir / "run.log").write_text(run_log, encoding="utf-8")
    print(run_log, end="" if run_log.endswith("\n") else "\n")
    results.append(("main_scene_exit_code", run_code == 0, f"exit={run_code}"))

    for case in cases.get("required_patterns", []):
        pattern = case["pattern"]
        found = re.search(pattern, run_log) is not None
        results.append((case["id"], found, case.get("description", pattern)))
    for case in cases.get("forbidden_patterns", []):
        pattern = case["pattern"]
        absent = re.search(pattern, run_log) is None
        results.append((case["id"], absent, case.get("description", pattern)))

    passed = 0
    summary_lines = []
    for case_id, ok, detail in results:
        status = "PASS" if ok else "FAIL"
        passed += int(ok)
        line = f"[{status}] {case_id}: {detail}"
        summary_lines.append(line)
        print(line)
    total = len(results)
    verdict = "PASS" if passed == total else "FAIL"
    summary = f"[HEADLESS_REGRESSION] {verdict} {passed}/{total} cases"
    print(summary)
    (args.log_dir / "summary.txt").write_text(
        "\n".join(summary_lines + [summary]) + "\n", encoding="utf-8"
    )
    return 0 if verdict == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
