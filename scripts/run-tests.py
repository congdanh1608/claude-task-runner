#!/usr/bin/env python3
"""Stdlib-only parallel unittest runner with per-unit environment isolation."""

import argparse
import concurrent.futures
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from typing import Dict, List, Optional, Tuple

RESULT_MARKER = "__RUN_TESTS_RESULT__:"

# Classes known to be slow (> ~10s) are split into smaller chunks so no single
# unit dominates the parallel schedule.
SLOW_CLASS_CHUNK_SIZES: Dict[str, int] = {
    "test_task.StartTests": 1,
    "test_task.WorkerSwitchTests": 5,
    "test_task.PerchWorkerTests": 5,
    "test_task.ResolveTests": 3,
    "test_skill_updates.SkillUpdatesTests": 6,
}


def _iter_test_cases(suite: unittest.TestSuite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from _iter_test_cases(item)
        else:
            yield item


def discover_units(
    start_dir: str,
    pattern: str,
    top_level_dir: Optional[str] = None,
) -> Tuple[int, List[Tuple[str, List[str]]]]:
    """Discover tests via unittest and group them into parallelizable units."""
    abs_start = os.path.abspath(start_dir)
    abs_top = os.path.abspath(top_level_dir) if top_level_dir else abs_start

    added_path = False
    if abs_top not in sys.path:
        sys.path.insert(0, abs_top)
        added_path = True
    try:
        loader = unittest.TestLoader()
        suite = loader.discover(abs_start, pattern=pattern, top_level_dir=abs_top)
    finally:
        if added_path and sys.path and sys.path[0] == abs_top:
            sys.path.pop(0)

    discovered_count = suite.countTestCases()
    grouped: Dict[str, List[str]] = {}
    for case in _iter_test_cases(suite):
        cls_key = "{}.{}".format(case.__class__.__module__, case.__class__.__qualname__)
        grouped.setdefault(cls_key, []).append(case.id())

    units: List[Tuple[str, List[str]]] = []
    for cls_key in sorted(grouped):
        test_ids = grouped[cls_key]
        chunk_size = SLOW_CLASS_CHUNK_SIZES.get(cls_key)
        if chunk_size is None or len(test_ids) <= chunk_size:
            units.append((cls_key, test_ids))
        elif chunk_size == 1:
            for tid in test_ids:
                method_name = tid.rsplit(".", 1)[-1]
                units.append(("{}.{}".format(cls_key, method_name), [tid]))
        else:
            for idx in range(0, len(test_ids), chunk_size):
                chunk = test_ids[idx : idx + chunk_size]
                units.append(("{}[{}]".format(cls_key, idx // chunk_size + 1), chunk))

    # Schedule split/slow units first so long tails start immediately.
    units.sort(key=lambda u: (0 if u[0].split("[")[0].rsplit(".", 1)[0] in SLOW_CLASS_CHUNK_SIZES
                              or u[0].rsplit(".", 1)[0] in SLOW_CLASS_CHUNK_SIZES else 1,
                              -len(u[1]), u[0]))
    return discovered_count, units


def _run_worker(start_dir: str, top_level_dir: str, test_ids: List[str]) -> int:
    """Worker entrypoint executed inside an isolated subprocess."""
    if top_level_dir not in sys.path:
        sys.path.insert(0, top_level_dir)
    loader = unittest.TestLoader()
    suite = loader.loadTestsFromNames(test_ids)
    runner = unittest.TextTestRunner(stream=sys.stderr, verbosity=1)
    result = runner.run(suite)
    payload = {
        "run": result.testsRun,
        "failures": len(result.failures),
        "errors": len(result.errors),
        "skipped": len(result.skipped),
        "expectedFailures": len(result.expectedFailures),
        "unexpectedSuccesses": len(result.unexpectedSuccesses),
        "successful": result.wasSuccessful(),
    }
    sys.stdout.write("\n" + RESULT_MARKER + json.dumps(payload) + "\n")
    sys.stdout.flush()
    return 0 if result.wasSuccessful() else 1


def _run_unit(
    script_path: str,
    abs_start: str,
    abs_top: str,
    unit_name: str,
    test_ids: List[str],
    sandbox_root: str,
    unit_index: int,
    timeout_sec: int,
) -> Dict[str, object]:
    unit_dir = os.path.join(sandbox_root, "u{:04d}".format(unit_index))
    tmp_dir = os.path.join(unit_dir, "tmp")
    home_dir = os.path.join(unit_dir, "home")
    os.makedirs(tmp_dir, exist_ok=True)
    os.makedirs(home_dir, exist_ok=True)

    env = os.environ.copy()
    env["TMPDIR"] = tmp_dir
    env["TEMP"] = tmp_dir
    env["TMP"] = tmp_dir
    env["HOME"] = home_dir

    cmd = [
        sys.executable,
        script_path,
        "--worker",
        "--start-dir",
        abs_start,
        "--top-level-dir",
        abs_top,
    ] + test_ids

    t0 = time.monotonic()
    timed_out = False
    try:
        proc = subprocess.run(
            cmd,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=timeout_sec,
        )
        returncode = proc.returncode
        raw_output = proc.stdout or ""
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        returncode = 124
        out = exc.stdout or ""
        if isinstance(out, bytes):
            out = out.decode("utf-8", errors="replace")
        raw_output = out + "\n[TIMEOUT after {}s]\n".format(timeout_sec)

    elapsed = time.monotonic() - t0
    parsed: Optional[Dict[str, object]] = None
    clean_lines: List[str] = []
    for line in raw_output.splitlines():
        if line.startswith(RESULT_MARKER):
            try:
                parsed = json.loads(line[len(RESULT_MARKER) :])
            except ValueError:
                pass
        else:
            clean_lines.append(line)
    clean_output = "\n".join(clean_lines).strip()

    if parsed is not None and not timed_out:
        tests_run = int(parsed.get("run", 0))
        failures = int(parsed.get("failures", 0))
        errors = int(parsed.get("errors", 0)) + int(parsed.get("unexpectedSuccesses", 0))
        skipped = int(parsed.get("skipped", 0))
        passed = returncode == 0 and bool(parsed.get("successful", False))
    else:
        tests_run = len(test_ids)
        failures = 0
        errors = len(test_ids)
        skipped = 0
        passed = False

    return {
        "name": unit_name,
        "expected_count": len(test_ids),
        "run": tests_run,
        "failures": failures,
        "errors": errors,
        "skipped": skipped,
        "passed": passed,
        "timed_out": timed_out,
        "returncode": returncode,
        "elapsed": elapsed,
        "output": clean_output,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Run unittest suite in parallel subprocesses.")
    parser.add_argument("-s", "--start-dir", default="scripts/tests", help="Test directory to discover")
    parser.add_argument("-p", "--pattern", default="test_*.py", help="Test file pattern")
    parser.add_argument("-t", "--top-level-dir", default=None, help="Top-level directory for imports")
    parser.add_argument("-j", "--jobs", type=int, default=os.cpu_count() or 1, help="Parallel worker count")
    parser.add_argument("--timeout", type=int, default=600, help="Per-unit timeout in seconds")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("worker_tests", nargs="*", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    abs_start = os.path.abspath(args.start_dir)
    abs_top = os.path.abspath(args.top_level_dir) if args.top_level_dir else abs_start

    if args.worker:
        return _run_worker(abs_start, abs_top, args.worker_tests)

    jobs = max(1, args.jobs)
    discovered_count, units = discover_units(abs_start, args.pattern, abs_top)
    print(
        "Discovered {} tests across {} units (workers={})".format(
            discovered_count, len(units), jobs
        ),
        flush=True,
    )

    if discovered_count == 0:
        print("Executed 0 tests (discovered 0 tests)")
        return 1

    wall_start = time.monotonic()
    script_path = os.path.abspath(__file__)
    results: List[Dict[str, object]] = []

    with tempfile.TemporaryDirectory(prefix="run-tests-") as sandbox_root:
        with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
            futures = [
                pool.submit(
                    _run_unit,
                    script_path,
                    abs_start,
                    abs_top,
                    unit_name,
                    test_ids,
                    sandbox_root,
                    idx,
                    args.timeout,
                )
                for idx, (unit_name, test_ids) in enumerate(units)
            ]
            for fut in concurrent.futures.as_completed(futures):
                results.append(fut.result())

    wall_elapsed = time.monotonic() - wall_start
    total_run = sum(int(r["run"]) for r in results)
    total_failures = sum(int(r["failures"]) for r in results)
    total_errors = sum(int(r["errors"]) for r in results)
    total_skipped = sum(int(r["skipped"]) for r in results)
    failed_units = [r for r in results if not r["passed"]]
    count_mismatch = total_run != discovered_count

    if failed_units:
        print("\n=== FAILING UNITS ===", flush=True)
        for r in sorted(failed_units, key=lambda x: str(x["name"])):
            print(
                "\n--- FAIL: {} (rc={}, {:.2f}s) ---".format(
                    r["name"], r["returncode"], float(r["elapsed"])
                ),
                flush=True,
            )
            if r["output"]:
                print(r["output"], flush=True)

    slowest = sorted(results, key=lambda r: float(r["elapsed"]), reverse=True)[:5]
    print("\n=== SUMMARY ===", flush=True)
    print(
        "Discovered: {} | Executed: {} | Failures: {} | Errors: {} | Skips: {} | Wall time: {:.2f}s".format(
            discovered_count,
            total_run,
            total_failures,
            total_errors,
            total_skipped,
            wall_elapsed,
        ),
        flush=True,
    )
    print("5 slowest units:", flush=True)
    for r in slowest:
        print("  {:.2f}s  {} ({} tests)".format(float(r["elapsed"]), r["name"], r["run"]), flush=True)

    if count_mismatch:
        print(
            "ERROR: Executed test count ({}) != discovered count ({})".format(
                total_run, discovered_count
            ),
            file=sys.stderr,
            flush=True,
        )
        return 1

    return 0 if not failed_units and total_failures == 0 and total_errors == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
