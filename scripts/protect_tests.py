#!/usr/bin/env python3
#
# protect_tests.py — PreToolUse hook: block in-flight edits to frozen test files.
#
# WHY (v4): this is the playbook's Rule 2, enforced literally — "the agent fixing
# code must not edit the tests that check it". v3 only locked task.md and
# done.criteria.md and described that as satisfying Rule 2. It does not: with a
# criterion like `pytest --cov-fail-under=80`, the actor can edit the tests until
# green while both contract hashes stay intact, and verify_done.sh reports DONE.
#
# This is the FRONT layer (block at write time with a self-explanatory reason).
# verify_done.sh's test-baseline check is the BACKSTOP layer (deterministic,
# catches anything written through a path this hook does not see, e.g. a shell
# redirect). Same two-layer shape as protect_contracts.py.
#
# The baseline lives in checkpoint.contracts.tests.frozen, written by
# lock_contracts.py at loop start. Semantics:
#   - path in frozen{} and content would change  -> BLOCK
#   - path in frozen{} and content identical     -> allow (no-op rewrite)
#   - path not in frozen{} (a NEW test file)     -> allow (adding tests is fine)
#   - path listed in contracts.tests.exempt      -> allow (declared in task.md 范围)
#
# Hook: PreToolUse, matcher "Write|Edit"
# Exit codes: 0 = allow, 2 = block (stderr reason goes back to the model).
#
# Fail-open in every ambiguous case — a gate hook must never wedge an unrelated
# session: no discoverable feature dir, unreadable/unlocked checkpoint, loop not
# live, no test baseline (pre-v4 checkpoint), or any internal error.

import hashlib
import json
import os
import sys
from pathlib import Path

LIVE_STATUSES = {"running", "paused_for_approval", "failed", "over_budget", "thrashing"}


def read_stdin() -> dict:
    raw = sys.stdin.read()
    if not raw.strip():
        return {}
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {}


def discover_feature_dir(cwd: str):
    """Single active feature dir, or None. Mirrors observe/checkpoint/contracts."""
    feature = os.environ.get("DURABLE_LOOP_FEATURE")
    if feature:
        candidate = Path(cwd) / ".scratch" / feature
        return candidate if candidate.is_dir() else None
    cur = Path(cwd).resolve()
    for parent in [cur, *cur.parents]:
        scratch = parent / ".scratch"
        if not scratch.is_dir():
            continue
        cps = list(scratch.glob("*/checkpoint.json"))
        if len(cps) == 1:
            return cps[0].parent
        if len(cps) > 1:
            return None  # ambiguous — fail open
    return None


def resulting_content(path: Path, tool: str, ti: dict):
    """What the file would contain after this call, or None if unknowable."""
    if tool == "Write":
        content = ti.get("content")
        return content if isinstance(content, str) else None
    if tool == "Edit":
        old, new = ti.get("oldText"), ti.get("newText")
        if not isinstance(old, str) or not isinstance(new, str):
            return None
        try:
            current = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return None
        if old not in current:
            return current  # edit would not apply
        replace_all = bool(ti.get("replace_all"))
        return current.replace(old, new) if replace_all else current.replace(old, new, 1)
    return None


def main() -> int:
    ev = read_stdin()
    cwd = ev.get("cwd") or os.getcwd()
    tool = ev.get("tool_name", "")
    ti = ev.get("tool_input") or {}
    target = ti.get("file_path") or ti.get("path") or ""
    if not target:
        return 0

    fdir = discover_feature_dir(cwd)
    if fdir is None:
        return 0
    project_root = fdir.parent.parent  # .scratch/<feature> -> project root

    try:
        cp = json.loads((fdir / "checkpoint.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return 0
    if cp.get("status") not in LIVE_STATUSES:
        return 0  # loop not live — normal editing
    contracts = cp.get("contracts") or {}
    if not contracts.get("locked"):
        return 0
    tests = contracts.get("tests") or {}
    frozen = tests.get("frozen") or {}
    if not frozen:
        return 0  # pre-v4 checkpoint, or nothing to protect

    try:
        rel = str(Path(target).resolve().relative_to(project_root.resolve()))
    except (ValueError, OSError):
        return 0  # outside the project — not ours to police

    expected = frozen.get(rel)
    if expected is None:
        return 0  # new test file, or not a test file at all — allowed

    future = resulting_content(Path(target), tool, ti)
    if future is not None:
        if hashlib.sha256(future.encode("utf-8")).hexdigest() == expected:
            return 0  # content-identical rewrite — harmless

    print(
        f"BLOCKED: {rel} is a test file frozen at loop start (checkpoint.contracts.tests).\n"
        "  The agent fixing code must not edit the tests that check it — a test that\n"
        "  existed before the fix and that you cannot modify is the only evidence the\n"
        "  bug is actually gone.\n"
        "  Allowed instead: ADD a new test file (new paths are never blocked).\n"
        "  If this loop's job genuinely is to change this test, that path must be named\n"
        "  in task.md's 范围 section — which means: stop the loop, write an ADR in\n"
        "  decisions.log, update task.md, re-run lock_contracts.py --relock, then resume.",
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # noqa: BLE001 — a gate hook must fail open on its own bugs
        print(f"[protect_tests] fail-open: {exc}", file=sys.stderr)
        sys.exit(0)
