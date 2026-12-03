import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock


SCRIPTS = Path(__file__).resolve().parents[1]
MODULE_PATH = SCRIPTS / "task_compaction.py"


def load_module():
    spec = importlib.util.spec_from_file_location("task_compaction", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class CompactionConfigTests(unittest.TestCase):
    def setUp(self):
        self.mod = load_module()

    def test_relay_autocompact_tokens(self):
        self.assertEqual(self.mod.RELAY_AUTOCOMPACT_TOKENS, {"relay-haiku": 160000})
        self.assertEqual(self.mod.relay_autocompact_tokens("relay-haiku"), 160000)
        self.assertEqual(self.mod.relay_autocompact_tokens("relay-sonnet"), 250000)
        self.assertEqual(self.mod.relay_autocompact_tokens("relay-opus"), 250000)
        self.assertEqual(self.mod.relay_autocompact_tokens(None), 250000)

    def test_codex_compact_limit(self):
        self.assertEqual(self.mod.codex_compact_limit("chatanywhere"), 217600)
        self.assertEqual(self.mod.codex_compact_limit("luna"), 250000)
        self.assertEqual(self.mod.codex_compact_limit("sol"), 250000)
        self.assertEqual(self.mod.codex_compact_limit(None), 250000)

    def test_opencode_compaction_env_known_and_unknown_models(self):
        # Empirically measured OpenCode v2.0.25 windows:
        # - opencode-go/deepseek-v4.1-flash: 1,000,000 -> target 250,000 -> buffer 750,000
        # - opencode/deepseek-v4.1-flash-free: 200,000 -> target 160,000 (80%) -> buffer 40,000
        for name in ("deepseek", "opencode-go/deepseek-v4.1-flash"):
            cfg, warned = self.mod.opencode_compaction_env(name)
            self.assertFalse(warned, name)
            self.assertEqual(
                cfg,
                {"compaction": {"auto": True, "buffer": 750000, "keep": {"tokens": 15000}}},
            )

        for name in ("deepseek-free", "opencode/deepseek-v4.1-flash-free"):
            cfg, warned = self.mod.opencode_compaction_env(name)
            self.assertFalse(warned, name)
            self.assertEqual(
                cfg,
                {"compaction": {"auto": True, "buffer": 40000, "keep": {"tokens": 15000}}},
            )

        # Explicit 262,144 window -> 80% = 209,715 -> buffer 52,429
        cfg_262k, warned_262k = self.mod.opencode_compaction_env("custom", context_limit=262144)
        self.assertFalse(warned_262k)
        self.assertEqual(
            cfg_262k,
            {"compaction": {"auto": True, "buffer": 52429, "keep": {"tokens": 15000}}},
        )

        # Window too small for limit - buffer > 15000 falls back with warning flag
        cfg_tiny, warned_tiny = self.mod.opencode_compaction_env("custom", context_limit=16000)
        self.assertTrue(warned_tiny)
        self.assertEqual(cfg_tiny, {"compaction": {"auto": True}})

        # Unknown model without known window sets auto=True and warning flag
        cfg_unk, warned_unk = self.mod.opencode_compaction_env("custom/other-model")
        self.assertTrue(warned_unk)
        self.assertEqual(cfg_unk, {"compaction": {"auto": True}})

    def test_ensure_perch_settings_dir_shallow_copies_v1_atomically_without_mutating_home(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workers_dir = root / "state"
            user_home = root / "home"
            perch_home = user_home / ".perch"
            perch_home.mkdir(parents=True)
            user_settings = perch_home / "cli-settings.json"
            original = {
                "version": 1,
                "autoCompactPercent": 90,
                "cliLocalTools": True,
                "roostChoice": "fast",
            }
            original_raw = json.dumps(original, indent=2)
            user_settings.write_text(original_raw)

            with mock.patch("os.replace", wraps=os.replace) as replace_spy:
                settings_dir = self.mod.ensure_perch_settings_dir(
                    str(workers_dir), user_home=str(user_home)
                )
            self.assertGreaterEqual(replace_spy.call_count, 1)
            self.assertEqual(settings_dir, str(workers_dir / "perch-settings"))

            materialized = Path(settings_dir) / "cli-settings.json"
            self.assertTrue(materialized.is_file())
            data = json.loads(materialized.read_text())
            self.assertEqual(
                data,
                {
                    "version": 1,
                    "autoCompactPercent": 80,
                    "cliLocalTools": True,
                    "roostChoice": "fast",
                },
            )
            # No leftover temp files in settings dir and user home file untouched
            self.assertEqual(sorted(p.name for p in Path(settings_dir).iterdir()), ["cli-settings.json"])
            self.assertEqual(user_settings.read_text(), original_raw)

    def test_ensure_perch_settings_dir_ignores_missing_or_non_v1_home_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workers_dir = root / "state"
            user_home = root / "home"
            user_home.mkdir()

            settings_dir = self.mod.ensure_perch_settings_dir(
                str(workers_dir), user_home=str(user_home)
            )
            data = json.loads((Path(settings_dir) / "cli-settings.json").read_text())
            self.assertEqual(data, {"version": 1, "autoCompactPercent": 80})

            perch_home = user_home / ".perch"
            perch_home.mkdir()
            for bad_ver in (2, True):
                (perch_home / "cli-settings.json").write_text(
                    json.dumps({"version": bad_ver, "extra": "ignored", "autoCompactPercent": 50})
                )
                settings_dir2 = self.mod.ensure_perch_settings_dir(
                    str(workers_dir), user_home=str(user_home)
                )
                data2 = json.loads((Path(settings_dir2) / "cli-settings.json").read_text())
                self.assertEqual(data2, {"version": 1, "autoCompactPercent": 80})

    def test_gemini_pre_reply_compact_and_cleanup_backups_only_when_enabled(self):
        self.assertIsInstance(self.mod.GEMINI_NATIVE_COMPACT_CONFIRMED, bool)
        calls = []

        def fake_run(cmd, **kwargs):
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        # Disabled: no subprocess calls
        self.assertFalse(self.mod.gemini_pre_reply_compact("conv-1", enabled=False, runner=fake_run))
        self.assertFalse(self.mod.gemini_cleanup_backups("conv-1", enabled=False, runner=fake_run))
        self.assertEqual(calls, [])

        # Enabled: invokes exact agy commands
        self.assertTrue(self.mod.gemini_pre_reply_compact("conv-1", enabled=True, runner=fake_run))
        self.assertTrue(self.mod.gemini_cleanup_backups("conv-1", enabled=True, runner=fake_run))
        self.assertEqual(
            calls,
            [
                ["agy", "conversations", "compact", "--yes", "conv-1"],
                ["agy", "conversations", "compact", "--delete-backups", "conv-1"],
            ],
        )

        # Non-zero exit or OSError returns False cleanly
        def fail_run(cmd, **kwargs):
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="compact failed")

        self.assertFalse(self.mod.gemini_pre_reply_compact("conv-1", enabled=True, runner=fail_run))
        self.assertFalse(self.mod.gemini_cleanup_backups("conv-1", enabled=True, runner=fail_run))

        def err_run(cmd, **kwargs):
            raise FileNotFoundError("agy")

        self.assertFalse(self.mod.gemini_pre_reply_compact("conv-1", enabled=True, runner=err_run))
        self.assertFalse(self.mod.gemini_cleanup_backups("conv-1", enabled=True, runner=err_run))


class CompactionRolloverTests(unittest.TestCase):
    def setUp(self):
        self.mod = load_module()

    def test_compaction_threshold_aligned_with_measured_windows(self):
        self.assertEqual(self.mod.compaction_threshold(None), 250000)
        self.assertEqual(self.mod.compaction_threshold("luna"), 250000)
        self.assertEqual(self.mod.compaction_threshold("hydrogen"), 250000)
        self.assertEqual(self.mod.compaction_threshold("sonnet"), 160000)
        self.assertEqual(self.mod.compaction_threshold("relay-haiku"), 160000)
        self.assertEqual(self.mod.compaction_threshold("chatanywhere"), 217600)
        # Aligned with Task 9 empirical OpenCode v2.0.25 limits:
        # deepseek (1M context) -> 250,000; deepseek-free (200k context) -> 160,000 (80%).
        self.assertEqual(self.mod.compaction_threshold("deepseek"), 250000)
        self.assertEqual(self.mod.compaction_threshold("opencode-go/deepseek-v4.1-flash"), 250000)
        self.assertEqual(self.mod.compaction_threshold("deepseek-free"), 160000)
        self.assertEqual(self.mod.compaction_threshold("opencode/deepseek-v4.1-flash-free"), 160000)
        self.assertEqual(self.mod.compaction_threshold("gemini", "sonnet"), 160000)
        self.assertEqual(self.mod.compaction_threshold("codex", "chatanywhere"), 217600)

    def test_estimate_session_tokens_structured_from_session_log_start(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            # Codex: ignore pre-offset 300k, read post-offset 42,500
            codex_log = root / "codex.log"
            pre = json.dumps({"type": "turn.completed", "usage": {"input_tokens": 300000}}) + "\n"
            post = json.dumps({"type": "turn.completed", "usage": {"input_tokens": 42500}}) + "\n"
            codex_log.write_text(pre + post)
            self.assertEqual(
                self.mod.estimate_session_tokens("codex", str(codex_log), session_log_start=len(pre.encode("utf-8"))),
                42500,
            )

            # OpenCode: tokens.input + cache.read
            oc_log = root / "opencode.log"
            oc_pre = json.dumps({"type": "step_finish", "part": {"type": "step-finish", "tokens": {"input": 190000, "cache": {"read": 10000}}}}) + "\n"
            oc_post = json.dumps({"type": "step_finish", "part": {"type": "step-finish", "tokens": {"input": 12000, "cache": {"read": 8500}}}}) + "\n"
            oc_log.write_text(oc_pre + oc_post)
            self.assertEqual(
                self.mod.estimate_session_tokens("opencode", str(oc_log), session_log_start=len(oc_pre.encode("utf-8"))),
                20500,
            )

            # Relay: usage.input_tokens
            relay_log = root / "relay.log"
            relay_pre = json.dumps({"type": "result", "usage": {"input_tokens": 240000}}) + "\n"
            relay_post = json.dumps({"type": "result", "usage": {"input_tokens": 155000, "output_tokens": 400}}) + "\n"
            relay_log.write_text(relay_pre + relay_post)
            self.assertEqual(
                self.mod.estimate_session_tokens("relay", str(relay_log), session_log_start=len(relay_pre.encode("utf-8"))),
                155000,
            )

            # Gemini: structured result.usage.input_tokens > 0 wins; input_tokens == 0 falls back to bytes // 4
            gem_log = root / "gemini.log"
            gem_pre = json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": "old", "usage": {"input_tokens": 280000}}}) + "\n"
            gem_post = json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": "new", "usage": {"input_tokens": 94544}}}) + "\n"
            gem_log.write_text(gem_pre + gem_post)
            self.assertEqual(
                self.mod.estimate_session_tokens("gemini", str(gem_log), session_log_start=len(gem_pre.encode("utf-8"))),
                94544,
            )

            gem_zero = root / "gemini_zero.log"
            gem_zero.write_text(
                json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": "R" * 400, "usage": {"input_tokens": 0}}}) + "\n"
            )
            self.assertEqual(
                self.mod.estimate_session_tokens("gemini", str(gem_zero), prompt_bytes=400),
                200,
            )

    def test_estimate_session_tokens_agy_excludes_duplicate_text_deltas(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prompt_file = root / "task.prompt"
            prompt_file.write_bytes(b"p" * 4000)
            agy_log = root / "agy.log"

            pre_event = json.dumps({
                "event": "result",
                "result": {"status": "SUCCESS", "response": "X" * 40000},
            }) + "\n"
            chunk = "A" * 2000
            post_events = [
                json.dumps({"event": "step_update", "step_update": {"step_index": 0, "step_type": "user_input", "state": "DONE", "text_delta": "p" * 4000}}),
                json.dumps({"event": "step_update", "step_update": {"step_index": 1, "step_type": "tool", "state": "DONE", "output": "T" * 4000}}),
                json.dumps({"event": "step_update", "step_update": {"step_index": 2, "step_type": "agent_response", "state": "ACTIVE", "text_delta": chunk}}),
                json.dumps({"event": "step_update", "step_update": {"step_index": 2, "step_type": "agent_response", "state": "ACTIVE", "text_delta": chunk}}),
                json.dumps({"event": "step_update", "step_update": {"step_index": 2, "step_type": "agent_response", "state": "ACTIVE", "text_delta": chunk}}),
                json.dumps({"event": "step_update", "step_update": {"step_index": 2, "step_type": "agent_response", "state": "DONE", "text_delta": chunk}}),
                json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": "A" * 8000}}),
            ]
            agy_log.write_text(pre_event + "\n".join(post_events) + "\n")

            est = self.mod.estimate_session_tokens(
                "gemini",
                str(agy_log),
                session_log_start=len(pre_event.encode("utf-8")),
                prompt_path=str(prompt_file),
            )
            # prompt (4000) + tool output (4000) + final agy_result (8000) = 16000 bytes -> 4000 tokens
            self.assertEqual(est, 4000)

    def test_format_compaction_warning(self):
        self.assertEqual(
            self.mod.format_compaction_warning("gemini", "t-123", 250000),
            "WARN: gemini session t-123 exceeded 250000 est. tokens without native compaction",
        )

    def test_build_rollover_preamble_packs_artifacts_and_caps_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            subprocess.run(["git", "-C", str(repo), "init"], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.email", "none"], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.name", "t"], check=True, capture_output=True)
            tracked = repo / "tracked.py"
            tracked.write_text("line1\n")
            subprocess.run(["git", "-C", str(repo), "add", "tracked.py"], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-m", "init"], check=True, capture_output=True)
            tracked.write_text("line1\nline2\n")
            (repo / "new_file.txt").write_text("untracked\n")

            brief = Path(tmp) / "brief.md"
            brief.write_text("Implement feature X cleanly.")
            reg = {
                "id": "t-1",
                "brief_path": str(brief),
                "cwd": str(repo),
                "runs": [
                    {"report": {"state": "DONE", "answer": "Step 1 done", "evidence": "a.py:1"}},
                    {"report": {"state": "NEED-INPUT", "answer": "Step 2 partial", "evidence": "b.py:2"}},
                ],
            }
            preamble = self.mod.build_rollover_preamble(reg, "Finish step 3 now.")
            self.assertIn("Implement feature X cleanly.", preamble)
            self.assertIn("STATE: DONE", preamble)
            self.assertIn("ANSWER: Step 1 done", preamble)
            self.assertIn("EVIDENCE: a.py:1", preamble)
            self.assertIn("STATE: NEED-INPUT", preamble)
            self.assertIn("tracked.py", preamble)
            self.assertIn("new_file.txt", preamble)
            self.assertIn("Finish step 3 now.", preamble)
            self.assertLessEqual(len(preamble.encode("utf-8")), 8000)

            # Missing brief falls back cleanly
            reg_missing = {
                "id": "t-2",
                "brief_path": str(Path(tmp) / "does-not-exist.md"),
                "cwd": str(repo),
                "runs": [],
            }
            p_missing = self.mod.build_rollover_preamble(reg_missing, "Proceed.")
            self.assertIn("original brief unavailable", p_missing)
            self.assertIn("Proceed.", p_missing)

            # Oversized brief + oversized multi-byte reports still capped <= 8000 UTF-8 bytes deterministically
            huge_brief = Path(tmp) / "huge.md"
            huge_brief.write_text("brief-\u20ac-" * 4000)
            reg_huge = {
                "id": "t-3",
                "brief_path": str(huge_brief),
                "cwd": str(repo),
                "runs": [
                    {"report": {"state": "DONE", "answer": "ans-\u00fc-" * 600, "evidence": "ev-" * 400}}
                    for _ in range(5)
                ],
            }
            p1 = self.mod.build_rollover_preamble(reg_huge, "Reply payload here.")
            p2 = self.mod.build_rollover_preamble(reg_huge, "Reply payload here.")
            self.assertEqual(p1, p2)
            self.assertLessEqual(len(p1.encode("utf-8")), 8000)
            self.assertIn("Reply payload here.", p1)

            # Single oversized Turn-1 report must still reserve separator bytes, keep [Original Brief], and preserve [New Reply]
            reg_single_huge = {
                "id": "t-4",
                "brief_path": str(brief),
                "cwd": str(repo),
                "runs": [
                    {"report": {"state": "DONE", "answer": "X" * 10240, "evidence": "e.py:1"}}
                ],
            }
            p_single = self.mod.build_rollover_preamble(reg_single_huge, "CRITICAL REPLY INSTRUCTION")
            self.assertLessEqual(len(p_single.encode("utf-8")), 8000)
            self.assertIn("[Original Brief]\nImplement feature X cleanly.", p_single)
            self.assertIn("[New Reply]\nCRITICAL REPLY INSTRUCTION", p_single)


if __name__ == "__main__":
    unittest.main()
