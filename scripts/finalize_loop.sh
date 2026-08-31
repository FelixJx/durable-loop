#!/usr/bin/env bash
#
# finalize_loop.sh — Terminal-state protocol for a durable-loop feature.
#
# Usage:
#   finalize_loop.sh <feature> [project_dir]
#
# Run when a loop reaches a TERMINAL status (completed / failed / over_budget /
# thrashing). Does three things the loop itself must not skip:
#
# 1. REPORT  — summarizes the run from checkpoint.json + session.log:
#              iterations, budget utilization, verify verdicts seen, DLQ count,
#              thrashing counter, JUDGE entries. This is the per-loop quality
#              metric that feeds the skill's self-upgrade (measure) step.
# 2. ARCHIVE — copies the audit trail out of .scratch/ (ephemeral, usually
#              gitignored) into loops/<feature>/ (git-tracked). "The commit
#              history IS the audit trail" only holds if the trail survives:
#              contract files, decisions.log, final_state.json, handoff.md and
#              the session.log land in version control.
# 3. NEXT    — prints the terminal protocol: completed ≠ merged. The diff goes
#              out as a PR under branch protection; review comes from a CLEAN
#              context (fresh session: diff + task.md + done.criteria.md only);
#              merge approval belongs to a human.
#
# Read-only with respect to .scratch/ (copies, never moves/deletes).
# Idempotent: re-running overwrites the archive copy, report includes timestamp.

set -euo pipefail

usage() {
  cat <<'EOF'
Usage: finalize_loop.sh <feature> [project_dir]

  feature      name matching .scratch/<feature>/
  project_dir  project root (default: current dir)

Exit codes:
  0  archive + report written
  2  usage error / no such feature / checkpoint not in terminal state
EOF
}

die() { echo "finalize_loop.sh: ERROR: $*" >&2; exit 2; }

SCRIPT_PATH="${BASH_SOURCE[0]:-$0}"
SCRIPT_DIR="$(cd -P "$(dirname "$SCRIPT_PATH")" >/dev/null 2>&1 && pwd)"

FEATURE=""
PROJECT_DIR=""
for arg in "$@"; do
  case "$arg" in
    -h|--help) usage; exit 0 ;;
    -*) die "unknown option: $arg (try --help)" ;;
    *)
      if [ -z "$FEATURE" ]; then FEATURE="$arg"
      elif [ -z "$PROJECT_DIR" ]; then PROJECT_DIR="$arg"
      else die "unexpected extra argument: $arg"; fi
      ;;
  esac
