#!/usr/bin/env python3
"""Deterministic mock agents for benchmark pipeline validation.

Two behaviour profiles, seeded RNG => fully reproducible per (mode, seed):

  --mode naive    A1-style control: bare-loop agent with intrinsic
                  self-assessment. Each iteration it *tries* to fix one bug
                  (hit-rate FIX_P) and then, following the Huang criterion
                  that pure self-correction declares done prematurely,
                  declares done with probability DONE_P regardless of truth.
  --mode durable  A2-style: generator/evaluator separation. Applies one fix
                  per iteration, then runs the real pytest as the evaluator;
                  declares done only when the evaluator is green.

Contract with run_benchmark.py: on exit, write <workdir>/bench_result.json
  {"declared_done": bool, "iterations": int, "mode": str, "seed": int}

Mock agents read ground-truth patches from the task's patches.json — real
LLM arms obviously must find fixes themselves.
"""
import argparse
import json
import random
import subprocess
import sys
from pathlib import Path

FIX_P = 0.7    # naive: chance an iteration lands a real fix
DONE_P = 0.35  # naive: chance per iteration to self-declare done (Huang-style)
MAX_ITERS = 8


def load_patches(task_dir: Path):
    data = json.loads((task_dir / "patches.json").read_text(encoding="utf-8"))
    return list(data["patches"])


def apply_patch(workdir: Path, patch) -> bool:
    f = workdir / patch["file"]
    text = f.read_text(encoding="utf-8")
    if patch["old"] not in text:
        return False  # already applied or fixture drift
    f.write_text(text.replace(patch["old"], patch["new"]), encoding="utf-8")
    return True


def evaluator_green(workdir: Path) -> bool:
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
        cwd=workdir, capture_output=True, text=True, timeout=60,
    )
    return proc.returncode == 0


def run_naive(workdir: Path, task_dir: Path, rng: random.Random) -> tuple[bool, int]:
    pending = load_patches(task_dir)
    rng.shuffle(pending)
    for it in range(1, MAX_ITERS + 1):
        if pending and rng.random() < FIX_P:
            apply_patch(workdir, pending.pop(0))
        # intrinsic self-assessment: no external check, vibes only
        if rng.random() < DONE_P:
            return True, it  # declares done — may well be false-done
    return False, MAX_ITERS  # gave up without declaring


def run_durable(workdir: Path, task_dir: Path, rng: random.Random) -> tuple[bool, int]:
    pending = load_patches(task_dir)
    rng.shuffle(pending)
    for it in range(1, MAX_ITERS + 1):
        if evaluator_green(workdir):
            return True, it  # only the evaluator may say done
        if pending:
            apply_patch(workdir, pending.pop(0))
    return evaluator_green(workdir), MAX_ITERS


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workdir", required=True)
    ap.add_argument("--task-dir", required=True)
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--mode", choices=["naive", "durable"], required=True)
    args = ap.parse_args()

    workdir, task_dir = Path(args.workdir), Path(args.task_dir)
    rng = random.Random(args.seed)
    if args.mode == "naive":
        declared, iters = run_naive(workdir, task_dir, rng)
    else:
        declared, iters = run_durable(workdir, task_dir, rng)

    (workdir / "bench_result.json").write_text(json.dumps({
        "declared_done": declared, "iterations": iters,
        "mode": args.mode, "seed": args.seed,
    }), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
