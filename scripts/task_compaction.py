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
    if not isinstance(data, dict) or data.get("version") != 1:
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