done
[ -n "$FEATURE" ] || { usage; exit 2; }
[ -n "$PROJECT_DIR" ] || PROJECT_DIR="."
case "$FEATURE" in ""|*/*|*" "*) die "invalid feature name '$FEATURE'" ;; esac
[ -d "$PROJECT_DIR" ] || die "project_dir does not exist: $PROJECT_DIR"
PROJECT_DIR="$(cd -P "$PROJECT_DIR" >/dev/null 2>&1 && pwd)"

FD="$PROJECT_DIR/.scratch/$FEATURE"
CP="$FD/checkpoint.json"
[ -f "$CP" ] || die "no checkpoint at $CP — run init_loop.sh first"

# --- terminal-state gate --------------------------------------------------------
STATUS="$(python3 -c "import json;print(json.load(open('$CP')).get('status',''))" 2>/dev/null || true)"
case "$STATUS" in
  completed|failed|over_budget|thrashing) ;;
  *) die "loop status is '$STATUS' — finalize only runs on terminal states (completed/failed/over_budget/thrashing). Stop the loop first." ;;
esac

# --- archive --------------------------------------------------------------------
ARCHIVE="$PROJECT_DIR/loops/$FEATURE"
mkdir -p "$ARCHIVE"
for f in task.md done.criteria.md decisions.log handoff.md session.log final_state.json; do
  [ -f "$FD/$f" ] && cp "$FD/$f" "$ARCHIVE/$f"
done
[ -d "$FD/judge" ] && mkdir -p "$ARCHIVE/judge" && cp "$FD"/judge/*.json "$ARCHIVE/judge/" 2>/dev/null
echo "archived audit trail -> loops/$FEATURE/ (git-tracked; .scratch stays ephemeral)"

# --- v4: artifact-chain projection ----------------------------------------------
# The SDLC playbook's chain is intent.md -> spec.md -> plan.md -> diff -> PR, and its
# check_chain.py recognises artifacts BY FILENAME (/intent/, /spec/, /plan/). v3
# archived task.md + done.criteria.md, which match none of those patterns — so a
# finished loop was invisible to the chain checker while SKILL.md claimed the two
# chains "join up in git". They did not.
#
# task.md is by design intent+spec+plan fused into one file, so the fix is a
# PROJECTION, not fabricated history: split the already-locked contract into the
# three filenames the checker reads, each stamped with its provenance. Nothing is
# invented — every line traces to a hash-locked contract file.
if command -v python3 >/dev/null 2>&1; then
python3 - "$FD" "$ARCHIVE" "$FEATURE" <<'PYEOF'
import re, sys
from pathlib import Path
fd, archive, feature = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
task = fd / "task.md"
if not task.exists():
    sys.exit(0)
text = task.read_text(encoding="utf-8", errors="replace")

def section(*names):
    """Pull one '## <name>' section out of task.md, comments stripped."""
    for n in names:
        m = re.search(r"^##\s*%s.*?$\n(.*?)(?=^##\s|\Z)" % re.escape(n), text, re.M | re.S)
        if m:
            body = re.sub(r"<!--.*?-->", "", m.group(1), flags=re.S)
            return body.strip()
    return ""

PROV = ("> 由 finalize_loop.sh 从 `loops/%s/task.md`（loop 启动时 sha256 锁定的契约）投影生成。\n"
        "> 这不是补写的历史产物——每一行都可回溯到该契约文件。原件与 done.criteria.md\n"
        "> 一同归档在同目录，是本投影的事实来源。\n" % feature)

intent = section("意图", "Intent")
notdo = section("明确不做什么", "Out of scope", "Non-goals")
(archive / "intent.md").write_text(
    "# intent — %s\n\n%s\n## 意图\n\n%s\n\n## 明确不做什么\n\n%s\n"
    % (feature, PROV, intent or "_(task.md 未填写意图节)_", notdo or "_(未声明)_"),
    encoding="utf-8")

constraints = section("约束", "Constraints")
success = section("成功标准", "Success criteria")
criteria_file = fd / "done.criteria.md"
criteria = criteria_file.read_text(encoding="utf-8", errors="replace") if criteria_file.exists() else ""
(archive / "spec.md").write_text(
    "# spec — %s\n\n%s\n## 约束\n\n%s\n\n## 成功标准\n\n%s\n\n"
    "## 验收规格（done.criteria.md 全文，同为 hash 锁定契约）\n\n%s\n"
    % (feature, PROV, constraints or "_(未声明)_", success or "_(未声明)_",
       criteria or "_(缺失)_"),
    encoding="utf-8")

scope = section("范围", "Scope")
# check_chain.py reads planned files from a '## 改动的文件' heading — emit exactly that.
(archive / "plan.md").write_text(
    "# plan — %s\n\n%s\n## 改动的文件\n\n%s\n\n"
    "## 执行记录\n\n实际执行轨迹见同目录 `session.log`（逐轮 append-only）与 "
    "`loop-report.md`（迭代数、预算利用率、JUDGE 结果）。\n"
    "计划与实际的对账由 `verify_done.sh` 的 SCOPE CHECK 在每轮打印。\n"
    % (feature, PROV, scope or "_(task.md 未填写范围节)_"),
    encoding="utf-8")
print("chain projection -> loops/%s/{intent,spec,plan}.md "
      "(now visible to ai-native-sdlc's check_chain.py)" % feature)
PYEOF
fi

# --- report ----------------------------------------------------------------------
python3 - "$FD" "$ARCHIVE" <<'PYEOF'
import datetime, json, sys
from pathlib import Path
fd, archive = Path(sys.argv[1]), Path(sys.argv[2])
cp = json.loads((fd / "checkpoint.json").read_text(encoding="utf-8"))

sess = []
sl = fd / "session.log"
if sl.exists():
    for line in sl.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            sess.append(json.loads(line))
        except json.JSONDecodeError:
            continue

verify_calls = [e for e in sess if "verify_done" in str(e.get("action", ""))]
judge_lines = []
dl = fd / "decisions.log"
if dl.exists():
    judge_lines = [l for l in dl.read_text(encoding="utf-8", errors="replace").splitlines()
                   if l.strip().startswith("JUDGE:")]
dlq = len(list((fd / "dead_letter").glob("*.json"))) if (fd / "dead_letter").is_dir() else 0

mb, bu = cp.get("max_budget", {}), cp.get("budget_used", {})

def frac(used, cap):
    try:
        return round(100.0 * float(used) / float(cap), 1) if cap else None
    except (TypeError, ValueError, ZeroDivisionError):
        return None

lines = []
lines.append(f"# Loop report: {cp.get('feature')} — {cp.get('status')}")
lines.append("")
lines.append(f"- generated: {datetime.datetime.now().astimezone().isoformat(timespec='seconds')}")
lines.append(f"- started_at: {cp.get('started_at') or '?'}  last_updated: {cp.get('last_updated') or '?'}")
lines.append(f"- iterations: {cp.get('iteration', 0)}")
for k in ("iterations", "dollars", "tokens", "hours"):
    f = frac(bu.get(k), mb.get(k))
    if f is not None:
        lines.append(f"- budget.{k}: {bu.get(k)} / {mb.get(k)} ({f}%)")
lines.append(f"- thrashing_counter: {cp.get('thrashing_counter', 0)}")
lines.append(f"- dead_letter entries: {dlq}")
lines.append(f"- verify_done invocations logged: {len(verify_calls)}")
lines.append(f"- JUDGE entries in decisions.log: {len(judge_lines)}")
for j in judge_lines:
    lines.append(f"    - {j.strip()[:120]}")

# v4: the authoritative verdicts are the diff-bound files written by record_judge.py.
# decisions.log lines above are a human-readable mirror and are NOT the trust path.
jdir = fd / "judge"
verdicts = []
if jdir.is_dir():
    for f in sorted(jdir.glob("*.json")):
        try:
            verdicts.append(json.loads(f.read_text(encoding="utf-8")))
        except Exception:  # noqa: BLE001
            continue
lines.append(f"- independent JUDGE verdicts (diff-bound, record_judge.py): {len(verdicts)}")
for v in verdicts:
    lines.append(f"    - [{v.get('verdict')}] lens={v.get('lens')} "
                 f"diff={(v.get('diff_fingerprint') or 'nogit')[:12]} "
                 f"at {v.get('recorded_at')} — {(v.get('reason') or '')[:80]}")
if not verdicts:
    lines.append("    - NONE — if this run had MANUAL criteria, its DONE was never")
    lines.append("      independently confirmed. Treat the result as unreviewed.")

# v4: was Rule 2 actually enforced this run?
tests = (cp.get("contracts") or {}).get("tests") or {}
if tests:
    lines.append(f"- test baseline frozen at lock: {tests.get('count', 0)} file(s), "
                 f"{len(tests.get('exempt') or [])} exempt via task.md 范围")
else:
    lines.append("- test baseline: ABSENT (pre-v4 lock) — Rule 2 was unenforced this run.")
out_of_scope = [e for e in cp.get("cumulative_state", {}).get("facts_discovered", []) if e]
if out_of_scope:
    lines.append(f"- facts_discovered: {len(out_of_scope)}")
lines.append("")
lines.append("## Terminal protocol (completed != merged)")
lines.append("")
lines.append("- [ ] diff goes out as a **PR** under branch protection — no direct push to main.")
lines.append("- [ ] review from a **clean context**: fresh session given only the diff +")
lines.append("      task.md + done.criteria.md. Do NOT hand it session.log or the actor's")
lines.append("      reasoning trail — that would seed it with the author's blind spots.")
lines.append("- [ ] merge approval is a **human** decision (owner). The loop that wrote the")
lines.append("      code has no path to approve it.")
lines.append("- [ ] if this run surfaced pitfalls worth keeping (thrash patterns, DLQ")
lines.append("      errors, verify flapping), append them to loops/learnings.md so the")
lines.append("      next loop starts with them as constraints.")
lines.append("")
report = "\n".join(lines)
(archive / "loop-report.md").write_text(report + "\n", encoding="utf-8")
print(report)
PYEOF

echo
echo "next:"
echo "  1. git add loops/$FEATURE && git commit — the audit trail is now in history."
echo "  2. Follow the terminal protocol in loops/$FEATURE/loop-report.md (PR, clean-context review, human merge)."
