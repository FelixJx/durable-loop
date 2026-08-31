#!/usr/bin/env bash
#
# verify_done.sh — Machine-verifiable convergence evaluator for durable-loop.
#
# This is the EVALUATOR half of generator/evaluator separation. The loop actor
# (generator) writes code; this script independently checks whether the
# machine-verifiable criteria in done.criteria.md actually pass. The actor MUST
# NOT self-declare "done" — Huang判据: pure intrinsic self-correction makes
# models declare done at ~30% completion.
#
# Usage:
#   verify_done.sh <feature> [project_dir] [--timeout <secs>] [--judges <N>]
#
# Reads <project_dir>/.scratch/<feature>/done.criteria.md, extracts each
# checkbox's verification command, runs it, and prints:
#   [PASS] criteria text
#   [FAIL] criteria text — <reason>
#   [MANUAL] criteria text — no machine command, requires human/judge judgment
# Then prints a final:
#   VERDICT: DONE       (all executable criteria PASS, no FAIL)
#   VERDICT: NOT DONE   (any FAIL, or any MANUAL left unjudged)
# Exit 0 on DONE, exit 1 on NOT DONE.
#
# Three gates run BEFORE / AFTER the criteria themselves. All are deterministic:
#   1. CONTRACT gate (v3) — task.md / done.criteria.md must still match the
#      sha256 locked at loop start.
#   2. TEST gate (v4) — every test file frozen at lock time must still match its
#      recorded sha256. This is the playbook's Rule 2 enforced literally: an
#      actor that edits the tests until green has not fixed anything. Adding NEW
#      test files is always fine; only pre-existing ones are frozen.
#   3. JUDGE gate (v4) — when any criterion is MANUAL (or --judges N is passed),
#      require N independent verdicts recorded by record_judge.py, each bound to
#      a fingerprint of the CURRENT working tree. A verdict recorded against an
#      older tree is stale and does not count, so "approve first, then keep
#      editing" cannot pass. Replaces v3's ungated `grep JUDGE: decisions.log`.
#
# Command extraction — supports TWO conventions (whichever a criterion uses):
#   1. HTML comment on the checkbox line:
#        - [ ] some criterion <!-- cmd: shell --command here -->
#      The cmd may span the rest of the line. Multiple <!-- cmd: ... --> on one
#      line are each run; ALL must pass for that checkbox to PASS.
#   2. Inline backtick command anywhere on the checkbox line:
#        - [ ] **text**: `pytest --cov=src --cov-fail-under=80`
#      The first backtick-quoted token sequence is the command. (Matches the
#      shipped done.criteria.md template.)
#   A checkbox with neither convention is [MANUAL].
#
# Each command runs under `timeout` (default 120s, override with --timeout) in
# the project_dir. Non-zero exit = FAIL; timeout = FAIL with a timeout reason.
# Commands run with `set +e` semantics inside this script; one FAIL does not
# abort the rest of the evaluation.

set -uo pipefail
# NOTE: deliberately NOT `set -e` — we collect per-criterion pass/fail.

