import pathlib
import subprocess
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
RUNNER = ROOT / "scripts" / "run-tests.py"
FIXTURE_DIR = ROOT / "scripts" / "tests" / "fixtures" / "run_tests_fixture"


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
