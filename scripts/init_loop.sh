#!/usr/bin/env bash
#
# init_loop.sh — Initialize a durable-loop .scratch/<feature>/ state directory.
#
# Usage:
#   init_loop.sh <feature> [project_dir] [--force]
#
# Creates the full durable-loop state scaffold inside <project_dir>/.scratch/<feature>/:
#   checkpoint.json      loop state (copied from skill assets, <FEATURE> placeholder replaced)
#   done.criteria.md     machine-verifiable convergence criteria (quantity + quality)
#   handoff.md           minimal context for full-context resets
#   tasks.jsonl          append-only task stream (empty)
#   decisions.log        ADR-style decision log (empty)
#   session.log          append-only observability log (empty)
#   intermediate/        filesystem offload for large outputs
#   dead_letter/         DLQ for permanently-failed idempotent ops
#   traces/              per-iteration execution traces
#
# Idempotent: existing files are NOT overwritten unless --force is passed.
#
# The skill assets live at ~/.claude/skills/durable-loop/assets/ ; this script
# locates them relative to its own location (resolves symlinks).

set -euo pipefail

usage() {
  cat <<'EOF'
Usage: init_loop.sh <feature> [project_dir] [--force]

  feature      name of the loop/feature (used as .scratch/<feature>/ subdir)
  project_dir  project root containing .scratch/ (default: current dir)
  --force      overwrite existing files (default: keep existing)

Examples:
  init_loop.sh red-dragonfly-activation ~/projects/red-dragonfly
  init_loop.sh quant-backtest . --force
EOF
}

die() { echo "init_loop.sh: ERROR: $*" >&2; exit 1; }

# --- locate skill root (resolve symlinks so this works under any cwd) ---
SCRIPT_PATH="${BASH_SOURCE[0]:-$0}"
# Resolve symlinks (macOS coreutils readlink lacks -f; do it manually)
while [ -h "$SCRIPT_PATH" ]; do
  DIR="$(cd -P "$(dirname "$SCRIPT_PATH")" >/dev/null 2>&1 && pwd)"
  SCRIPT_PATH="$(readlink "$SCRIPT_PATH")"
  case "$SCRIPT_PATH" in
    /*) ;;
    *)  SCRIPT_PATH="$DIR/$SCRIPT_PATH" ;;
  esac
done
SCRIPT_DIR="$(cd -P "$(dirname "$SCRIPT_PATH")" >/dev/null 2>&1 && pwd)"
SKILL_DIR="$(cd -P "$SCRIPT_DIR/.." >/dev/null 2>&1 && pwd)"
ASSETS_DIR="$SKILL_DIR/assets"

[ -d "$ASSETS_DIR" ] || die "skill assets dir not found: $ASSETS_DIR"

# --- parse args ---
FORCE=0
FEATURE=""
PROJECT_DIR=""

for arg in "$@"; do
  case "$arg" in
    -h|--help) usage; exit 0 ;;
    --force)   FORCE=1 ;;
    -*)        die "unknown option: $arg (try --help)" ;;
    *)
      if [ -z "$FEATURE" ]; then
        FEATURE="$arg"
      elif [ -z "$PROJECT_DIR" ]; then
        PROJECT_DIR="$arg"
      else
        die "unexpected extra argument: $arg"
      fi
      ;;
  esac
done

[ -n "$FEATURE" ] || { usage; exit 1; }
[ -n "$PROJECT_DIR" ] || PROJECT_DIR="."

# validate feature name (no path traversal, no slashes/spaces)
case "$FEATURE" in
  ""|*/*|*" "*) die "invalid feature name '$FEATURE' (no slashes or spaces allowed)" ;;
esac

[ -d "$PROJECT_DIR" ] || die "project_dir does not exist: $PROJECT_DIR"
PROJECT_DIR="$(cd -P "$PROJECT_DIR" >/dev/null 2>&1 && pwd)"

SCRATCH_DIR="$PROJECT_DIR/.scratch"
FEATURE_DIR="$SCRATCH_DIR/$FEATURE"