# --- locate this script's dir (resolve symlinks; macOS readlink lacks -f) --------
# Needed so the JUDGE gate can import record_judge.py's fingerprint function
# instead of reimplementing it — one definition, no drift between recorder and gate.
SCRIPT_PATH="${BASH_SOURCE[0]:-$0}"
while [ -h "$SCRIPT_PATH" ]; do
  _dir="$(cd -P "$(dirname "$SCRIPT_PATH")" >/dev/null 2>&1 && pwd)"
  SCRIPT_PATH="$(readlink "$SCRIPT_PATH")"
  case "$SCRIPT_PATH" in /*) ;; *) SCRIPT_PATH="$_dir/$SCRIPT_PATH" ;; esac
done
SCRIPT_DIR="$(cd -P "$(dirname "$SCRIPT_PATH")" >/dev/null 2>&1 && pwd)"

DEFAULT_TIMEOUT=120
TIMEOUT=$DEFAULT_TIMEOUT
JUDGES_REQUIRED="auto"   # auto = 2 when any criterion is MANUAL, else 0

usage() {
  cat <<'EOF'
Usage: verify_done.sh <feature> [project_dir] [--timeout <secs>] [--judges <N>]

  feature      name matching .scratch/<feature>/
  project_dir  project root (default: current dir)
  --timeout    per-command timeout in seconds (default: 120)
  --judges     independent JUDGE verdicts required (default: auto — 2 when any
               criterion is MANUAL, 0 for a purely mechanical task). Verdicts are
               recorded with record_judge.py and must be bound to the current diff.

Exit codes:
  0  VERDICT: DONE   (all executable criteria PASS, none FAIL, judge quorum met)
  1  VERDICT: NOT DONE
  2  usage error / file missing
EOF
}

die() { echo "verify_done.sh: ERROR: $*" >&2; exit 2; }

# --- parse args ---
FEATURE=""
PROJECT_DIR=""
while [ $# -gt 0 ]; do
  case "$1" in
    -h|--help) usage; exit 0 ;;
    --timeout) shift; [ $# -gt 0 ] || die "--timeout needs a value"; TIMEOUT="$1" ;;
    --timeout=*) TIMEOUT="${1#--timeout=}" ;;
    --judges) shift; [ $# -gt 0 ] || die "--judges needs a value"; JUDGES_REQUIRED="$1" ;;
    --judges=*) JUDGES_REQUIRED="${1#--judges=}" ;;
    -*) die "unknown option: $1 (try --help)" ;;
    *)
      if [ -z "$FEATURE" ]; then FEATURE="$1"
      elif [ -z "$PROJECT_DIR" ]; then PROJECT_DIR="$1"
      else die "unexpected extra argument: $1"
      fi
      ;;
  esac
  shift
done

[ -n "$FEATURE" ] || { usage; exit 2; }
[ -n "$PROJECT_DIR" ] || PROJECT_DIR="."
case "$FEATURE" in */*|*" "*) die "invalid feature name '$FEATURE'" ;; esac

# validate timeout is a positive integer
case "$TIMEOUT" in
  ''|*[!0-9]*) die "--timeout must be a positive integer, got '$TIMEOUT'" ;;
esac
[ "$TIMEOUT" -gt 0 ] || die "--timeout must be > 0"

# validate judges: "auto" or a non-negative integer
case "$JUDGES_REQUIRED" in
  auto) ;;
  ''|*[!0-9]*) die "--judges must be 'auto' or a non-negative integer, got '$JUDGES_REQUIRED'" ;;
esac

[ -d "$PROJECT_DIR" ] || die "project_dir does not exist: $PROJECT_DIR"
PROJECT_DIR="$(cd -P "$PROJECT_DIR" >/dev/null 2>&1 && pwd)"
CRITERIA="$PROJECT_DIR/.scratch/$FEATURE/done.criteria.md"
[ -f "$CRITERIA" ] || die "criteria file not found: $CRITERIA
  Run init_loop.sh '$FEATURE' '$PROJECT_DIR' first, then edit done.criteria.md."

PASS_COUNT=0
FAIL_COUNT=0
MANUAL_COUNT=0
FAIL_REASONS=()

