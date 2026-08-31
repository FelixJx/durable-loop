#!/usr/bin/env python3
#
# protect_contracts.py — PreToolUse hook: block in-flight edits to loop contracts.
#
# WHY (v3): done.criteria.md and task.md live in .scratch/ — nothing stopped the
# actor session from loosening its own acceptance criteria mid-loop and then
# running verify_done.sh against the weakened file. "Don't edit the criteria
# while running" was a prompt-level instruction, and prompt-level instructions
# are advisory. Same principle as "the agent fixing code must not edit the
# tests that check it" — enforced, not urged.
#
# This is the FRONT layer (block at write time, with a self-explanatory reason
# so the agent doesn't try to route around it). verify_done.sh's hash gate is
# the BACKSTOP layer (deterministic, catches anything that got through).
#
# Hook: PreToolUse, matcher "Write|Edit" (install-time matcher, see SKILL.md)
# stdin (Claude Code PreToolUse protocol):
#   {"session_id","transcript_path","cwd","hook_event_name",
#    "tool_name","tool_input":{"file_path","content" | "oldText","newText",...}}
# Exit codes: 0 = allow, 2 = block (reason on stderr goes back to the model).
#
# Blocking logic (precise, not blanket):
#   Compute what the file WOULD contain after this Write/Edit.
#   If that content's sha256 equals checkpoint.contracts.<field>, it's a no-op
#   rewrite -> ALLOW. Only writes that actually CHANGE a locked contract block.
#
# Fail-open cases (never interfere with unrelated sessions):
#   - no discoverable .scratch/<feature>/ (mirrors observe/checkpoint discover)
#   - checkpoint missing/unreadable, contracts not locked, or status not live
#   - target file is not one of the two contract files
#   - any internal error
#
# Legitimate change path (printed in the block reason):
#   stop loop -> write ADR in decisions.log -> update checkpoint.contracts
#   hashes manually -> resume.

import hashlib
import json
import os
import sys
from pathlib import Path

CONTRACT_FILES = {
    "task.md": "task_md_sha256",
    "done.criteria.md": "done_criteria_sha256",
}
LIVE_STATUSES = {"running", "paused_for_approval", "failed", "over_budget", "thrashing"}


def read_stdin() -> dict:
    raw = sys.stdin.read()
    if not raw.strip():
        return {}
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {}


def discover_checkpoint(cwd: str):
    """Return the single active feature's dir, or None. Mirrors observe.py."""
    feature = os.environ.get("DURABLE_LOOP_FEATURE")
    if feature:
        return Path(cwd) / ".scratch" / feature
    cur = Path(cwd).resolve()
    for candidate in [cur, *cur.parents]:
        scratch = candidate / ".scratch"
        if not scratch.is_dir():
            continue
        cps = list(scratch.glob("*/checkpoint.json"))
        if len(cps) == 1:
            return cps[0].parent
        if len(cps) > 1:
            return None  # ambiguous — fail open
    return None


def resulting_content(path: Path, tool: str, ti: dict):
    """What the file would contain after this tool call, or None if unknowable."""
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
            return current  # edit wouldn't apply; can't change the contract
        return current.replace(old, new, 1)
    return None  # unknown tool — fail open


def main() -> int:
    ev = read_stdin()
    cwd = ev.get("cwd") or os.getcwd()
    tool = ev.get("tool_name", "")
    ti = ev.get("tool_input") or {}
    target = ti.get("file_path") or ti.get("path") or ""
    if not target:
        return 0

    name = os.path.basename(target)
    if name not in CONTRACT_FILES:
        return 0
    fdir = discover_checkpoint(cwd)
    if fdir is None or not target.startswith(str(fdir)):
        # contract-looking filename but not inside the active feature dir -> allow
        try:
            resolved = Path(target).resolve()
            if not str(resolved).startswith(str(fdir.resolve()) if fdir else "###"):
                return 0
        except OSError:
            return 0

    cp_path = fdir / "checkpoint.json"
    try:
        cp = json.loads(cp_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return 0  # no readable checkpoint — fail open
    if cp.get("status") not in LIVE_STATUSES:
        return 0  # loop not live (fresh/completed/…) — editing is allowed
    contracts = cp.get("contracts") or {}
    if not contracts.get("locked"):
        return 0  # pre-lock (human still drafting) — allowed

    expected = contracts.get(CONTRACT_FILES[name]) or ""
    if not expected:
        return 0
    future = resulting_content(Path(target), tool, ti)
    if future is None:
        # Cannot compute the outcome — be safe and block, with the reason.
        print(
            f"BLOCKED: {name} is a locked loop contract (status={cp.get('status')}). "
            "The loop's acceptance criteria cannot be changed in-flight. "
            "Legitimate path: stop the loop, write an ADR in decisions.log, "
            "update checkpoint.contracts hashes manually, then resume.",
            file=sys.stderr,
        )
        return 2
    if hashlib.sha256(future.encode("utf-8")).hexdigest() == expected:
        return 0  # content-identical rewrite — harmless

    print(
        f"BLOCKED: this edit changes {name}, a contract locked at loop start "
        "(checkpoint.contracts). The actor must not loosen its own acceptance "
        "criteria mid-run. Legitimate path: stop the loop, write an ADR in "
        "decisions.log, update checkpoint.contracts hashes manually, then resume.",
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # noqa: BLE001 — gate hook must fail open on bugs
        print(f"[protect_contracts] fail-open: {exc}", file=sys.stderr)
        sys.exit(0)
