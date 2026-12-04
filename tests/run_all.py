#!/usr/bin/env python3
"""Run every offline test suite (tests/test_*.py). Each suite is a script that ends by printing "..._OK".

No network access is needed: all feeds are replaced by fixtures. The browser checks (some 25 suites: Python's
Playwright + Chromium, or Node's Playwright; a few run page code in Node alone) run only where those are installed and
are skipped otherwise — each suite then prints a "... skipped (no ...)" line and still ends with its _OK. Those suites
are counted and named at the end (1.155.10, outside audits, 12-04: B P1-16 — a skip passed in silence, so a run without
the browsers read all green); with REQUIRE_BROWSER=1 each of them fails the run (a machine meant to run every check).
Exit status is non-zero when any suite fails, so `python tests/run_all.py` can gate a Docker build.
"""
import os
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main() -> int:
    only = set(sys.argv[1:])
    suites = sorted(p for p in HERE.glob("test_*.py") if not only or p.stem.removeprefix("test_") in only)
    require = os.environ.get("REQUIRE_BROWSER", "").strip() == "1"
    failed, skipped = [], []
    for path in suites:
        started = time.monotonic()
        try:
            result = subprocess.run([sys.executable, str(path)], cwd=HERE.parent, capture_output=True, text=True,
                                    timeout=300, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
            stdout, output, code = result.stdout, result.stdout + result.stderr, result.returncode
        except subprocess.TimeoutExpired:
            stdout, output, code = "", "TIMEOUT after 300 s", -1
        lines = output.strip().splitlines()
        skips = browser_skips(stdout)
        ok = code == 0 and result_ok(stdout)
        if ok and skips:
            skipped.append(path.name)
        if ok and skips and require:
            ok = False
            failed.append((path.name, f"REQUIRE_BROWSER=1 but: {skips[0][:200]}" + (f" (+{len(skips) - 1} more)" if len(skips) > 1 else "")))
            print(f"FAIL {path.name} ({time.monotonic() - started:.1f}s)")
            print("\n".join("    " + line for line in skips[:5]))
            continue
        print(f"{'PASS' if ok else 'FAIL'} {path.name} ({time.monotonic() - started:.1f}s)" + (" [browser check skipped]" if ok and skips else ""))
        if not ok:
            failed.append((path.name, cause(lines)))
            print("\n".join("    " + line for line in lines[-25:]))
    print(f"\n{len(suites) - len(failed)}/{len(suites)} suites passed")
    if skipped:
        print(f"{len(skipped)} suites skipped their browser checks" + ("" if require else " (REQUIRE_BROWSER=1 fails on that)") + ": " + ", ".join(skipped))
    for name, why in failed:  # repeated at the very end: a build log's tail (all a screenshot shows) names what failed
        print(f"FAILED {name}: {why}")
    return 1 if failed or not suites else 0


# a suite's line saying its browser (or Node page-code) check did not run: "browser check skipped (no Node Playwright)",
# "page_script: node not found, script run skipped", "unit check skipped (no node)"
BROWSER_SKIP = re.compile(r"(?i)\bskipped\b.*\b(?:playwright|chromium|node)\b|\b(?:playwright|chromium|node)\b.*\bskipped\b")


def browser_skips(stdout: str) -> list[str]:
    """The lines of a suite's output that say a browser or page-code check was skipped."""
    return [line.strip() for line in stdout.splitlines() if BROWSER_SKIP.search(line)]


def cause(lines: list[str]) -> str:
    """Why a suite failed, in one line: its failing tests' names (unittest's FAIL: / ERROR: lines, three at most) and
    the last error line of its output."""
    tests = [line.split("(")[0].strip() for line in lines if line.startswith(("FAIL: ", "ERROR: "))][:3]
    error = next((line.strip() for line in reversed(lines) if line.strip().startswith(("AssertionError", "TIMEOUT"))
                  or line.strip().split(":")[0].endswith(("Error", "Exception"))), lines[-1].strip() if lines else "no output")
    return "; ".join(tests + [error[:300]])


def result_ok(stdout: str) -> bool:
    out = stdout.strip().splitlines()
    return bool(out) and out[-1].strip().endswith("_OK")


if __name__ == "__main__":
    sys.exit(main())
