---
name: task
description: Delegate a task to a worker (Codex, OpenCode, Gemini, Perch, or Relay) through the `task` CLI and follow it to a result. Use when work is more than a known 2-line edit or one known command, or when the user names a worker or model.
---

# task: brain + resumable workers

You are the top-level coordinator and sole owner of specs/plans, `.progress/` ledgers, worker switches, and user approvals. Workers (Codex, OpenCode, Gemini, Perch, and Relay) execute through `task`; delegate multi-worker execution trees to `--row coordinate` when warranted. A worker session is resumable, so a fix is a reply, not a new task.

`task` is not on PATH: always run it as `~/.claude/scripts/task …` (every `task` below means that path).

## Do it yourself, or delegate
- Yourself: read the files, logs and configs you need to write a correct brief; a known edit of 2 lines or fewer; up to 3 read-only commands with bounded output to answer directly (production SSH is delegated; see below).
- Delegate: everything else (search across files, code changes, tests, ops, deploys, reviews). One task = one goal with its own done criteria.
- A bug fix is never a "known 2-line edit", however small the diff: it goes to a worker under **Bug fixes** below.
- Asked why something was or was not delegated: cite the rule that applied.

### When to use `--row coordinate` vs coordinate in main
- **Use `--row coordinate`:** implementation of an already-approved spec/plan spanning `>= 3` subtasks (or `>= 2` independent coding modules + diff reviews + integration), multi-directory refactors with module tests, or broad multi-area read-only audits + synthesis.
- **Coordinate in main directly:** 1–2 task jobs (1 `search`, or 1 `code` + 1 `review`); writing or reviewing specs/plans (`critical`, `cross`); single hard root-cause debugging (`escalate`); prod SSH ops, deployments, migrations, auth/payments (`critical`); or when both `gemini` and `codex` are off (`coordinate` blocks by design; main either dispatches `deepseek` L2s directly or uses Claude mode below).

## Worker table
| Row (`--row`) | Work | Gemini | Codex (`--effort` default) | OpenCode |
|---|---|---|---|---|
| search | search, web research, long docs, screenshots | Hydrogen low | Luna low | DeepSeek |
| search | light chores, read-only: gather the files and facts a brief needs (when that takes more than ~3 reads), triage a long log or a failed task's RAW log, check a screenshot against the spec, check dependency/SDK versions and changelogs, summarize a spec or report | Hydrogen low | Luna low | DeepSeek |
| inventory | read-only listing with file:line, no reasoning: list settings, find usages, compare two repos, code map | Hydrogen low | Luna low | DeepSeek |
| mechanical | docs, test cases, deploy notes, changelogs, help/guides, scripts with clear input/output, pattern edits, renames | Hydrogen low | Luna low | DeepSeek |
| mechanical | write tests for existing code (standalone builds/suites/analyzers go to row `mechanical`, below) | Hydrogen low | Luna low | DeepSeek |
| mechanical | deploy, environment setup, multi-branch merges, ops on a server | Hydrogen low | Luna low | DeepSeek |
| — | `task test <worker> [<worker> ...] [--resume] [--verbose]` checks each named worker once by default; `--resume` adds a second turn, even when its switch is off | Named worker | Named worker | Named worker |
| code | scoped code with a clear spec, 1–3 files: UI/copy/layout fix at a named spot, small feature, field/endpoint/simple screen | Hydrogen medium | Luna medium | DeepSeek |
| code | multi-file feature or refactor; work that needs running the app to know it is right | Hydrogen medium | Luna medium | DeepSeek |
| deep | hard code: many files, debug by running, measuring or reproducing (layout clip, crash), trace a data flow, root cause, feasibility, no test to lean on | Hydrogen high | Luna high | DeepSeek |
| review | diff review of code written by Hydrogen, Luna or DeepSeek | Neon medium | Sol medium | DeepSeek |
| cross | review of anything Neon wrote: spec, plan, diff from a `critical` or `escalate` task | Carbon low | Sol medium | DeepSeek |
| critical | write a spec or plan (docs only); risky change: prod, migration, payments, auth | Neon high | Sol high | DeepSeek |
| escalate | hard bug: async/concurrency, ordering algebra, sync reconciliation; any implementer FAIL | Neon high | Sol high | DeepSeek |
| coordinate | L1 coordinator: orchestrate `>= 3` L2 subtasks (`--detach`, `task wait`, `--review-of`, merge) | Neon high | Sol high | — (blocked) |