# --- v3: contract integrity gate -------------------------------------------------
# The actor (code-writing session) must not be able to loosen its own acceptance
# criteria mid-loop. checkpoint.contracts holds sha256 of task.md and
# done.criteria.md locked at loop start; verify them BEFORE evaluating anything.
# A tampered contract fails verification outright — same principle as
# "the agent fixing code must not edit the tests that check it".
CONTRACT_TAMPERED=0
check_contracts() {
  command -v python3 >/dev/null 2>&1 || { echo "[WARN] python3 not found — contract hash check skipped"; return 0; }
  local cp="$PROJECT_DIR/.scratch/$FEATURE/checkpoint.json"
  local tmd="$PROJECT_DIR/.scratch/$FEATURE/task.md"
  [ -f "$cp" ] || return 0
  python3 - "$cp" "$CRITERIA" "$tmd" <<'PYEOF'
import hashlib, json, sys
from pathlib import Path
cp_path, criteria_path, task_path = sys.argv[1:4]
try:
    cp = json.loads(Path(cp_path).read_text(encoding="utf-8"))
except Exception:
    print("[WARN] checkpoint.json unreadable — contract check skipped"); sys.exit(0)
c = cp.get("contracts") or {}
if not c.get("locked"):
    print("[WARN] contracts not locked yet (loop not started, or pre-v3 checkpoint) — hash check skipped")
    sys.exit(0)
def sha(p):
    f = Path(p)
    return hashlib.sha256(f.read_bytes()).hexdigest() if f.exists() else None
mismatched = []
for key, path, label in (("task_md_sha256", task_path, "task.md"),
                         ("done_criteria_sha256", criteria_path, "done.criteria.md")):
    expect = c.get(key) or ""
    if not expect:
        continue
    got = sha(path)
    if got != expect:
        mismatched.append("%s expected %s…, found %s…" % (label, expect[:12], (got or "MISSING")[:12]))
if mismatched:
    print("CONTRACT TAMPERED — " + "; ".join(mismatched))
    print("  Contract files changed after the loop started. The actor must not")
    print("  loosen its own acceptance criteria mid-run.")
    print("  Legitimate change path: stop loop -> write ADR in decisions.log ->")
    print("  update checkpoint.contracts hashes manually -> resume.")
    sys.exit(1)
print("[OK] contract hashes intact (task.md, done.criteria.md locked at loop start)")
PYEOF
}
check_contracts || CONTRACT_TAMPERED=1
if [ "$CONTRACT_TAMPERED" -eq 1 ]; then
  echo "VERDICT: NOT DONE — CONTRACT TAMPERED (task.md / done.criteria.md changed after lock)"
  exit 1
fi

# --- v4: test-tampering gate -----------------------------------------------------
# The playbook's Rule 2, enforced literally: "the agent fixing code must not edit
# the tests that check it". Locking the contracts is NOT this rule — with a
# criterion like `pytest --cov-fail-under=80`, editing the tests until green keeps
# both contract hashes intact. lock_contracts.py records a sha256 of every
# pre-existing test file; any change or deletion fails verification outright.
# NEW test files are never flagged — adding tests strengthens the check.
TESTS_TAMPERED=0
check_test_baseline() {
  command -v python3 >/dev/null 2>&1 || { echo "[WARN] python3 not found — test baseline check skipped"; return 0; }
  local cp="$PROJECT_DIR/.scratch/$FEATURE/checkpoint.json"
  [ -f "$cp" ] || return 0
  python3 - "$cp" "$PROJECT_DIR" <<'PYEOF'
import hashlib, json, sys
from pathlib import Path
cp_path, root = sys.argv[1], Path(sys.argv[2])
try:
    cp = json.loads(Path(cp_path).read_text(encoding="utf-8"))
except Exception:
    print("[WARN] checkpoint.json unreadable — test baseline check skipped"); sys.exit(0)
c = (cp.get("contracts") or {})
if not c.get("locked"):
    print("[WARN] contracts not locked yet — test baseline check skipped"); sys.exit(0)
tests = c.get("tests") or {}
frozen = tests.get("frozen") or {}
if not frozen:
    print("[WARN] no test baseline in checkpoint (pre-v4 loop, or no tests found).")
    print("       Rule 2 is UNENFORCED for this run. Re-lock with lock_contracts.py")
    print("       to freeze the suite before trusting a `tests pass` criterion.")
    sys.exit(0)
changed, missing = [], []
for rel, expect in sorted(frozen.items()):
    fp = root / rel
    if not fp.exists():
        missing.append(rel); continue
    try:
        got = hashlib.sha256(fp.read_bytes()).hexdigest()
    except OSError:
        missing.append(rel); continue
    if got != expect:
        changed.append(rel)
if changed or missing:
    print("TESTS TAMPERED — the suite that judges this work was modified mid-run:")
    for rel in changed[:15]:
        print("    modified: " + rel)
    for rel in missing[:15]:
        print("    deleted/unreadable: " + rel)
    extra = len(changed) + len(missing) - 30
    if extra > 0:
        print("    … and %d more" % extra)
    print("  A test that existed before the fix and that the actor cannot modify is the")
    print("  only evidence the bug is actually gone. Legitimate change path: stop loop ->")
    print("  ADR in decisions.log -> name the path in task.md 范围 -> lock_contracts.py --relock.")
    sys.exit(1)
exempt = tests.get("exempt") or []
print("[OK] test baseline intact (%d frozen%s)"
      % (len(frozen), (", %d exempt via task.md 范围" % len(exempt)) if exempt else ""))
PYEOF
}
check_test_baseline || TESTS_TAMPERED=1
if [ "$TESTS_TAMPERED" -eq 1 ]; then
  echo "VERDICT: NOT DONE — TESTS TAMPERED (frozen test files changed after lock)"
  exit 1
