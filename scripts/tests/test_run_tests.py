import importlib.util
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
RUNNER = ROOT / "scripts" / "run-tests.py"
FIXTURE_DIR = ROOT / "scripts" / "tests" / "fixtures" / "run_tests_fixture"


def _load_runner_module():
    spec = importlib.util.spec_from_file_location("run_tests_mod", str(RUNNER))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class RunTestsRunnerTests(unittest.TestCase):
    def _run_runner(self, *extra_args):
        return subprocess.run(
            [sys.executable, str(RUNNER), "-s", str(FIXTURE_DIR), "-j", "2", *extra_args],
            cwd=str(ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )

    def test_passing_fixture_matches_discovered_count(self):
        loader = unittest.TestLoader()
        discovered = loader.discover(str(FIXTURE_DIR), pattern="sample_pass.py").countTestCases()
        self.assertEqual(discovered, 3)

        proc = self._run_runner("-p", "sample_pass.py")
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertIn("Discovered: 3 | Executed: 3 | Failures: 0 | Errors: 0 | Skips: 1", proc.stdout)
        self.assertIn("5 slowest units:", proc.stdout)

    def test_failing_fixture_exits_nonzero_and_prints_output(self):
        proc = self._run_runner("-p", "sample_fail.py")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("Discovered: 2 | Executed: 2 | Failures: 1 | Errors: 0 | Skips: 0", proc.stdout)
        self.assertIn("=== FAILING UNITS ===", proc.stdout)
        self.assertIn("MARKER_FAIL_STDOUT_DETAIL", proc.stdout)
        self.assertIn("MARKER_FAIL_ASSERTION", proc.stdout)

    def test_timeout_counts_as_failure(self):
        proc = self._run_runner("-p", "timeout_case.py", "--timeout", "1")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("[TIMEOUT after 1s]", proc.stdout)
        self.assertIn("Errors: 1", proc.stdout)

    def test_import_error_reports_original_traceback(self):
        proc = self._run_runner("-p", "broken_import.py")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("Discovered: 1 | Executed: 1 | Failures: 0 | Errors: 1", proc.stdout)
        self.assertIn("nonexistent_module_for_test_runner", proc.stdout)
        self.assertNotIn("has no attribute 'broken_import'", proc.stdout)

    def test_slow_chunked_classes_scheduled_first_and_class_name_parsed(self):
        mod = _load_runner_module()
        self.assertEqual(mod.unit_class_name("test_task.WorkerSwitchTests[1]"), "test_task.WorkerSwitchTests")
        self.assertEqual(mod.unit_class_name("test_task.StartTests.test_one"), "test_task.StartTests")
        self.assertEqual(mod.unit_class_name("test_task.AdapterTests"), "test_task.AdapterTests")

        _, units, failed = mod.discover_units(
            str(FIXTURE_DIR),
            pattern="sample_*.py",
            slow_chunk_sizes={"sample_pass.AlphaTests": 1, "sample_fail.FailingTests": 1},
        )
        self.assertEqual(failed, [])
        unit_names = [name for name, _ in units]
        # All 4 slow single-test units must appear before the unchunked BetaTests unit.
        self.assertEqual(unit_names[-1], "sample_pass.BetaTests")
        self.assertEqual(len(unit_names), 5)

    def test_only_selects_named_classes_and_isolates_env(self):
        proc_alpha = self._run_runner("-p", "sample_pass.py", "--only", "sample_pass.AlphaTests")
        self.assertEqual(proc_alpha.returncode, 0, proc_alpha.stdout)
        self.assertIn("Discovered: 2 | Executed: 2 | Failures: 0 | Errors: 0 | Skips: 1", proc_alpha.stdout)

        proc_beta = self._run_runner("-p", "sample_pass.py", "--only", "sample_pass.BetaTests")
        self.assertEqual(proc_beta.returncode, 0, proc_beta.stdout)
        self.assertIn("Discovered: 1 | Executed: 1 | Failures: 0 | Errors: 0 | Skips: 0", proc_beta.stdout)

    def test_only_unknown_class_fails_nonzero(self):
        proc = self._run_runner("-p", "sample_pass.py", "--only", "sample_pass.DoesNotExist")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("sample_pass.DoesNotExist", proc.stdout)

    def test_only_preserves_timing_lane_and_registers_coordinator_lifecycle(self):
        import concurrent.futures
        from unittest import mock

        mod = _load_runner_module()
        self.assertIn("test_task.CoordinatorLifecycleTests", mod.TIMING_SENSITIVE_CLASSES)

        _, units, failed = mod.discover_units(str(FIXTURE_DIR), pattern="sample_pass.py")
        self.assertEqual(failed, [])
        filtered = [
            (n, t) for n, t in units
            if mod.unit_class_name(n) in ("sample_pass.AlphaTests", "sample_pass.BetaTests")
        ]
        self.assertEqual(len(filtered), 2)

        pool_max_workers = []
        real_executor = concurrent.futures.ThreadPoolExecutor

        def tracking_executor(*args, **kwargs):
            pool_max_workers.append(kwargs.get("max_workers"))
            return real_executor(*args, **kwargs)

        orig_timing = set(mod.TIMING_SENSITIVE_CLASSES)
        try:
            mod.TIMING_SENSITIVE_CLASSES.add("sample_pass.BetaTests")
            with mock.patch.object(mod.concurrent.futures, "ThreadPoolExecutor", side_effect=tracking_executor):
                results = mod._execute_units(str(RUNNER), str(FIXTURE_DIR), filtered, jobs=4, timeout_sec=30)
        finally:
            mod.TIMING_SENSITIVE_CLASSES.clear()
            mod.TIMING_SENSITIVE_CLASSES.update(orig_timing)

        self.assertEqual([1, 2], pool_max_workers)
        self.assertEqual(len(results), 2)
        self.assertTrue(all(r["passed"] for r in results), results)

    def test_only_reports_import_error_when_discovery_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            broken = pathlib.Path(tmp) / "test_broken.py"
            broken.write_text("raise RuntimeError('boom on import')\n")
            proc = subprocess.run(
                [sys.executable, str(RUNNER), "-s", tmp, "-p", "test_broken.py", "--only", "test_broken.BrokenTests"],
                capture_output=True,
                text=True,
            )
        self.assertNotEqual(proc.returncode, 0)
        combined = proc.stdout + proc.stderr
        self.assertIn("test_broken.BrokenTests", combined)
        self.assertIn("boom on import", combined)
