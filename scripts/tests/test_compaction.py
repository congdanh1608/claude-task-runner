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
            (perch_home / "cli-settings.json").write_text(
                json.dumps({"version": 2, "extra": "ignored", "autoCompactPercent": 50})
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


if __name__ == "__main__":
    unittest.main()