- Gemini effort is in the model name (Hydrogen low/medium/high, Carbon low/high, Neon medium/high). Codex effort comes from the row (the column above); `--effort low|medium|high|xhigh` overrides it. OpenCode has no effort.
- **Priority with every default worker on:** `search` and `inventory` run **Codex (`Luna low`) → OpenCode (`DeepSeek`) → Gemini (`Hydrogen low`)** (`chatanywhere` last); all other rows run **Gemini → Codex → OpenCode** (`chatanywhere` last where present). A turned-off or out-of-quota worker falls to the next one in its row.
- **On FAIL or QUOTA** of a non-pinned task: re-run the same brief on the next enabled CLI in that order (`--model <next alias of the row>`; Codex keeps the row's `--effort`). When no CLI is left, stop and ask the owner. A pinned model never hops.
- Hydrogen codes (and Hydrogen low handles `search`/`inventory` when Codex and OpenCode are off); Neon high writes specs, plans, and `critical`/`escalate` changes, and Carbon low cross-reviews them (row `cross`); Neon medium reviews diffs written by Hydrogen, Luna or DeepSeek (row `review`); Luna and DeepSeek are the Codex and OpenCode equivalents. Every coding, `critical`, and `escalate` brief ends with a self-check that includes "revert changes outside the brief".
- Run `review` and `cross` tasks in the background and do not wait on them; independent `search`, `inventory`, and DeepSeek tasks can run in parallel with other work.
- A DeepSeek task that runs tests or builds keeps the default `--timeout 1800`; never lower it.
- One brief = one row. Split mixed work: inventory first, then reasoning on its output; data fix and device test apart; BE and FE apart; one task per unrelated bug.
- When a CLI is off (`task off gemini` / `task on gemini`, same for `codex`, `opencode`):

| Off | Code, deep, review, cross, critical, escalate, mechanical rows run on | Search, inventory |
|---|---|---|
| Gemini | Codex (Luna, Sol), then OpenCode (code: Luna, DeepSeek) | Luna, then DeepSeek |
| Codex | Gemini (Hydrogen, Carbon, Neon), then OpenCode | DeepSeek, then Hydrogen low |
| OpenCode | Gemini, then Codex | Luna, then Hydrogen low |
| Gemini + Codex | OpenCode (DeepSeek) | DeepSeek |
| Codex + OpenCode | Gemini (Hydrogen, Carbon, Neon) | Hydrogen low |
| all three | Claude agents (Claude mode below) | none (or ChatAnywhere if on); ask the user |

- A brief states the contract wherever a value is ambiguous (units, precision, ordering), so review rounds do not oscillate.

Sonnet (`claude-sonnet-5-5-medium`) runs on the `gemini` worker and is pinned-only (shared pool): `task start gemini <id> <brief> --model sonnet --pinned`. The worker name is always `gemini`, never `agy` (`agy` is only the binary behind it). Hydrogen, Carbon and Neon share the `gemini` Antigravity pool, so check `task quota` when a run is long.

### Optional workers (run only when named or switched on)
- `deepseek-free` (`opencode/deepseek-v4.1-flash-free`): requires the `opencode` CLI; runs only when the user names it (`task start opencode <id> <brief> --model deepseek-free`). A non-pinned start that ends QUOTA or fails with a provider error retries once on paid `deepseek`; `--pinned` never hops.
- `perch-deepseek` (`deepseek-flash-starter`): requires the `perch` CLI (signed in); runs only when the user names it with `--pinned` (`task start perch <id> <brief> --model perch-deepseek --pinned`). Never in a row or fallback, and defaults to `--stall 900`.
- `relay` (`relay-sonnet`, `relay-haiku`, `relay-opus`, or a custom gateway model ID): requires the `claude` CLI, `RELAY_BASE_URL` (e.g. `https://<your-gateway>/api`), and a token in Keychain item `task-relay-key` or `TASK_RELAY_KEY_CMD`. Runs only when the user names it with `--pinned` (`task start relay <id> <brief> --model relay-sonnet --pinned`); never in a row or fallback.
- `chatanywhere` (`gpt-6-luna` via `codex` CLI): requires Keychain item `task-chatanywhere-key` (or `TASK_CHATANYWHERE_KEY_CMD`) and optional `CHATANYWHERE_BASE_URL`. Controlled independently via `task on|off chatanywhere`; sits at the tail of `code`, `mechanical`, `search`, and `inventory` rows.

Hard rule for every brief and worker: no secrets and no sensitive files (credentials, `.env`, keystores, key/cert files, service-account JSON) in any brief, or in the working directory given to `perch-deepseek`.

A user-named model uses `--pinned`: no substitute. If it fails or is out of quota, stop and report the reason.

## Claude mode (Gemini, Codex and OpenCode all off)
When `task workers` shows `gemini`, `codex` and `opencode` all off, the Hydrogen/Carbon/Luna/Sol/DeepSeek rows run as background Claude subagents (`Agent`, `run_in_background: true`, the same brief). Search and inventory rows stay on `task` (ChatAnywhere if on, otherwise ask the user).

| Row | `subagent_type` |
|---|---|
| mechanical: ops, deploy, build, merges, docs, test setup | `task-runner:haiku-worker` |
| code, deep: normal and hard code, tests, read-only reasoning; escalate | `task-runner:sonnet-worker` |
| review: review of a diff | `task-runner:sonnet-reviewer` |
| cross, critical: write or review a spec or plan; risky change | `task-runner:opus-worker` |

Same loop limits: a FAIL moves one step up (`haiku-worker` → `sonnet-worker`), then stop and ask. Keep deep debugging off `opus-worker`. Any CLI back on (`task on <cli>`) → the normal table.

## Run
Every `task start` / `task reply` from main stays foreground inside its own Bash call with `run_in_background: true` (`--detach` is depth-1 only for L1 coordinators) and `description` = `{cli} - {model short} - {id}` (so `/tasks` shows one named row per worker). Never use shell `&`, `nohup`, `disown` or several workers in one command.
1. Pick a short kebab-case id. Write the brief from `brief-template.md` (or `skills/task/coordinator-brief-template.md` for `--row coordinate`) to `.task/<id>.md` with the Write tool, then start with a plain `~/.claude/scripts/task start ...`; include its estimated duration. For a `--row` start, first run `~/.claude/scripts/task resolve <row>` (or `task resolve review --review-of <impl-id>` for reviews) and use its output plus ` - <id>` as the Bash description. A non-pinned named start hops when its CLI or model is off: run `task workers` first, or use `--row` with `task resolve`. The Bash description names the worker that will actually run. In any Bash call, `rm`/`cp`/`mv`/redirect targets are literal paths, not `$VAR`. If `start` cannot read the brief, check it exists before retrying.
2. A foreground start is for an estimated ≤5-minute task (review, SSH check, small fix) only when main has nothing else to do meanwhile. Set the Bash timeout to ≤10 minutes and `task --timeout` below the Bash timeout. Long or parallel tasks stay background.
   Background means the Bash tool with `run_in_background: true`; shell `&` hides the worker from `/tasks` and loses the completion notification. Parallel workers = several Bash calls in the same turn, one per worker.
3. A retry or escalation uses `<id>-<new model short>` (e.g. `fix-login-crash-neon`). The display name is `{cli} - {model short} - {id}`. Set the Bash tool description to this display name for every `task start` and `task reply` call; for `--row` starts, use the output of `task resolve <row>` plus ` - <id>`. Start with `task start <id> <brief-file> --row search|inventory|mechanical|code|deep|review|cross|critical|escalate|coordinate [--write] [--cwd DIR] [--timeout SEC] [--stall SEC] [--cmd-stall SEC] [--watch PATH ...]`. Or name a worker and model: `task start <cli> <id> <brief-file> --model M [--row ROW] [--pinned]`, where `M` can be a model short name (`luna`, `sol`, `chatanywhere`, `deepseek`, `deepseek-free`, `perch-deepseek`, `relay-sonnet`, `relay-haiku`, `relay-opus`, `hydrogen-low`, `hydrogen`, `carbon`, `neon-medium`, `neon`, `sonnet`) or a full model ID. `--pinned` keeps a named model fixed and blocks if it is off. `--write` runs in a git worktree `.worktrees/<id>` where the worker commits; read-only tasks run in the repo.
   Independent tasks (no shared files, no order between them) start in the same turn as parallel background calls; tasks touching the same files run one after another. `gemini` worker tasks (Hydrogen, Sonnet) may run in parallel; if parallel `gemini` runs fail or corrupt each other, set `TASK_AGY_SERIAL=1` to serialize them (waits up to `TASK_LOCK_WAIT`, default 600 s, then FAILs).
4. Do not poll. On the completion notification run `task status <id>` (for `--row coordinate`, `task status <l1-id>` also checks the L2 tree). Exit codes: `0` DONE, `3` NEED-INPUT, `1` FAIL, `4` QUOTA, `5` RUNNING, `2` usage error. `task list` shows all tasks.
5. DONE: check the EVIDENCE against the done criteria (`git diff --stat` plus the reviewer's verdict; for `--row coordinate`, read `.progress/reports/<l1-id>.md` + `git diff --stat` before merging `task/<l1-id>`, and run `--row cross` if Neon L1 authored substantive merge-conflict code; open a full hunk only where the report is unclear; for a worktree, merge it after review). NEED-INPUT: answer from what you know or ask the user, then `task reply <id> "<answer>"` (background, same session), using the task's display name as the Bash description. A prod-changing plan needs the user's approval before you reply.
   A `FAIL` beginning `killed: stall` is a watchdog limit, not a model failure; follow **Watchdog limits**.

## Bug fixes
1. Investigate: read-only worker by the table (row `code`; row `escalate` for hard bugs). End the report with a `FIX TASK:` section: the failing test to write, the one change to make, the verify command.
2. Fix: a new `--write` task (Hydrogen, row `mechanical` when the `FIX TASK` is bounded, else row `code`) built from that section. Done criteria: the test fails on the old code (output quoted), the fix, the test passes, related tests pass.
3. Review: review the diff with row `review` when Hydrogen/Luna/DeepSeek wrote it, with row `cross` when Neon wrote it (spec, plan, or a `critical`/`escalate` diff). Docs and changelog updates go in the same fix task.
A bug that truly cannot be tested (pure native or visual): the fix brief says so and names the manual check for the user.

## Builds, tests, emulator
- Standalone builds, suites, analyzers, "does it build?" checks, deploys and ops go to row `mechanical` (Luna low when Codex is on). An implementation task stays with its assigned Hydrogen (or fallback) worker, which runs relevant tests/analyzers as done criteria.
- Production SSH may run on any worker on the owner's own paid accounts (Codex, Gemini, OpenCode paid models, Claude mode), including a normal row start when the brief names the SSH check. It never runs on third-party gateway or free workers: `perch-deepseek`, `deepseek-free`, `relay-*`, `chatanywhere`. Pick the worker by the usual table (an ssh check is a short `code` row task; Codex Luna is the default for ops and deploys). Workers may use a documented SSH alias (credential use, never inspection/printing). SSH briefs name the host/alias, purpose, permitted actions and needed non-secret output fields; bound output by bytes and lines. A permission denial is a blocker, never a reason to copy keys or switch provider.
- The brief says: on a build or test failure, read the error and fix it within the brief's scope, at most 2 attempts; still failing → stop with FAIL, the error excerpt (≤30 lines) and a root-cause hypothesis.
- That FAIL escalates to Neon high (`<id>-neon`, row `escalate`), read-only first: the brief carries the excerpt and hypothesis. Main reads the investigator's conclusion, not the logs, then decides the fix task. A FAIL after Neon moves to Sol `high`, then DeepSeek; no model left → stop and ask the user.

Plugin paths in briefs: resolve the newest cached version first (`ls -d ~/.claude/plugins/cache/<marketplace>/<plugin>/*/ | sort -V | tail -1`) and write the full path; old versions stay in the cache.

## Optional integrations (only when installed)
- If `superpowers` skills are installed, map their "dispatch a subagent" / systematic-debugging / review steps to `task` workers using the Worker table (or Claude mode when all three CLIs are off).
- If `app-testing` is installed, device UI tests (emulator/simulator) can be delegated to a background `task-runner:haiku-worker` subagent following its `mobile-device-test` skill while keeping builds and installs on Luna.
- If `design-tools` is installed, HTML mockups of app screens can follow `design-tools:html-mockup` on a background `task-runner:haiku-worker` subagent.
- If a progress-ledger plugin is installed, batch confirmed state updates into existing Bash calls rather than issuing dummy work.

## Cheaper loops, same reviews
- Implementer brief ends with a self-check before reporting DONE: run the tests, tick every spec item, read its own `git diff`, fix what it finds. Missing self-check evidence on a code diff goes in the review brief, never a reply. For docs/test-case tasks without review, request missing substantive verification in one reply; accept equivalent self-check evidence.
- Review after the self-check: docs, notes and test cases only → the self-check is enough, main checks `git diff --stat`; every code diff → review the diff with row `review` (`<id>-review`) when Hydrogen/Luna/DeepSeek wrote it, with row `cross` (`<id>-cross`) when Neon wrote it (spec, plan, or a `critical`/`escalate` diff).
- Review brief carries the `base..HEAD` range, the spec/plan path and the changed-file list, so the reviewer does not explore the repo.
- Fix and re-review rounds continue the same session: `task reply <impl-id> "<findings>"` for the fix, `task reply <review-id> "fixed in <sha>, re-check"` for the re-review. A new task id only after the reply limit. Claude mode: `SendMessage` to the same agent instead of a new `Agent`.
Main stays thin: hand artifacts over as file paths, read reports not diffs, never write the code itself.
- Search before reading (`git grep -n`, `-l`) to find the right file and spot, then read whatever the brief needs to be right.
- Use `git diff --stat` / `git log --oneline -n 10` for worker results; the reviewer reads the full diff.

## Limits
- At most 2 `task reply` per task.
- FAIL: except for `killed: stall` below, escalate once with a NEW id (`<id>-<new model short>`, e.g. `fix-login-crash-neon`): the next CLI in row order (code/mechanical/deep: Hydrogen → Luna → DeepSeek; search/inventory: Luna → DeepSeek → Hydrogen low; implementer build/test FAIL: Neon high (`<id>-neon`, row `escalate`) → Sol `high` → DeepSeek; review FAIL: Neon medium → Sol `medium` → DeepSeek; cross FAIL: Carbon low → Sol `medium` → DeepSeek). The new brief carries the error and the evidence. A second FAIL: stop and tell the user.
- QUOTA: stop and ask the user with options (check `task quota` first), never switch on your own: **A** another CLI still has quota → `task off <this one>` and rerun the brief; **B** all out → `task off` all three and rerun on the matching Claude agent; **C** pause until the reset (time from `task quota`).
- Switches: `task workers` lists model and CLI state; `task off <name>` and `task on <name>` persist it for any CLI (`codex`, `opencode`, `gemini`, `perch`, `relay`) or model alias (`luna`, `sol`, `chatanywhere`, `deepseek-free`, `deepseek`, `perch-deepseek`, `relay-sonnet`, `relay-haiku`, `relay-opus`, `hydrogen-low`, `hydrogen`, `carbon`, `neon-medium`, `neon`, `sonnet`). Turning a CLI off disables all its models. Off models follow the row order; all-off and pinned-off starts block.
- Never re-dispatch work whose result you have not read.

## Briefs
- Project facts (build/test commands, hosts, deploy scripts, protected units) come from the project's own `CLAUDE.md`, `AGENTS.md` or runbook; the brief points the worker there and does not copy them.
- Never put secret values in a brief; name the file or key instead.

## Watchdog limits

Every brief states an estimated duration. For commands over 2 minutes, write output to a log passed with repeatable `--watch` and print progress at least every 60 seconds.

Default `--stall`: 180 seconds for Luna and DeepSeek; 300 seconds for Sol, Hydrogen (including Hydrogen low/high), Carbon (low/high), and Neon (medium/high); 900 seconds for Perch. Start timeout defaults to 1800 seconds; reply timeout defaults to half the start timeout. An active command gets `--cmd-stall 1800` seconds without CPU, child, file, or watched-log activity before it is killed.

| Task | normal | `--timeout` |
|---|---:|---:|
| ssh check | <1m | 3m |
| search / read code | 1-5m | 10m |
| review diff | 2-8m | 15m |
| small fix + tests | 2-7m | 15m |
| feature + full suite | 10-25m | 40m |
| Flutter/Android build | 3-8m | 15m (first build 25m) |
| iOS archive | 5-12m | 25m |
| hard bug (row `escalate`) | 30-100m | 7200 |
| coordinator (row `coordinate`) | 15–45m | --timeout 3600 (wave sum × 1.5, up to 7200) |
| deploy restart/migrate | 1-3m | 8m |
| deploy image build | 5-10m | 20m |
| long script (sweep/crawl/export) | items × per-item | estimate ×1.5 + `--watch <script log>` (required) |
| multi-step | sum | sum |

The table is a starting point, not a rule. Size `--timeout`, `--stall` and `--cmd-stall` to the task: scale up for a large repo, cold cache or first build, a slow host or rate-limited site, a high-effort model; scale down for a tiny known change. Base it on evidence (item count, a previous run's time in `task list`, the project's own timings) and write the chosen values plus a one-line reason in the brief (e.g. `limits: timeout 30m, stall 300s — first Gradle build, no cache`). Keep a hard cap: never omit `--timeout`, and stay within ~2× your estimate.

A `FAIL` beginning `killed: stall` is a watchdog limit, not a model failure. Check `partial:` and `files:`, then rerun once with corrected limits and/or `--watch`, resuming from partial output when supported. Do not escalate. A second stall kill means stop and ask the user.
