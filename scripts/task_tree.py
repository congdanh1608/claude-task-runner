#!/usr/bin/env python3
"""Coordinator-worker (L1/L2) tree sidecar, locking, budget, and formatting helpers."""
import contextlib
import datetime
import fcntl
import json
import math
import os
import tempfile
import time
from typing import Callable, Dict, Iterable, List, Optional, Tuple

MAX_CONCURRENT_L2 = 4
MAX_TREE_TURNS = 12
TREE_QUOTA_FLOOR_PCT = 20
TREE_QUOTA_BUDGET_PCT = 15

_WAIT_EXIT_PRIORITY = (
    ("QUOTA", 4),
    ("FAIL", 1),
    ("NEED-INPUT", 3),
    ("DONE", 0),
)


def tree_path(state_dir: str, l1_id: str) -> str:
    """Return the non-.json sidecar path for an L1 coordinator tree."""
    return os.path.join(state_dir, f"{l1_id}.tree")


def tree_lock_path(state_dir: str, l1_id: str) -> str:
    """Return the flock lockfile path for an L1 coordinator tree."""
    return os.path.join(state_dir, f"{l1_id}.tree.lock")


@contextlib.contextmanager
def tree_lock(state_dir: str, l1_id: str):
    """Acquire an exclusive fcntl.flock on <l1-id>.tree.lock."""
    os.makedirs(state_dir, exist_ok=True)
    lock_file = tree_lock_path(state_dir, l1_id)
    handle = open(lock_file, "a+")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        finally:
            handle.close()


