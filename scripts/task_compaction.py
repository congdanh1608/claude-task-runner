#!/usr/bin/env python3
"""Per-adapter compaction config and Gemini pre-reply compact helpers.

Empirical live probes (2026-12-03):
- Gemini `agy conversations compact` A/B probe (`agy 1.5.23`, `gemini-4-hydrogen-low`,
  251,007-byte turn-1 fixture truncated by agy after `entry_1684`; throwaway probe IDs
  deleted afterwards):
  - Turn 1: Probe A `input_tokens=91971`, `dt=7.52s`; Probe B `input_tokens=91970`, `dt=6.76s`.
  - `agy conversations compact --dry-run <A>` (rc=0, 0.75s) and `--yes <A>` (rc=0, 0.15s)
    both emitted: `No conversations to compact. Skipping 1 conversation(s) modified in the last 10m0s.`
  - Turn 2: Probe A `input_tokens=94544` (`cache_read_tokens=89922`, step delta `2573`, `dt=5.00s`);
    Probe B `input_tokens=94384` (`cache_read_tokens=89921`, step delta `2414`, `dt=6.30s`);
    remaining quota unchanged (`84%` weekly, `78%` 5h).
  - Result: `GEMINI_NATIVE_COMPACT_CONFIRMED = False` (10m0s cooldown prevents pre-reply
    compaction on active sessions; Gemini relies on warning + fresh-session rollover).
- OpenCode `v2.0.25` (`opencode api model.list`; throwaway probe sessions deleted):
  - `opencode-go/deepseek-v4.1-flash`: `limit={"context": 1000000, "output": 384000}` ->
    target `250000`, `buffer=750000`, `keep.tokens=15000` (`opencode-go` monthly quota hit
    during probe; `limit` verified via `model.list`).
  - `opencode/deepseek-v4.1-flash-free`: `limit={"context": 200000, "output": 32000}` ->
    target `160000` (80% of 200k), `buffer=40000`, `keep.tokens=15000` (2-turn `--standalone`
    smoke succeeded).
"""

import json
import os
import subprocess
import threading

DEFAULT_COMPACT_TOKENS = 250000
OPENCODE_KEEP_TOKENS = 15000
GEMINI_NATIVE_COMPACT_CONFIRMED = False
RELAY_AUTOCOMPACT_TOKENS = {"relay-haiku": 160000}

OPENCODE_MODEL_CONTEXT_LIMITS = {
    "deepseek": 1000000,
    "opencode-go/deepseek-v4.1-flash": 1000000,
    "deepseek-free": 200000,
    "opencode/deepseek-v4.1-flash-free": 200000,
}


def relay_autocompact_tokens(alias):
    """Return Claude `--autocompact` token limit for a relay model alias."""
    return RELAY_AUTOCOMPACT_TOKENS.get(alias, DEFAULT_COMPACT_TOKENS)


def codex_compact_limit(alias=None):
    """Return Codex `model_auto_compact_token_limit` for a Codex model alias."""
    if alias == "chatanywhere":
        return 217600
    return DEFAULT_COMPACT_TOKENS


def opencode_compaction_env(model_or_alias=None, context_limit=None):
    """Return `(OPENCODE_CONFIG_CONTENT dict, unknown_window_warning)` for OpenCode."""
    limit = context_limit if context_limit is not None else OPENCODE_MODEL_CONTEXT_LIMITS.get(model_or_alias)
    if not isinstance(limit, int) or isinstance(limit, bool) or limit <= 0:
        return {"compaction": {"auto": True}}, True
    target = min(DEFAULT_COMPACT_TOKENS, int(limit * 0.80))
    buffer = limit - target
    if buffer <= 0 or (limit - buffer) <= OPENCODE_KEEP_TOKENS:
        return {"compaction": {"auto": True}}, True
    return {
        "compaction": {
            "auto": True,
            "buffer": buffer,
            "keep": {"tokens": OPENCODE_KEEP_TOKENS},
        }
    }, False


