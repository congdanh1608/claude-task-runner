import pathlib
import unittest


REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]


class CoordinatorDocsTests(unittest.TestCase):
    def test_coordinator_brief_template_has_required_sections(self):
        template_path = REPO_ROOT / "skills" / "task" / "coordinator-brief-template.md"
        self.assertTrue(template_path.is_file(), f"Missing {template_path}")
        text = template_path.read_text(encoding="utf-8")

        required_snippets = [
            "max 4 concurrent L2s",
            "max 12 L2 turns",
            "$TASK_REPO_ROOT/.progress/reports/<l1-id>.md",
            "never create `.progress/` inside `<l1-worktree>`",
            "Stop list",
            "<l1-worktree>/.task/<l2-id>.md",
            "<l1-worktree>/.task/<l2-id>.out.md",
            "--detach",
            "task wait",
            "--review-of",
            'task reply <id> "..." [--detach]',
            "git worktree remove --force",
            "affected",
            "<= 8 lines",
        ]
        for snippet in required_snippets:
            self.assertIn(snippet, text, f"Missing {snippet!r} in coordinator-brief-template.md")

    def test_skill_md_covers_coordinator_sections(self):
        skill_path = REPO_ROOT / "skills" / "task" / "SKILL.md"
        self.assertTrue(skill_path.is_file(), f"Missing {skill_path}")
        text = skill_path.read_text(encoding="utf-8")

        required_snippets = [
            "--row coordinate",
            "Neon high",
            "Sol high",
            "— (blocked)",
            "15–45m",
            "--timeout 3600",
            "7200",
            "skills/task/coordinator-brief-template.md",
            "task resolve review --review-of <impl-id>",
            "task status <l1-id>",
            ".progress/reports/<l1-id>.md",
            "git diff --stat",
            "--row cross",
            "run_in_background: true",
            "depth-1 only",
        ]
        for snippet in required_snippets:
            self.assertIn(snippet, text, f"Missing {snippet!r} in skills/task/SKILL.md")


class ReferenceDocsTests(unittest.TestCase):
    def test_commands_md_synced(self):
        text = (REPO_ROOT / "docs" / "commands.md").read_text(encoding="utf-8")
        required = [
            "task wait <id> [<id> ...] [--any] [--timeout TIMEOUT]",
            "task kill <id> [<id> ...]",
            "--detach",
            "depth-1 only",
            "--review-of",
            "task resolve <row> --review-of",
            "coordinate",
            "3600",
            "MAX_CONCURRENT_L2 = 4",
            "MAX_TREE_TURNS = 12",
            "20%",
            "15%",
            "CHILDREN:",
            "PARENT:",
            "<l1-id>.tree",
            "$TASK_LOG_DIR/<id>.prompt",
            "<workers_state_dir>/perch-settings/",
            "TASK_REPO_ROOT",
            "TASK_DEPTH >= 2",
        ]
        for snippet in required:
            self.assertIn(snippet, text, f"Missing {snippet!r} in docs/commands.md")
        for alias in ("deepseek", "hydrogen-low", "hydrogen-high", "neon", "neon-medium", "carbon-high"):
            self.assertIn(alias, text, f"Missing TEST_ALIASES entry {alias!r} in docs/commands.md")
        self.assertNotIn("task resolve {code,cross,inventory,mechanical,review,search}", text)

    def test_models_md_synced(self):
        text = (REPO_ROOT / "docs" / "models.md").read_text(encoding="utf-8")
        required = [
            "`coordinate`",
            "L2_ALLOWED_ROWS",
            "MODEL_FAMILY",
            "--review-of",
            "250k",
            "250000",
        ]
        for snippet in required:
            self.assertIn(snippet, text, f"Missing {snippet!r} in docs/models.md")
        # Stale flash should be gone from search/inventory
        self.assertNotIn("`flash`", text)

    def test_workers_md_synced(self):
        text = (REPO_ROOT / "docs" / "workers.md").read_text(encoding="utf-8")
        required = [
            "`gemini` -> `hydrogen-low`",
            "coordinate",
            "perch-settings/sessions",
            "PERCH_CLI_SETTINGS_DIR",
            "--autocompact",
            "keep.tokens",
            "250k",
            "legacy alias `flash`",
        ]
        for snippet in required:
            self.assertIn(snippet, text, f"Missing {snippet!r} in docs/workers.md")


if __name__ == "__main__":
    unittest.main()
