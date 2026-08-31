#!/usr/bin/env python3
#
# record_judge.py — v4: the ONLY sanctioned way to record an independent JUDGE verdict.
#
# WHY (v4): in v3 the terminal gate was "an independent evaluator appends
# 'JUDGE: PASS' to decisions.log". Nothing enforced independence. decisions.log
# was not in protect_contracts.py's protected set and verify_done.sh never
# checked who wrote the line, so a single `echo "JUDGE: PASS" >> decisions.log`
# from the actor session completed its own self-approval. That is Rule 1
# ("the context that writes the code must not approve the code") failing at the
# implementation layer while the documentation claimed it held.
#
# What this script adds:
#   1. ROLE GATE — refuses unless DURABLE_LOOP_ROLE=evaluator is set. Weak on its
#      own (an actor with shell access can export it), but it converts silent
#      accidental self-approval into a deliberate, logged act: the export shows
#      up in session.log via the PostToolUse observe hook.
#   2. DIFF BINDING — the real teeth. Every verdict is bound to a fingerprint of
#      the working tree at judging time. verify_done.sh only honours verdicts whose
#      fingerprint matches the CURRENT tree, so a forged PASS is invalidated by the
#      actor's very next edit. To exploit it, forgery must be the literal last
#      action of the run, immediately before verification — narrow and forensically
#      obvious rather than a routine shortcut.
#   3. QUORUM — verdicts are per-lens files, so verify_done.sh can require N
#      independent judges rather than one line of text.
#
# Honest limitation, stated rather than papered over: on one machine, with one
# agent holding shell access, this is deterrence plus detection — not prevention.
# The v4 workflow path (workflows/durable-loop.workflow.js) closes it structurally:
# there, judge verdicts are return values of separate agent() calls that the actor
# never touches, and this file is not on the trust path at all.
#
# Usage:
#   DURABLE_LOOP_ROLE=evaluator record_judge.py <feature> [project_dir] \
#       --lens <name> --verdict PASS|FAIL [--reason "..."]
#
# Exit codes: 0 recorded, 1 refused, 2 usage error.

import argparse
import hashlib
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

IGNORE_PREFIXES = (".scratch/", "loops/")


def run_git(root: Path, *args):
    try:
        out = subprocess.run(["git", "-C", str(root), *args],
                             capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout if out.returncode == 0 else None


def diff_fingerprint(root: Path):
    """Stable hash of everything the judge could have looked at.

    Covers tracked modifications (git diff HEAD) and untracked files (hashed by
    content), excluding the loop's own scratch/audit dirs — those change every
    iteration and would invalidate every verdict instantly.
    Returns (fingerprint, changed_files) or (None, []) outside a git repo.
    """
    if run_git(root, "rev-parse", "--is-inside-work-tree") is None:
        return None, []

    parts = []
    diff = run_git(root, "diff", "HEAD", "--", ".", ":(exclude).scratch", ":(exclude)loops")
    if diff is None:
        diff = run_git(root, "diff", "HEAD") or ""
    parts.append(diff)

    changed = []
    status = run_git(root, "status", "--porcelain=v1", "-uall") or ""
    for line in status.splitlines():
        if len(line) < 4:
            continue
        code, path = line[:2], line[3:].strip().strip('"')
        if " -> " in path:
            path = path.split(" -> ")[-1]
        if not path or path.startswith(IGNORE_PREFIXES):
            continue
        changed.append(path)
        if code.strip() == "??":
            fp = root / path
            try:
                parts.append(f"UNTRACKED {path} "
                             f"{hashlib.sha256(fp.read_bytes()).hexdigest()}")
            except OSError:
                parts.append(f"UNTRACKED {path} UNREADABLE")

    head = (run_git(root, "rev-parse", "HEAD") or "").strip()
    parts.append(f"HEAD {head}")
    blob = "\n".join(parts).encode("utf-8", errors="replace")
    return hashlib.sha256(blob).hexdigest(), sorted(set(changed))


def main() -> int:
    ap = argparse.ArgumentParser(description="Record an independent JUDGE verdict for a durable-loop run.")
    ap.add_argument("feature")
    ap.add_argument("project_dir", nargs="?", default=".")
    ap.add_argument("--lens", required=True,
                    help="what this judge examined, e.g. intent-fidelity / test-validity / scope")
    ap.add_argument("--verdict", required=True, choices=["PASS", "FAIL"])
    ap.add_argument("--reason", default="", help="required for FAIL, recommended for PASS")
    args = ap.parse_args()

    if os.environ.get("DURABLE_LOOP_ROLE") != "evaluator":
        print(
            "record_judge: REFUSED — DURABLE_LOOP_ROLE=evaluator is not set.\n"
            "  A JUDGE verdict must come from a context that did not write the code.\n"
            "  Open a fresh session whose only inputs are: the diff, task.md, and\n"
            "  done.criteria.md — no session.log, no decisions.log, no actor reasoning\n"
            "  (handing the actor's reasoning to the reviewer transmits its blind spots).\n"
            "  Then run this with DURABLE_LOOP_ROLE=evaluator in that session's env.",
            file=sys.stderr,
        )
        return 1

    if args.verdict == "FAIL" and not args.reason.strip():
        print("record_judge: REFUSED — --reason is mandatory for a FAIL verdict.", file=sys.stderr)
        return 2

    if "/" in args.feature or " " in args.feature:
        print(f"record_judge: invalid feature name '{args.feature}'", file=sys.stderr)
        return 2
    lens = "".join(c if (c.isalnum() or c in "-_") else "-" for c in args.lens)[:60]
    if not lens:
        print("record_judge: --lens must contain alphanumeric characters", file=sys.stderr)
        return 2

    root = Path(args.project_dir).resolve()
    fdir = root / ".scratch" / args.feature
    if not fdir.is_dir():
        print(f"record_judge: feature dir not found: {fdir}", file=sys.stderr)
        return 2

    fingerprint, changed = diff_fingerprint(root)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    record = {
        "lens": lens,
        "verdict": args.verdict,
        "reason": args.reason.strip(),
        "diff_fingerprint": fingerprint,
        "changed_files": changed,
        "recorded_at": now,
        "recorded_by_session": os.environ.get("CLAUDE_SESSION_ID", ""),
    }

    jdir = fdir / "judge"
    jdir.mkdir(exist_ok=True)
    out = jdir / f"{lens}.json"
    tmp = out.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(out)

    # Mirror into decisions.log for human-readable audit continuity with v3.
    with (fdir / "decisions.log").open("a", encoding="utf-8") as fh:
        short = (fingerprint or "nogit")[:12]
        fh.write(f"{now} JUDGE: {args.verdict} (lens={lens}, diff={short}) "
                 f"{args.reason.strip()}\n")

    print(f"record_judge: recorded {args.verdict} for lens '{lens}'")
    print(f"  bound to diff fingerprint {(fingerprint or 'NONE (not a git repo)')[:16]}"
          f"{'…' if fingerprint else ''}  over {len(changed)} changed file(s)")
    if fingerprint is None:
        print("  [WARN] not a git repo — this verdict cannot be bound to a diff, so it")
        print("         cannot be invalidated by later edits. Treat it as weak evidence.")
    print(f"  -> {out}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