fi

# Emit a short label for a checkbox line (strip markdown checkbox + cmd markers).
label_of() {
  # Strip the checkbox and the cmd comments; keep backtick CONTENT.
  # Dropping backtick content (`s/`[^`]*`//g`) blanked out exactly the words that
  # identify a criterion — "**`Makefile`** 存在且提供三个分层入口" reported as
  # " 存在且提供三个分层入口", which is useless in a failure report.
  # Greedy `.*` is correct HERE (unlike command extraction): it wipes from the
  # first `<!--` to the last `-->`, i.e. every comment plus the whitespace between
  # them. A non-greedy stand-in like `[^>]*` breaks on commands containing `>`
  # (e.g. `2>&1`) and leaves comment fragments in the label.
  sed -E 's/^[[:space:]]*- \[[ xX]\][[:space:]]*//; s/<!--.*-->//g' \
    | sed -E 's/`//g; s/\*\*//g; s/[[:space:]]+$//' | cut -c1-90
}

# Run one command; echo "PASS" or "FAIL: <reason>". Runs in project_dir.
# timeout exit codes: 124 (timed out), 137 (SIGKILL), 143 (SIGTERM, e.g. from
# --preserve-status or OOM-adjacent kills) — all treated as timeout/kill FAIL.
run_cmd() {
  local cmd="$1"
  local out rc
  out="$(cd "$PROJECT_DIR" && timeout "$TIMEOUT" bash -c "$cmd" 2>&1 </dev/null)" && rc=0 || rc=$?
  case "$rc" in
    124|137|143)
      echo "FAIL: timed out after ${TIMEOUT}s (rc=$rc)"
      return
      ;;
  esac
  # Detect "command not found" / "No such file" in output — these indicate
  # the tool/project isn't installed, which should FAIL rather than silently pass.
  case "$out" in
    *"command not found"*|*"No such file or directory"*|*"not found"*)
      echo "FAIL: command not found / missing dependency — $cmd"
      return
      ;;
  esac
  if [ $rc -ne 0 ]; then
    # keep first line of stderr/out as the reason
    local firstline
    firstline="$(printf '%s' "$out" | head -1 | cut -c1-160)"
    [ -n "$firstline" ] || firstline="exit code $rc"
    echo "FAIL: exit $rc — $firstline"
    return
  fi
  echo "PASS"
}

