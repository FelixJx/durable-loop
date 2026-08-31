#!/usr/bin/env python3
#
# lock_contracts.py — v4: lock the loop's contracts AND freeze the tests that check it.
#
# WHY (v4): v3 locked task.md + done.criteria.md, and SKILL.md described that as
# satisfying "the agent fixing code must not edit the tests that check it".
# It does not. That rule is about TEST FILES. With only the contracts locked,
# a done.criteria.md line like `pytest --cov-fail-under=80` is trivially gamed:
# the actor edits the test files until green, both contract hashes stay intact,
# verify_done.sh prints VERDICT: DONE. This script closes that hole by recording
# a sha256 baseline of every pre-existing test file at lock time.
#
# Freeze semantics (deliberate, not blanket):
#   - Pre-existing test files are FROZEN: editing or deleting them = tampering.
#   - NEW test files are always allowed. Adding tests strengthens the check;
#     the rule only forbids weakening it.
#   - Test paths explicitly named in task.md's "## 范围" section are EXEMPT —
#     that is how "this loop's job is to write tests" stays possible. The
#     exemption lives inside a hash-locked contract, so the actor cannot grant
#     itself one mid-run.
#
# Usage:
#   lock_contracts.py <feature> [project_dir] [--relock] [--json]
#
#   --relock   re-lock after a legitimate ADR-backed contract change
#              (refuses unless decisions.log mentions the change; see below)
#   --json     print the resulting contracts block as JSON (for orchestrators)
#
# Exit codes: 0 locked (or already locked, unchanged), 1 refused, 2 usage error.

import argparse
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

SKIP_DIRS = {
    ".git", ".scratch", "loops", "node_modules", "vendor", "dist", "build",
    "target", "__pycache__", ".venv", "venv", ".tox", ".next", ".cache",
    "site-packages", ".mypy_cache", ".pytest_cache", ".ruff_cache", "coverage",
}

# Test-file recognition. Broad on purpose: a missed test file is a hole in the
# freeze, an over-matched non-test file only costs a false "tampered" that the
# ADR path can resolve.
TEST_FILE_PATTERNS = [
    re.compile(r"^test_.*\.py$"),
    re.compile(r"^.*_test\.py$"),
    re.compile(r"^.*_test\.go$"),
    re.compile(r"^.*_test\.rb$"),
    re.compile(r"^.*[._](test|spec)\.(ts|tsx|js|jsx|mjs|cjs)$"),
    re.compile(r"^.*Test\.java$"),
    re.compile(r"^.*Tests?\.cs$"),
    re.compile(r"^.*_spec\.rb$"),
]
TEST_DIR_NAMES = {"tests", "test", "__tests__", "spec", "specs", "testing"}

CONTRACT_FILES = ("task.md", "done.criteria.md")
SCOPE_SECTION = re.compile(r"^##\s*(?:范围|Scope).*?$\n(.*?)(?=^##\s|\Z)", re.M | re.S)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def is_test_file(path: Path, root: Path) -> bool:
    """A file is a test if its name matches, or it lives under a test directory."""
    if any(p.match(path.name) for p in TEST_FILE_PATTERNS):
        return True
    try:
        rel_parts = path.relative_to(root).parts[:-1]
    except ValueError:
        return False
    return any(part.lower() in TEST_DIR_NAMES for part in rel_parts)


def parse_scope(task_md: Path):
    """Backtick-quoted paths from task.md's 范围 section — the exemption list."""
    if not task_md.exists():
        return []
    text = task_md.read_text(encoding="utf-8", errors="replace")
    m = SCOPE_SECTION.search(text)
    if not m:
        return []
    entries = [e.strip().strip(",;") for e in re.findall(r"`([^`\n]+)`", m.group(1))]
    # drop unfilled template placeholders like `<path/to/file1.py>`
    return [e for e in entries if e and not e.startswith("<")]


def is_exempt(rel_path: str, scope_entries) -> bool:
    for entry in scope_entries:
        e = entry.rstrip("/")
        if rel_path == e or rel_path.startswith(e + "/"):
            return True
    return False


def collect_tests(root: Path, scope_entries):
    """Return (frozen: {relpath: sha256}, exempt: [relpath])."""
    frozen, exempt = {}, []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
        for name in filenames:
            fp = Path(dirpath) / name
            if not is_test_file(fp, root):
                continue
            try:
                rel = str(fp.relative_to(root))
            except ValueError:
                continue
            if is_exempt(rel, scope_entries):
                exempt.append(rel)
                continue
            try:
                frozen[rel] = sha256_file(fp)
            except OSError:
                continue
    return frozen, sorted(exempt)


