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


if __name__ == "__main__":
    unittest.main()