# Process one checkbox line: extract commands, run them, emit verdict.
process_checkbox() {
  local line="$1"
  local label
  label="$(printf '%s\n' "$line" | label_of)"
  [ -n "$label" ] || label="(unnamed criterion)"

  # Collect commands: HTML <!-- cmd: ... --> first, else inline backtick.
  local cmds=()
  # Split on "-->" and take what follows each "<!-- cmd:" marker.
  #
  # NOT `grep -oE '<!-- cmd: .*-->'`: ERE has no lazy quantifier, so `.*` is greedy
  # and two markers on one line collapse into ONE match spanning both — the
  # extracted "command" then contains a literal `--> <!-- cmd:` and bash dies with
  # "syntax error near unexpected token `<'". SKILL.md documents multi-command
  # lines as supported, so that was a real gap between the doc and the code.
  # macOS grep is BSD (no -P), hence awk rather than a lazy regex.
  # Known limit: a command containing the literal `-->` cannot be expressed here.
  local html_cmds
  html_cmds="$(printf '%s\n' "$line" | awk '{
    n = split($0, parts, "-->")
    for (i = 1; i <= n; i++) {
      p = parts[i]
      idx = index(p, "<!-- cmd:")
      if (idx > 0) {
        c = substr(p, idx + 9)
        gsub(/^[ \t]+|[ \t]+$/, "", c)
        if (length(c)) print c
      }
    }
  }')"
  if [ -n "$html_cmds" ]; then
    while IFS= read -r c; do
      [ -n "$c" ] && cmds+=("$c")
    done <<<"$html_cmds"
  fi

  # If no HTML cmd, look for a single backtick command.
  #
  # Guard against prose: criteria legitimately mention filenames in backticks
  # ("`docs/verification.md` 里每道闸门都说清了…"). Treating that as a command
  # makes bash try to EXECUTE the markdown file — observed as
  # "exit 126 — bash: docs/verification.md: Permission denied", which reports a
  # judge-only criterion as a hard FAIL and blocks convergence on a phantom.
  # A lone token naming an existing non-executable file is prose, not a command,
  # so the criterion falls through to [MANUAL] where it belonged.
  if [ "${#cmds[@]}" -eq 0 ]; then
    local bt
    bt="$(printf '%s\n' "$line" | grep -oE '`[^`]+`' | head -1 || true)"
    if [ -n "$bt" ]; then
      c="$(printf '%s\n' "$bt" | sed -E 's/^`//; s/`$//')"
      case "$c" in
        *[[:space:]]*) ;;   # has arguments -> genuinely a command
        *)
          if [ -e "$PROJECT_DIR/$c" ] && [ ! -x "$PROJECT_DIR/$c" ]; then
            c=""            # bare path to a non-executable file -> prose
          fi
          ;;
      esac
      [ -n "$c" ] && cmds+=("$c")
    fi
  fi

  if [ "${#cmds[@]}" -eq 0 ]; then
    MANUAL_COUNT=$((MANUAL_COUNT + 1))
    printf '[MANUAL] %s — no machine command; needs human/judge judgment\n' "$label"
    return
  fi

  local all_pass=1
  local reason=""
  for c in "${cmds[@]}"; do
    local res
    res="$(run_cmd "$c")"
    case "$res" in
      PASS*) ;;
      *)
        all_pass=0
        reason="$res"
        break
        ;;
    esac
  done

  if [ "$all_pass" -eq 1 ]; then
    PASS_COUNT=$((PASS_COUNT + 1))
    printf '[PASS] %s\n' "$label"
  else
    FAIL_COUNT=$((FAIL_COUNT + 1))
    FAIL_REASONS+=("$label :: $reason")
    printf '[FAIL] %s — %s\n' "$label" "${reason#FAIL: }"
  fi
}

# --- main: walk criteria file ---
echo "== verify_done: feature='$FEATURE' criteria='$CRITERIA' timeout=${TIMEOUT}s =="
echo

checked_any=0
while IFS= read -r rawline || [ -n "$rawline" ]; do
  # match a markdown task checkbox: optional spaces, "- [ ]" or "- [x]"
  case "$rawline" in
    *"- [ ]"*|*"- [x]"*|*"- [X]"*)
      # ensure it starts the list item (not text mentioning a checkbox mid-paragraph)
      case "$rawline" in
        *"- [ ]"*|*"- [x]"*|*"- [X]"*)
          process_checkbox "$rawline"
          checked_any=1
          ;;
      esac
      ;;
  esac
done <"$CRITERIA"

echo
echo "-------------------------------------------"
echo "PASS: $PASS_COUNT  FAIL: $FAIL_COUNT  MANUAL(pending): $MANUAL_COUNT"