mkdir -p "$FEATURE_DIR/intermediate" "$FEATURE_DIR/dead_letter" "$FEATURE_DIR/traces"

write_file() {
  # write_file <dest> <src_asset> [extra sed-replace]
  local dest="$1" src="$2"
  if [ -f "$dest" ] && [ "$FORCE" -eq 0 ]; then
    echo "  keep  (exists): $(basename "$dest")"
    return 0
  fi
  if [ ! -f "$src" ]; then
    echo "  WARN  missing asset, skipping: $(basename "$src")" >&2
    return 0
  fi
  sed "s/<FEATURE>/$FEATURE/g" "$src" > "$dest"
  echo "  wrote:           $(basename "$dest")"
}

touch_file() {
  # touch_file <dest> — create empty append-only file if absent
  local dest="$1"
  if [ -f "$dest" ] && [ "$FORCE" -eq 0 ]; then
    echo "  keep  (exists): $(basename "$dest")"
    return 0
  fi
  : > "$dest"
  echo "  wrote:           $(basename "$dest")"
}

echo "init_loop: feature='$FEATURE' dir='$FEATURE_DIR'"
echo "  assets from:      $ASSETS_DIR"

# checkpoint.json — the one file we never keep stale on --force because it IS the state;
# but by default we never clobber existing state (that's the whole point of durability).
if [ -f "$FEATURE_DIR/checkpoint.json" ] && [ "$FORCE" -eq 0 ]; then
  echo "  keep  (exists):  checkpoint.json  (existing loop state preserved)"
else
  write_file "$FEATURE_DIR/checkpoint.json" "$ASSETS_DIR/checkpoint.json"
fi

write_file "$FEATURE_DIR/done.criteria.md" "$ASSETS_DIR/done.criteria.md"
write_file "$FEATURE_DIR/task.md"         "$ASSETS_DIR/task.md"
write_file "$FEATURE_DIR/handoff.md"       "$ASSETS_DIR/handoff.md"
touch_file "$FEATURE_DIR/tasks.jsonl"
touch_file "$FEATURE_DIR/decisions.log"
touch_file "$FEATURE_DIR/session.log"

# --- contracts hash seeding (v3): record sha256 of the two contract files -----
# Computed at init so the loop has a baseline; the agent re-locks (recomputes)
# when it flips status fresh -> running, after the human has finished editing
# task.md / done.criteria.md. If checkpoint already carries a locked contract,
# never clobber it here.
if command -v python3 >/dev/null 2>&1 && [ -f "$FEATURE_DIR/checkpoint.json" ]; then
  python3 - "$FEATURE_DIR" <<'PYEOF' 2>/dev/null || true
import hashlib, json, sys, datetime
from pathlib import Path
fd = Path(sys.argv[1])
cp_path = fd / "checkpoint.json"
try:
    cp = json.loads(cp_path.read_text(encoding="utf-8"))
except Exception:
    sys.exit(0)
if cp.get("contracts", {}).get("locked"):
    sys.exit(0)  # already locked — never touch
contracts = {
    "locked": False,
    "task_md_sha256": hashlib.sha256((fd / "task.md").read_bytes()).hexdigest() if (fd / "task.md").exists() else "",
    "done_criteria_sha256": hashlib.sha256((fd / "done.criteria.md").read_bytes()).hexdigest() if (fd / "done.criteria.md").exists() else "",
    "locked_at": "",
}
cp["contracts"] = contracts
tmp = cp_path.with_suffix(".json.tmp")
tmp.write_text(json.dumps(cp, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
tmp.replace(cp_path)
PYEOF
fi

echo "  dirs:             intermediate/ dead_letter/ traces/"
echo "init_loop: done. Next:"
echo "  1. Fill in $FEATURE_DIR/task.md (intent / out-of-scope / constraints / planned files)."
echo "  2. Edit   $FEATURE_DIR/done.criteria.md with task-specific criteria."
echo "  3. Both are CONTRACT files: once the loop starts (status=running) they are"
echo "     hash-locked in checkpoint.contracts — edit only via the ADR procedure."
echo "  4. Have your loop read $FEATURE_DIR/checkpoint.json each iteration."