def write_tree_atomic(path: str, data: Dict[str, object]) -> None:
    """Atomically write JSON tree sidecar data with fsync + os.replace."""
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".tree.", dir=directory)
    try:
        with os.fdopen(fd, "w") as handle:
            json.dump(data, handle, indent=2, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def read_tree(state_dir: str, l1_id: str) -> Optional[Dict[str, object]]:
    """Read <l1-id>.tree sidecar if present and valid, else None."""
    path = tree_path(state_dir, l1_id)
    try:
        with open(path) as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _is_finite_number(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def init_tree(
    state_dir: str,
    l1_id: str,
    quota_reader: Optional[Callable[[str], Dict[str, Dict[str, object]]]] = None,
) -> Dict[str, object]:
    """Initialize and atomically persist <l1-id>.tree with turns_used=0 and quota_baseline."""
    baseline: Dict[str, Dict[str, float]] = {}
    if quota_reader is not None:
        for provider in ("gemini", "codex"):
            windows = quota_reader(provider) or {}
            snap = {
                win: float(info["left"])
                for win, info in windows.items()
                if isinstance(info, dict) and _is_finite_number(info.get("left"))
            }
            if snap:
                baseline[provider] = snap
    data: Dict[str, object] = {
        "l1_id": l1_id,
        "turns_used": 0,
        "quota_baseline": baseline,
    }
    write_tree_atomic(tree_path(state_dir, l1_id), data)
    return data


def children_of(
    state_dir: str,
    l1_id: str,
    refresh_fn: Optional[Callable[[Dict[str, object]], Dict[str, object]]] = None,
) -> List[Dict[str, object]]:
    """Return child task registries for l1_id ordered by started timestamp."""
    try:
        names = os.listdir(state_dir)
    except OSError:
        return []
    children: List[Dict[str, object]] = []
    for name in names:
        if not name.endswith(".json"):
            continue
        task_id = name[:-5]
        try:
            with open(os.path.join(state_dir, name)) as handle:
                reg = json.load(handle)
        except (OSError, ValueError):
            continue
        if not isinstance(reg, dict) or reg.get("id") != task_id:
            continue
        if reg.get("parent_id") != l1_id:
            continue
        if refresh_fn is not None:
            reg = refresh_fn(reg)
        children.append(reg)
    children.sort(key=lambda r: str(r.get("started") or ""))
    return children


def has_running_children(
    state_dir: str,
    l1_id: str,
    refresh_fn: Optional[Callable[[Dict[str, object]], Dict[str, object]]] = None,
) -> bool:
    """Return True iff at least one refreshed child of l1_id has state == 'RUNNING'."""
    return any(
        child.get("state") == "RUNNING"
        for child in children_of(state_dir, l1_id, refresh_fn=refresh_fn)
    )


def check_concurrency_and_turns(
    tree_data: Optional[Dict[str, object]],
    children: Iterable[Dict[str, object]],
    max_concurrent: int = MAX_CONCURRENT_L2,
    max_turns: int = MAX_TREE_TURNS,
) -> Tuple[Optional[str], str]:
    """Enforce L1 concurrency cap and tree turn budget; returns (reason_kind, message)."""
    active = sum(1 for child in children if child.get("state") == "RUNNING")
    if active >= max_concurrent:
        return "concurrency", f"L1 concurrency cap ({max_concurrent}) reached; wait for running L2 tasks first"
    turns_used = int((tree_data or {}).get("turns_used", 0))
    if turns_used >= max_turns:
        return "turns", f"tree turn budget ({max_turns}) reached"
    return None, ""


def _parse_epoch(value: object) -> Optional[float]:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, str) and value:
        try:
            return datetime.datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return None
    return None


def compute_l1_deadline(l1_reg: Dict[str, object]) -> Optional[float]:
    """Compute L1 deadline epoch from runs[-1]['started'] + runs[-1]['timeout']."""
    runs = l1_reg.get("runs")
    if not isinstance(runs, list) or not runs:
        return None
    last_run = runs[-1]
    if not isinstance(last_run, dict):
        return None
    started_epoch = _parse_epoch(last_run.get("started"))
    timeout = last_run.get("timeout")
    if started_epoch is None or not isinstance(timeout, (int, float)) or isinstance(timeout, bool):
        return None
    return started_epoch + float(timeout)


def clamp_child_timeout(requested: int, deadline: Optional[float], now: Optional[float] = None) -> int:
    """Clamp requested child timeout to remaining L1 deadline (at least 1s)."""
    if deadline is None:
        return int(requested)
    now_epoch = time.time() if now is None else float(now)
    return min(int(requested), max(1, int(deadline - now_epoch)))


def blocked_tree_providers(
    tree_data: Dict[str, object],
    quota_reader: Callable[[str], Dict[str, Dict[str, object]]],
    floor_pct: float = TREE_QUOTA_FLOOR_PCT,
    budget_pct: float = TREE_QUOTA_BUDGET_PCT,
) -> Dict[str, str]:
    """Evaluate per-window cache budgets independently; return {provider: reason} for blocked ones."""
    baseline = tree_data.setdefault("quota_baseline", {})
    if not isinstance(baseline, dict):
        baseline = {}
        tree_data["quota_baseline"] = baseline
    blocked: Dict[str, str] = {}
    for provider in ("gemini", "codex"):
        windows = quota_reader(provider) or {}
        if not windows:
            continue
        prov_base = baseline.get(provider)
        if not isinstance(prov_base, dict):
            prov_base = {}
            baseline[provider] = prov_base
        for win_name, info in windows.items():
            if not isinstance(info, dict) or not _is_finite_number(info.get("left")):
                continue
            left = float(info["left"])
            if info.get("reset"):
                prov_base[win_name] = 100.0
            elif win_name not in prov_base:
                prov_base[win_name] = left
            if left <= floor_pct:
                blocked[provider] = f"{provider} {win_name} quota at {left:.0f}% <= {floor_pct:.0f}% floor"
                break
            delta = float(prov_base[win_name]) - left
            if delta >= budget_pct:
                blocked[provider] = f"{provider} {win_name} tree delta {delta:.0f}% >= {budget_pct:.0f}% budget"
                break
    return blocked


def format_children_block(children: List[Dict[str, object]]) -> str:
    """Format the CHILDREN summary header and indented per-child lines."""
    if not children:
        return ""
    counts = {"DONE": 0, "RUNNING": 0, "FAIL": 0, "NEED-INPUT": 0, "QUOTA": 0}
    for child in children:
        state = str(child.get("state") or "FAIL")
        counts[state] = counts.get(state, 0) + 1
    parts = [
        f"{counts['DONE']} done",
        f"{counts['RUNNING']} running",
        f"{counts['FAIL']} fail",
    ]
    if counts["NEED-INPUT"]:
        parts.append(f"{counts['NEED-INPUT']} need-input")
    if counts["QUOTA"]:
        parts.append(f"{counts['QUOTA']} quota")
    lines = [f"CHILDREN ({len(children)}: {', '.join(parts)})"]
    for child in children:
        worker = child.get("worker") or "?"
        alias = child.get("alias") or child.get("model") or "?"
        cid = child.get("id") or "?"
        state = child.get("state") or "?"
        report = child.get("report") if isinstance(child.get("report"), dict) else {}
        answer = str(report.get("answer") or "").splitlines()
        first_line = answer[0].strip() if answer else ""
        lines.append(f"  {worker} - {alias} - {cid} | {state} | {first_line}")
    return "\n".join(lines)


def format_parent_line(reg: Dict[str, object]) -> str:
    """Format the PARENT line for depth-2 child tasks."""
    if reg.get("depth") == 2 and reg.get("parent_id"):
        return f"PARENT: {reg['parent_id']} (depth 2)"
    return ""


def aggregate_wait_exit_code(
    regs: Iterable[Dict[str, object]],
    timed_out: bool = False,
    any_mode: bool = False,
) -> int:
    """Compute Spec §5.3 exit code: 5 on timeout without --any, else 4 > 1 > 3 > 0 over completed targets."""
    if timed_out and not any_mode:
        return 5
    completed_states = {str(r.get("state")) for r in regs if r.get("state") != "RUNNING"}
    if not completed_states:
        return 5
    for state, code in _WAIT_EXIT_PRIORITY:
        if state in completed_states:
            return code
    return 1