# --- v3: scope drift check (advisory) -------------------------------------------
# task.md declares the planned change surface ("## 范围" section). Compare it
# with what git actually changed. Out-of-scope edits do NOT auto-FAIL — they
# must be VISIBLE so the evaluator/human can judge whether the drift was
# justified. Planned-but-untouched entries are a "plan not executed" signal.
scope_check() {
  local tmd="$PROJECT_DIR/.scratch/$FEATURE/task.md"
  [ -f "$tmd" ] || return 0
  command -v python3 >/dev/null 2>&1 || return 0
  python3 - "$PROJECT_DIR" "$tmd" <<'PYEOF'
import re, subprocess, sys
from pathlib import Path
project, task_path = sys.argv[1:3]
text = Path(task_path).read_text(encoding="utf-8", errors="replace")
m = re.search(r"^##\s*范围.*?$\n(.*?)(?=^##\s|\Z)", text, re.M | re.S)
if not m:
    sys.exit(0)
planned = [p.strip().strip(",;") for p in re.findall(r"`([^`\n]+)`", m.group(1))]
planned = [p for p in planned if p and not p.startswith("<")]
if not planned:
    sys.exit(0)
try:
    r = subprocess.run(["git", "-C", project, "status", "--porcelain=v1", "-uall"],
                       capture_output=True, text=True, timeout=20)
    if r.returncode != 0:
        sys.exit(0)
except Exception:
    sys.exit(0)
changed = []
for line in r.stdout.splitlines():
    path = line[3:].strip()
    if " -> " in path:
        path = path.split(" -> ")[-1]
    path = path.strip('"')
    if path:
        changed.append(path)
def covered(p):
    p = p.rstrip("/") + "/" if p.endswith("/") else p
    return p
prefixes = [p.rstrip("/") + ("/" if p.endswith("/") else "") for p in planned]
plain = [p.rstrip("/") for p in planned]
IGNORE = (".scratch/", "loops/")
out_of_scope = []
for f in changed:
    if f.startswith(IGNORE):
        continue
    if any(f == q or f.startswith(q + "/") for q in plain):
        continue
    out_of_scope.append(f)
untouched = []
for p, pref in zip(planned, prefixes):
    hit = any(f == p.rstrip("/") or f.startswith(pref) for f in changed)
    if not hit:
        untouched.append(p)
print("SCOPE CHECK: %d planned entries, %d changed files (git status)" % (len(planned), len(changed)))
if out_of_scope:
    print("[SCOPE WARNING] changed outside declared scope:")
    for f in out_of_scope[:15]:
        print("    " + f)
    if len(out_of_scope) > 15:
        print("    … and %d more" % (len(out_of_scope) - 15))
    print("  Scope drift is not auto-FAIL — but the evaluator must confirm it was")
    print("  justified, or task.md should have been updated via ADR.")
if untouched:
    print("[SCOPE NOTE] planned but untouched (plan may not be fully executed):")
    for p in untouched[:10]:
        print("    " + p)
if not out_of_scope and not untouched:
    print("[OK] actual changes match declared scope")
PYEOF
}
echo
scope_check

echo "-------------------------------------------"

if [ "$checked_any" -eq 0 ]; then
  echo "VERDICT: NOT DONE — no checkbox criteria found in done.criteria.md"
  exit 1
fi

if [ "$FAIL_COUNT" -gt 0 ]; then
  echo "VERDICT: NOT DONE — $FAIL_COUNT criterion/criteria FAILED"
  exit 1
fi

# --- v4: independent JUDGE gate --------------------------------------------------
# v3 ended here with a NOTE asking for a 'JUDGE: PASS' line in decisions.log, and
# nothing ever checked it. That made Rule 1 ("the context that writes the code must
# not approve the code") advisory at exactly the moment it mattered. Now: verdicts
# come from record_judge.py, live one-file-per-lens, and are bound to a fingerprint
# of the working tree. A verdict recorded against an older tree is STALE and does
# not count — so "get approved, then keep editing" cannot reach DONE.
if [ "$JUDGES_REQUIRED" = "auto" ]; then
  if [ "$MANUAL_COUNT" -gt 0 ]; then NEED_JUDGES=2; else NEED_JUDGES=0; fi
else
  NEED_JUDGES="$JUDGES_REQUIRED"
fi