def _read_v1_perch_settings(user_home):
    """Shallow-copy readable v1 Perch settings from `<user_home>/.perch/cli-settings.json`."""
    path = os.path.join(user_home, ".perch", "cli-settings.json")
    try:
        with open(path) as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    ver = data.get("version")
    if isinstance(ver, bool) or ver != 1:
        return {}
    return dict(data)


def ensure_perch_settings_dir(workers_dir, user_home=None):
    """Materialize `<workers_dir>/perch-settings/cli-settings.json` atomically at 80%."""
    home = user_home if user_home is not None else os.path.expanduser("~")
    payload = _read_v1_perch_settings(home)
    payload["version"] = 1
    payload["autoCompactPercent"] = 80

    settings_dir = os.path.join(workers_dir, "perch-settings")
    os.makedirs(settings_dir, exist_ok=True)
    target = os.path.join(settings_dir, "cli-settings.json")
    tmp = "%s.%d.%d.tmp" % (target, os.getpid(), threading.get_ident())
    try:
        with open(tmp, "w") as handle:
            json.dump(payload, handle, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return settings_dir


def _run_agy_compact(flag, session, enabled=None, runner=None, timeout=60):
    """Invoke `agy conversations compact <flag> <session>` only when enabled."""
    is_enabled = GEMINI_NATIVE_COMPACT_CONFIRMED if enabled is None else bool(enabled)
    if not is_enabled or not session:
        return False
    run_fn = runner if runner is not None else subprocess.run
    try:
        result = run_fn(
            ["agy", "conversations", "compact", flag, session],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def gemini_pre_reply_compact(session, enabled=None, runner=None, timeout=60):
    """Compact an idle Gemini conversation before reply when native compaction is enabled."""
    return _run_agy_compact("--yes", session, enabled=enabled, runner=runner, timeout=timeout)


def gemini_cleanup_backups(session, enabled=None, runner=None, timeout=60):
    """Delete pre-compact backups for a Gemini conversation when enabled."""
    return _run_agy_compact("--delete-backups", session, enabled=enabled, runner=runner, timeout=timeout)


ROLLOVER_MAX_BYTES = 8000
_WORKER_KINDS = frozenset({"codex", "opencode", "perch", "relay", "gemini"})
_COMPACTION_THRESHOLDS = {
    "sonnet": 160000,
    "relay-haiku": 160000,
    "deepseek-free": 160000,
    "opencode/deepseek-v4.1-flash-free": 160000,
    "chatanywhere": 217600,
    "perch-deepseek": 209715,
    "deepseek": DEFAULT_COMPACT_TOKENS,
    "opencode-go/deepseek-v4.1-flash": DEFAULT_COMPACT_TOKENS,
}


def compaction_threshold(alias=None, worker=None):
    """Return compaction token threshold for a model alias (or `(worker, alias)`)."""
    target = worker if alias in _WORKER_KINDS and worker is not None else alias
    return _COMPACTION_THRESHOLDS.get(target, DEFAULT_COMPACT_TOKENS)


def _int_or_none(value):
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _structured_event_tokens(worker, event):
    """Extract cumulative structured input tokens from one worker JSON event, or None."""
    if worker == "codex" and event.get("type") == "turn.completed":
        usage = event.get("usage")
        if isinstance(usage, dict):
            return _int_or_none(usage.get("input_tokens"))
    elif worker == "opencode":
        part = event.get("part")
        tokens = part.get("tokens") if isinstance(part, dict) else None
        if not isinstance(tokens, dict):
            tokens = event.get("tokens")
        if isinstance(tokens, dict):
            inp = _int_or_none(tokens.get("input"))
            if inp is not None:
                cache = tokens.get("cache")
                cached = _int_or_none(cache.get("read")) if isinstance(cache, dict) else 0
                return inp + (cached or 0)
    elif worker == "relay":
        usage = event.get("usage")
        if isinstance(usage, dict):
            return _int_or_none(usage.get("input_tokens"))
    elif worker == "gemini":
        result = event.get("result") if event.get("event") == "result" else None
        usage = result.get("usage") if isinstance(result, dict) else event.get("usage")
        if isinstance(usage, dict):
            inp = _int_or_none(usage.get("input_tokens"))
            if inp is not None and inp > 0:
                return inp
    return None


def _payload_bytes(value):
    if isinstance(value, str):
        return len(value.encode("utf-8"))
    if isinstance(value, (dict, list)):
        return len(json.dumps(value).encode("utf-8"))
    return 0


def _agy_tool_output_bytes(event):
    """Return UTF-8 byte count of tool-output payloads in an agy event."""
    if event.get("type") == "tool_output":
        return _payload_bytes(event.get("output") or event.get("tool_output"))
    if event.get("event") != "step_update" or not isinstance(event.get("step_update"), dict):
        return 0
    step = event["step_update"]
    if step.get("step_type") != "tool" and not step.get("tool_name"):
        return 0
    for key in ("output", "tool_output", "result", "content", "text", "text_delta"):
        if key in step and step[key] is not None:
            return _payload_bytes(step[key])
    return 0


def _agy_result_text_bytes(event):
    if event.get("event") != "result" or not isinstance(event.get("result"), dict):
        return 0
    result = event["result"]
    if str(result.get("status", "")).upper() == "SUCCESS" and isinstance(result.get("response"), str):
        return len(result["response"].encode("utf-8"))
    return 0


def _read_slice(path, offset):
    if not path:
        return b""
    try:
        with open(path, "rb") as handle:
            handle.seek(max(0, int(offset or 0)))
            return handle.read()
    except OSError:
        return b""


def estimate_session_tokens(worker, raw_log_path, session_log_start=0, prompt_path=None, prompt_bytes=0):
    """Estimate current-session tokens strictly from `session_log_start`."""
    raw_bytes = _read_slice(raw_log_path, session_log_start)
    events = []
    for line in raw_bytes.decode("utf-8", "replace").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict):
            events.append(event)

    structured = [tok for tok in (_structured_event_tokens(worker, ev) for ev in events) if tok is not None]
    if structured:
        return max(structured)

    total_prompt_bytes = max(0, int(prompt_bytes or 0))
    if total_prompt_bytes == 0 and prompt_path:
        try:
            total_prompt_bytes = os.path.getsize(prompt_path)
        except OSError:
            total_prompt_bytes = 0

    if worker == "gemini":
        # Exclude duplicate step_update text_delta bytes; count prompt + tool outputs + final agy_result once.
        tool_bytes = sum(_agy_tool_output_bytes(ev) for ev in events)
        result_bytes = sum(_agy_result_text_bytes(ev) for ev in events)
        return (total_prompt_bytes + tool_bytes + result_bytes) // 4

    return (total_prompt_bytes + len(raw_bytes)) // 4


def format_compaction_warning(worker, task_id, limit):
    """Return standardized stderr warning line for adapters without native compaction."""
    return "WARN: %s session %s exceeded %s est. tokens without native compaction" % (
        worker, task_id, limit
    )


def _utf8_len(text):
    return len(text.encode("utf-8"))


def _truncate_utf8(text, max_bytes, suffix="...[truncated]"):
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    if max_bytes <= 0:
        return ""
    suf_bytes = suffix.encode("utf-8")
    if max_bytes <= len(suf_bytes):
        return encoded[:max_bytes].decode("utf-8", "ignore")
    cut = max_bytes - len(suf_bytes)
    return encoded[:cut].decode("utf-8", "ignore") + suffix


def _read_brief_text(reg):
    brief_path = reg.get("brief_path") if isinstance(reg, dict) else None
    if not isinstance(brief_path, str) or not brief_path:
        return "original brief unavailable"
    try:
        with open(brief_path, encoding="utf-8", errors="replace") as handle:
            text = handle.read().strip()
    except OSError:
        return "original brief unavailable"
    return text or "original brief unavailable"


def _format_single_report(index, report):
    lines = ["Turn %d:" % index, "STATE: %s" % (report.get("state") or "UNKNOWN")]
    for key, label in (("answer", "ANSWER"), ("evidence", "EVIDENCE"), ("missing", "MISSING")):
        val = (report.get(key) or "").strip()
        if val:
            lines.append("%s: %s" % (label, val))
    return "\n".join(lines)


def _format_report_blocks(reg):
    runs = (reg.get("runs") or []) if isinstance(reg, dict) else []
    blocks = [
        _format_single_report(index, run["report"])
        for index, run in enumerate(runs, 1)
        if isinstance(run, dict) and isinstance(run.get("report"), dict)
    ]
    if not blocks and isinstance(reg, dict) and isinstance(reg.get("report"), dict):
        blocks.append(_format_single_report(1, reg["report"]))
    return blocks


def _git_summary(workdir):
    if not workdir or not os.path.isdir(workdir):
        return ""
    sections = []
    for label, args in (("git status --short", ["status", "--short"]), ("git diff --stat", ["diff", "--stat"])):
        try:
            res = subprocess.run(["git", "-C", workdir, *args], capture_output=True, text=True, timeout=5)
        except (OSError, subprocess.SubprocessError):
            continue
        if res.returncode == 0 and res.stdout.strip():
            sections.append("%s:\n%s" % (label, res.stdout.strip()))
    return "\n\n".join(sections)


def build_rollover_preamble(reg, reply_message, workdir=None, max_bytes=ROLLOVER_MAX_BYTES):
    """Build deterministic <= 2,000-token (<= 8,000 UTF-8 byte) fresh-session rollover preamble."""
    target_dir = workdir or (reg.get("worktree") or reg.get("cwd") if isinstance(reg, dict) else None)
    brief_text = _read_brief_text(reg)
    report_blocks = _format_report_blocks(reg)
    git_text = _git_summary(target_dir)
    reply_text = (reply_message or "").strip()

    reply_section = "[New Reply]\n%s" % reply_text
    header = "[Session Rollover Summary]"
    fixed_cost = _utf8_len(header + "\n\n" + reply_section)
    if fixed_cost >= max_bytes:
        return _truncate_utf8(header + "\n\n" + reply_section, max_bytes)

    budget = max_bytes - fixed_cost
    chosen = []

    # 1. Prioritize most recent turn reports while reserving separator and brief/workspace room
    if report_blocks and budget > 64:
        rep_header = "[Prior Turns]\n"
        rep_budget = min(budget - 2, max(budget // 2, budget - 1024))
        kept = []
        used = _utf8_len(rep_header)
        for block in reversed(report_blocks):
            sep = 2 if kept else 0
            cost = _utf8_len(block) + sep
            if used + cost <= rep_budget:
                kept.append(block)
                used += cost
            elif not kept and rep_budget > _utf8_len(rep_header) + 32:
                kept.append(_truncate_utf8(block, rep_budget - _utf8_len(rep_header)))
                break
            else:
                break
        if kept:
            sec = rep_header + "\n\n".join(reversed(kept))
            chosen.append(sec)
            budget -= _utf8_len("\n\n" + sec)

    # 2. Add bounded git status/diff summary
    if git_text and budget > 64:
        git_prefix = "[Workspace]\n"
        git_limit = min(budget - 2, max(512, budget // 2))
        sec = _truncate_utf8(git_prefix + git_text, git_limit)
        if _utf8_len("\n\n" + sec) <= budget:
            chosen.append(sec)
            budget -= _utf8_len("\n\n" + sec)

    # 3. Add original brief (or unavailable marker) in remaining budget
    if budget > 32:
        brief_prefix = "[Original Brief]\n"
        sec = _truncate_utf8(brief_prefix + brief_text, budget - 2)
        if sec:
            chosen.insert(0, sec)

    parts = [header] + chosen + [reply_section]
    output = "\n\n".join(parts)
    if _utf8_len(output) > max_bytes:
        return _truncate_utf8(output, max_bytes)
    return output