def atomic_write_json(path: Path, data) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def looks_like_template(text: str) -> bool:
    """Refuse to lock a contract that is still the shipped template.

    Two independent signals; either one is enough:
      - >=3 angle-bracket placeholders survived (the shipped templates are full of
        them; a real contract occasionally has one or two, e.g. a generic type).
      - fewer than 2 lines of actual body. Headings and blockquote guidance do not
        count as content — a file of nothing but section headers is an empty form.
    Deliberately lenient: a terse but real contract must lock without --allow-template,
    otherwise the gate trains people to pass that flag by reflex and stops gating.
    """
    body = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    placeholders = len(re.findall(r"<[^>\n]{1,80}>", body))
    meaningful = len([l for l in body.splitlines()
                      if l.strip() and not l.strip().startswith((">", "#"))])
    return placeholders >= 3 or meaningful < 2


def main() -> int:
    ap = argparse.ArgumentParser(description="Lock durable-loop contracts and freeze test baseline.")
    ap.add_argument("feature")
    ap.add_argument("project_dir", nargs="?", default=".")
    ap.add_argument("--relock", action="store_true",
                    help="re-lock after an ADR-backed contract change")
    ap.add_argument("--json", action="store_true", help="print contracts block as JSON")
    ap.add_argument("--allow-template", action="store_true",
                    help="lock even if a contract still looks like the template (not recommended)")
    args = ap.parse_args()

    if "/" in args.feature or " " in args.feature:
        print(f"lock_contracts: invalid feature name '{args.feature}'", file=sys.stderr)
        return 2

    root = Path(args.project_dir).resolve()
    fdir = root / ".scratch" / args.feature
    cp_path = fdir / "checkpoint.json"
    if not cp_path.exists():
        print(f"lock_contracts: checkpoint not found: {cp_path}\n"
              f"  Run init_loop.sh '{args.feature}' '{root}' first.", file=sys.stderr)
        return 2

    try:
        cp = json.loads(cp_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"lock_contracts: unreadable checkpoint: {exc}", file=sys.stderr)
        return 2

    contracts = cp.get("contracts") or {}
    if contracts.get("locked") and not args.relock:
        print("lock_contracts: contracts already locked at "
              f"{contracts.get('locked_at') or 'unknown time'} — nothing to do.")
        print("  To re-lock after a legitimate change: stop the loop, write an ADR in")
        print("  decisions.log, then re-run with --relock.")
        if args.json:
            print(json.dumps(contracts, ensure_ascii=False, indent=2))
        return 0

    if args.relock:
        dlog = fdir / "decisions.log"
        adr = dlog.read_text(encoding="utf-8", errors="replace") if dlog.exists() else ""
        if "ADR" not in adr.upper():
            print("lock_contracts: REFUSED — --relock requires an ADR entry in decisions.log\n"
                  "  explaining why the contract changed. Contract changes without a recorded\n"
                  "  reason are indistinguishable from tampering.", file=sys.stderr)
            return 1

    # --- contract hashes -------------------------------------------------------
    hashes = {}
    for fname, field in (("task.md", "task_md_sha256"),
                         ("done.criteria.md", "done_criteria_sha256")):
        fp = fdir / fname
        if not fp.exists():
            print(f"lock_contracts: REFUSED — missing contract file {fp}", file=sys.stderr)
            return 1
        text = fp.read_text(encoding="utf-8", errors="replace")
        if looks_like_template(text) and not args.allow_template:
            print(f"lock_contracts: REFUSED — {fname} still looks like the unfilled template.\n"
                  "  A loop locked to a template contract has no auditable intent and no real\n"
                  "  acceptance bar. Fill it in first (or pass --allow-template if you are sure).",
                  file=sys.stderr)
            return 1
        hashes[field] = sha256_file(fp)

    # --- test baseline ---------------------------------------------------------
    scope_entries = parse_scope(fdir / "task.md")
    frozen, exempt = collect_tests(root, scope_entries)

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    contracts.update({
        "locked": True,
        "locked_at": now,
        **hashes,
        "tests": {
            "frozen": frozen,
            "exempt": exempt,
            "count": len(frozen),
            "note": ("Pre-existing test files hashed at lock time. Editing or deleting any of "
                     "them mid-run is tampering (protect_tests.py blocks, verify_done.sh "
                     "backstops). NEW test files are always allowed. Paths named in task.md's "
                     "范围 section are exempt."),
        },
    })
    cp["contracts"] = contracts
    atomic_write_json(cp_path, cp)

    print(f"lock_contracts: LOCKED feature='{args.feature}' at {now}")
    print(f"  task.md          sha256 {hashes['task_md_sha256'][:16]}…")
    print(f"  done.criteria.md sha256 {hashes['done_criteria_sha256'][:16]}…")
    print(f"  test baseline    {len(frozen)} file(s) frozen, {len(exempt)} exempt via task.md 范围")
    if exempt:
        for e in exempt[:10]:
            print(f"    exempt: {e}")
        if len(exempt) > 10:
            print(f"    … and {len(exempt) - 10} more")
    if not frozen and not exempt:
        print("  [WARN] no test files found — the test-tampering gate has nothing to protect.")
        print("         If done.criteria.md relies on a test suite, check the project layout.")
    if args.json:
        print(json.dumps(contracts, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
