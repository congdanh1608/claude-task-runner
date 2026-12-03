import datetime
import fcntl
import importlib.util
import json
import os
import pathlib
import tempfile
import unittest

SCRIPT = pathlib.Path(__file__).resolve().parents[1]


def _load_task_tree():
    spec = importlib.util.spec_from_file_location("task_tree", str(SCRIPT / "task_tree.py"))
    if spec is None or spec.loader is None:
        raise ImportError("task_tree.py not found")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TreeSidecarAndBudgetTests(unittest.TestCase):
    def test_constants_exported(self):
        task_tree = _load_task_tree()
        self.assertEqual(4, task_tree.MAX_CONCURRENT_L2)
        self.assertEqual(12, task_tree.MAX_TREE_TURNS)
        self.assertEqual(20, task_tree.TREE_QUOTA_FLOOR_PCT)
        self.assertEqual(15, task_tree.TREE_QUOTA_BUDGET_PCT)

    def test_init_tree_writes_non_json_sidecar_atomically(self):
        task_tree = _load_task_tree()

        def fake_reader(provider):
            if provider == "gemini":
                return {
                    "5h": {"left": 85.0, "reset": False, "reset_at": 1700005000.0},
                    "weekly": {"left": 90.0, "reset": False, "reset_at": None},
                }
            if provider == "codex":
                return {
                    "5h": {"left": 70.0, "reset": False, "reset_at": 1700005000.0},
                }
            return {}

        with tempfile.TemporaryDirectory() as tmp:
            data = task_tree.init_tree(tmp, "l1-abc", quota_reader=fake_reader)
            sidecar = os.path.join(tmp, "l1-abc.tree")
            self.assertTrue(os.path.exists(sidecar))
            self.assertFalse(sidecar.endswith(".json"))
            with open(sidecar) as handle:
                on_disk = json.load(handle)
            self.assertEqual(data, on_disk)
            self.assertEqual(0, on_disk["turns_used"])
            self.assertEqual({
                "gemini": {"5h": 85.0, "weekly": 90.0},
                "codex": {"5h": 70.0},
            }, on_disk["quota_baseline"])

    def test_children_of_and_has_running_children(self):
        task_tree = _load_task_tree()
        with tempfile.TemporaryDirectory() as tmp:
            # Non-json sidecar and unrelated json files must be ignored
            with open(os.path.join(tmp, "l1-1.tree"), "w") as f:
                json.dump({"l1_id": "l1-1", "turns_used": 2}, f)
            with open(os.path.join(tmp, "codex-quota.json"), "w") as f:
                json.dump({"at": 1700000000, "limits": {}}, f)
            with open(os.path.join(tmp, "other-parent.json"), "w") as f:
                json.dump({"id": "other-parent", "parent_id": "l1-other", "state": "RUNNING", "started": "2026-12-03T10:00:00Z"}, f)
            with open(os.path.join(tmp, "c2.json"), "w") as f:
                json.dump({"id": "c2", "parent_id": "l1-1", "state": "DONE", "started": "2026-12-03T10:02:00Z"}, f)
            with open(os.path.join(tmp, "c1.json"), "w") as f:
                json.dump({"id": "c1", "parent_id": "l1-1", "state": "RUNNING", "started": "2026-12-03T10:01:00Z"}, f)

            children = task_tree.children_of(tmp, "l1-1")
            self.assertEqual(["c1", "c2"], [c["id"] for c in children])
            self.assertTrue(task_tree.has_running_children(tmp, "l1-1"))

            # Refresh function updating c1 -> DONE flips has_running_children to False
            def finish_c1(reg):
                updated = dict(reg)
                if updated["id"] == "c1":
                    updated["state"] = "DONE"
                return updated

            self.assertFalse(task_tree.has_running_children(tmp, "l1-1", refresh_fn=finish_c1))

    def test_tree_lock_and_concurrency_and_turns_enforcement(self):
        task_tree = _load_task_tree()
        with tempfile.TemporaryDirectory() as tmp:
            with task_tree.tree_lock(tmp, "l1-lock"):
                lock_file = os.path.join(tmp, "l1-lock.tree.lock")
                self.assertTrue(os.path.exists(lock_file))
                # Non-blocking flock from another fd must fail with BlockingIOError while held
                with open(lock_file, "a+") as other:
                    with self.assertRaises(BlockingIOError):
                        fcntl.flock(other.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

            running_children = [{"id": f"c{i}", "state": "RUNNING"} for i in range(4)]
            kind, msg = task_tree.check_concurrency_and_turns({"turns_used": 1}, running_children)
            self.assertEqual("concurrency", kind)
            self.assertIn("4", msg)

            kind, msg = task_tree.check_concurrency_and_turns({"turns_used": 12}, running_children[:2])
            self.assertEqual("turns", kind)
            self.assertIn("12", msg)

            kind, msg = task_tree.check_concurrency_and_turns({"turns_used": 11}, running_children[:3])
            self.assertIsNone(kind)
            self.assertEqual("", msg)

    def test_compute_l1_deadline_uses_last_run_and_clamps_child_timeout(self):
        task_tree = _load_task_tree()
        t0 = datetime.datetime(2026, 12, 3, 10, 0, 0, tzinfo=datetime.timezone.utc)
        t1 = datetime.datetime(2026, 12, 3, 10, 40, 0, tzinfo=datetime.timezone.utc)
        l1_reg = {
            "id": "l1-1",
            "runs": [
                {"started": t0.isoformat().replace("+00:00", "Z"), "timeout": 3600},
                {"started": t1.isoformat().replace("+00:00", "Z"), "timeout": 3600},
            ],
        }
        deadline = task_tree.compute_l1_deadline(l1_reg)
        self.assertEqual(t1.timestamp() + 3600, deadline)
        # With 120s remaining before deadline, requested 1800s is clamped to 120s
        self.assertEqual(120, task_tree.clamp_child_timeout(1800, deadline, now=deadline - 120))
        # With 5000s remaining, requested 1800s stays 1800s
        self.assertEqual(1800, task_tree.clamp_child_timeout(1800, deadline, now=deadline - 5000))
        # Past deadline clamps to at least 1s
        self.assertEqual(1, task_tree.clamp_child_timeout(1800, deadline, now=deadline + 10))

    def test_blocked_tree_providers_evaluates_windows_independently_and_handles_resets(self):
        task_tree = _load_task_tree()

        # Case 1: Gemini 5h dropped 15% (85 -> 70) while weekly is at 90 -> blocks gemini
        # Codex has empty {} cache -> skipped (not blocked)
        tree_data = {"quota_baseline": {"gemini": {"5h": 85.0, "weekly": 90.0}, "codex": {"5h": 80.0}}}
        blocked = task_tree.blocked_tree_providers(
            tree_data,
            lambda p: {"5h": {"left": 70.0, "reset": False}, "weekly": {"left": 90.0, "reset": False}} if p == "gemini" else {},
        )
        self.assertIn("gemini", blocked)
        self.assertNotIn("codex", blocked)

        # Case 2: Floor <= 20% blocks provider even if delta < 15%
        tree_data = {"quota_baseline": {"codex": {"5h": 25.0}}}
        blocked = task_tree.blocked_tree_providers(
            tree_data,
            lambda p: {"5h": {"left": 20.0, "reset": False}} if p == "codex" else {},
        )
        self.assertIn("codex", blocked)

        # Case 3: Window reset=True updates baseline[w] = 100.0 so no false delta block;
        # corrupt non-dict quota_baseline[provider] and bool/nan left values are tolerated safely.
        tree_data = {"quota_baseline": {"gemini": "corrupt", "codex": {"5h": 80.0}}}
        blocked = task_tree.blocked_tree_providers(
            tree_data,
            lambda p: {
                "5h": {"left": 100.0, "reset": True},
                "weekly": {"left": True, "reset": False},
            } if p == "gemini" else {"5h": {"left": float("nan"), "reset": False}},
        )
        self.assertEqual({}, blocked)
        self.assertEqual(100.0, tree_data["quota_baseline"]["gemini"]["5h"])


class TreeFormattingAndExitCodeTests(unittest.TestCase):
    def test_format_children_block_and_parent_line(self):
        task_tree = _load_task_tree()
        children = [
            {"id": "c1", "worker": "codex", "alias": "luna", "state": "DONE", "report": {"answer": "Fixed bug\nMore details"}},
            {"id": "c2", "worker": "gemini", "alias": "hydrogen-low", "state": "RUNNING", "report": {}},
            {"id": "c3", "worker": "opencode", "alias": "deepseek", "state": "FAIL", "report": {"answer": "Tests failed"}},
        ]
        block = task_tree.format_children_block(children)
        lines = block.splitlines()
        self.assertEqual("CHILDREN (3: 1 done, 1 running, 1 fail)", lines[0])
        self.assertEqual("  codex - luna - c1 | DONE | Fixed bug", lines[1])
        self.assertEqual("  gemini - hydrogen-low - c2 | RUNNING | ", lines[2])
        self.assertEqual("  opencode - deepseek - c3 | FAIL | Tests failed", lines[3])

        self.assertEqual("PARENT: l1-1 (depth 2)", task_tree.format_parent_line({"depth": 2, "parent_id": "l1-1"}))
        self.assertEqual("", task_tree.format_parent_line({"depth": 1, "parent_id": None}))

    def test_aggregate_wait_exit_code_priority(self):
        task_tree = _load_task_tree()
        self.assertEqual(5, task_tree.aggregate_wait_exit_code([{"state": "DONE"}, {"state": "RUNNING"}], timed_out=True, any_mode=False))
        self.assertEqual(4, task_tree.aggregate_wait_exit_code([{"state": "FAIL"}, {"state": "QUOTA"}, {"state": "NEED-INPUT"}, {"state": "DONE"}]))
        self.assertEqual(1, task_tree.aggregate_wait_exit_code([{"state": "DONE"}, {"state": "NEED-INPUT"}, {"state": "FAIL"}]))
        self.assertEqual(3, task_tree.aggregate_wait_exit_code([{"state": "DONE"}, {"state": "NEED-INPUT"}]))
        self.assertEqual(0, task_tree.aggregate_wait_exit_code([{"state": "DONE"}, {"state": "RUNNING"}], timed_out=False, any_mode=True))


if __name__ == "__main__":
    unittest.main()
