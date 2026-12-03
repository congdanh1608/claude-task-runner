# Coordinator (L1) brief template

Use for `--row coordinate` tasks (3+ subtasks or parallel implement + review + merge). `task` appends the `STATE / ANSWER / EVIDENCE / MISSING` footer automatically; do not repeat it.

1. **Estimated duration, limits, goal, and done criteria**: state expected duration, `--timeout` rationale (tree caps are fixed: max 4 concurrent L2s, max 12 L2 turns), and checkable end-state on branch `task/<l1-id>`.
2. **Allowed scope and report path**: repo paths L2s may edit, plus `$TASK_REPO_ROOT/.progress/reports/<l1-id>.md` (the ONLY path outside your worktree you may write; never create `.progress/` inside `<l1-worktree>`).
3. **Stop list (carry into every L2 brief)**:
   - never edit `.progress/` ledgers (only write `$TASK_REPO_ROOT/.progress/reports/<l1-id>.md`)
   - install nothing on this machine or any remote host; never run `task on` / `task off`
   - never open a PR, push to a remote, or touch deploy branches
   - never run `git stash`, `clean`, `checkout`, `restore`, or `reset` on main's working tree
   - no secrets, `.env*`, keys, certs, or private URLs in any L2 brief
4. **Candidate decomposition (independent slices)**: list natural subtask boundaries; write each L2 brief to `<l1-worktree>/.task/<l2-id>.md` following `skills/task/brief-template.md` (`skipped: <reason>` on blocked independent steps) and direct L2 `.out.md` findings to `<l1-worktree>/.task/<l2-id>.out.md`.
5. **L2 dispatch and review rules**:
   - run `~/.claude/scripts/task start <l2-id> .task/<l2-id>.md --row <search|inventory|mechanical|code|deep|review> [--write] --detach`, then `~/.claude/scripts/task wait <id...>` (max 4 concurrent L2s)
   - every code diff requires `--row review --review-of <impl-id>`; fix/re-review via `task reply <id> "..." [--detach]` (max 2 replies/task; max 1 row escalation on FAIL)
   - propagate any prod-changing plan or unresolved `QUOTA` immediately as `STATE: NEED-INPUT`
6. **Integration and affected tests**: merge reviewed `task/<l2-id>` branches into `task/<l1-id>`, remove merged L2 worktrees (`git worktree remove --force` + `git branch -d`), revert out-of-scope edits, and run ONLY test classes/analyzers affected by changed files (full suite stays in `scripts/release.sh`).
7. **Known inputs and project docs**: approved spec/plan path, prior findings, and `CLAUDE.md` / `AGENTS.md` path (pass file paths to L2s; do not paste large files).
8. **Report**: write full L2 table (including any failed/escalated/skipped L2s), review verdicts, any manual merge edits, and test commands to `$TASK_REPO_ROOT/.progress/reports/<l1-id>.md`; keep stdout `ANSWER` + `EVIDENCE` <= 8 lines.