if [ "$NEED_JUDGES" -eq 0 ] && [ "$MANUAL_COUNT" -gt 0 ]; then
  echo "VERDICT: NOT DONE — $MANUAL_COUNT criterion/criteria require judge sign-off,"
  echo "  but --judges 0 was passed. Explicitly opting out of judges does not dissolve"
  echo "  MANUAL criteria. Either record verdicts with record_judge.py, or attach"
  echo "  <!-- cmd: ... --> commands so they become machine-checkable."
  exit 1
fi

if [ "$NEED_JUDGES" -gt 0 ]; then
  echo
  echo "== JUDGE gate: $NEED_JUDGES independent verdict(s) required =="
  JUDGE_OK=0
  python3 - "$SCRIPT_DIR" "$PROJECT_DIR" "$FEATURE" "$NEED_JUDGES" <<'PYEOF' || JUDGE_OK=1
import json, sys
from pathlib import Path
script_dir, project, feature, need = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4])
sys.path.insert(0, script_dir)
try:
    from record_judge import diff_fingerprint          # single source of truth
except Exception as exc:                                # noqa: BLE001
    print("[FAIL] cannot load record_judge.py (%s) — judge gate cannot be evaluated" % exc)
    sys.exit(1)

root = Path(project)
jdir = root / ".scratch" / feature / "judge"
current, _ = diff_fingerprint(root)
if current is None:
    print("[WARN] not a git repo — verdicts cannot be bound to a diff; freshness unverifiable")

verdicts = []
for fp in sorted(jdir.glob("*.json")) if jdir.is_dir() else []:
    try:
        verdicts.append(json.loads(fp.read_text(encoding="utf-8")))
    except Exception:                                    # noqa: BLE001
        print("[WARN] unreadable verdict file: %s" % fp.name)

fresh_pass, fresh_fail, stale = [], [], []
for v in verdicts:
    lens = v.get("lens", "?")
    bound = v.get("diff_fingerprint")
    if current is not None and bound != current:
        stale.append(lens); continue
    (fresh_pass if v.get("verdict") == "PASS" else fresh_fail).append(v)

for v in fresh_pass:
    print("  [JUDGE PASS] %s — %s" % (v.get("lens"), (v.get("reason") or "")[:100]))
for v in fresh_fail:
    print("  [JUDGE FAIL] %s — %s" % (v.get("lens"), (v.get("reason") or "")[:140]))
for lens in stale:
    print("  [STALE]      %s — recorded against an earlier working tree; does not count" % lens)

if fresh_fail:
    print("JUDGE GATE: BLOCKED — %d judge(s) rejected the current tree." % len(fresh_fail))
    sys.exit(1)
if len(fresh_pass) < need:
    print("JUDGE GATE: BLOCKED — %d/%d independent PASS verdicts bound to the current tree."
          % (len(fresh_pass), need))
    print("  Record them from a context that did NOT write this code. Its only inputs are")
    print("  the diff, task.md and done.criteria.md — never session.log or the actor's")
    print("  reasoning (that transmits the blind spots you are trying to escape).")
    print("  DURABLE_LOOP_ROLE=evaluator python3 %s/record_judge.py %s %s \\"
          % (script_dir, feature, project))
    print("      --lens <intent-fidelity|test-validity|scope> --verdict PASS --reason '...'")
    sys.exit(1)
print("JUDGE GATE: PASSED — %d independent verdict(s) bound to the current tree." % len(fresh_pass))
sys.exit(0)
PYEOF
  if [ "$JUDGE_OK" -ne 0 ]; then
    echo
    echo "VERDICT: NOT DONE — independent judge quorum not met"
    exit 1
  fi
fi

echo
echo "VERDICT: DONE — all executable criteria PASS$([ "$NEED_JUDGES" -gt 0 ] && echo ", judge quorum met")"
if [ "$NEED_JUDGES" -eq 0 ]; then
  echo "  NOTE: purely mechanical task (no MANUAL criteria), so no judge was required."
  echo "  Pass --judges N to demand independent sign-off anyway."
fi
echo "  REMINDER: done ≠ merged. Run finalize_loop.sh, open a PR, review it from a"
echo "  clean context, and let a human merge. The loop cannot approve its own diff."
exit 0
