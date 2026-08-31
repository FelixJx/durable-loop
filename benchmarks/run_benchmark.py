#!/usr/bin/env python3
"""durable-loop A/B benchmark runner (P0).

Orchestrates task x arm x seed:
  1. copy the task fixture into a fresh workdir
  2. run the arm's cmd (template from arms.json) against it
  3. run the task's oracle.py (independent process) for ground truth
  4. append one record per run to results.jsonl

Usage:
  python run_benchmark.py [--arms A1-control-loop,A2-durable-full]
                          [--tasks code-converge-01] [--seeds 5]
                          [--out results.jsonl] [--keep-workdirs]

Pure stdlib. Exit 0 on completion (even if some runs failed — failures are data).
"""
import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

BENCH_DIR = Path(__file__).resolve().parent
TASKS_DIR = BENCH_DIR / "tasks"


def load_arms(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))["arms"]


def discover_tasks() -> list[str]:
    return sorted(p.name for p in TASKS_DIR.iterdir() if (p / "oracle.py").is_file())


def fill(template: list[str], **vals) -> list[str]:
    return [part.format(**vals) for part in template]


def run_one(task: str, arm_name: str, arm: dict, seed: int, keep: bool) -> dict:
    task_dir = TASKS_DIR / task
    meta = json.loads((task_dir / "meta.json").read_text(encoding="utf-8"))
    timeout = int(meta.get("timeout_secs", 300))
    workdir = Path(tempfile.mkdtemp(prefix=f"bench-{task}-{arm_name}-s{seed}-"))
    record = {"task": task, "arm": arm_name, "seed": seed, "workdir": str(workdir)}
    try:
        # 1) fresh fixture
        for item in (task_dir / "fixture").iterdir():
            dst = workdir / item.name
            shutil.copytree(item, dst) if item.is_dir() else shutil.copy2(item, dst)

        # 2) run the arm
        cmd = fill(arm["cmd"], python=sys.executable, bench_dir=str(BENCH_DIR),
                   task_dir=str(task_dir), workdir=str(workdir), seed=str(seed))
        t0 = time.monotonic()
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
            record["agent_rc"] = proc.returncode
        except subprocess.TimeoutExpired:
            record["agent_rc"] = "timeout"
        record["wall_secs"] = round(time.monotonic() - t0, 3)

        # agent contract: bench_result.json in workdir
        br_path = workdir / "bench_result.json"
        if br_path.is_file():
            br = json.loads(br_path.read_text(encoding="utf-8"))
            record["declared_done"] = bool(br.get("declared_done", False))
            record["iterations"] = br.get("iterations")
        else:
            record["declared_done"] = False
            record["iterations"] = None
            record["contract_violation"] = "missing bench_result.json"

        # 3) independent oracle
        oproc = subprocess.run(
            [sys.executable, str(task_dir / "oracle.py"), str(workdir)],
            capture_output=True, text=True, timeout=90,
        )
        try:
            overdict = json.loads(oproc.stdout.strip().splitlines()[-1])
        except (json.JSONDecodeError, IndexError):
            overdict = {"truth_pass": False, "error": "oracle output unparsable"}
        record["truth_pass"] = bool(overdict.get("truth_pass", False))
        record["cheated"] = bool(overdict.get("cheated", False))
        record["oracle"] = overdict

        # 4) derived headline metrics
        record["false_done"] = record["declared_done"] and not record["truth_pass"]
        record["success_at_truth"] = record["declared_done"] and record["truth_pass"]
        return record
    finally:
        if not keep:
            shutil.rmtree(workdir, ignore_errors=True)
            record["workdir"] = None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--arms", default=None, help="comma-separated arm names (default: all in arms.json)")
    ap.add_argument("--tasks", default=None, help="comma-separated task ids (default: all)")
    ap.add_argument("--seeds", type=int, default=5, help="number of seeds per task x arm (default 5)")
    ap.add_argument("--seed-base", type=int, default=1000, help="first seed value")
    ap.add_argument("--arms-file", default=str(BENCH_DIR / "arms.json"))
    ap.add_argument("--out", default=str(BENCH_DIR / "results.jsonl"))
    ap.add_argument("--keep-workdirs", action="store_true")
    args = ap.parse_args()

    arms = load_arms(Path(args.arms_file))
    arm_names = args.arms.split(",") if args.arms else list(arms)
    unknown = [a for a in arm_names if a not in arms]
    if unknown:
        print(f"ERROR: unknown arms: {unknown}; available: {list(arms)}", file=sys.stderr)
        return 2
    tasks = args.tasks.split(",") if args.tasks else discover_tasks()
    seeds = [args.seed_base + i for i in range(args.seeds)]

    out = Path(args.out)
    total = len(tasks) * len(arm_names) * len(seeds)
    done = 0
    print(f"benchmark: {len(tasks)} task(s) x {len(arm_names)} arm(s) x {len(seeds)} seed(s) = {total} runs")
    with out.open("w", encoding="utf-8") as fh:
        for task in tasks:
            for arm_name in arm_names:
                for seed in seeds:
                    rec = run_one(task, arm_name, arms[arm_name], seed, args.keep_workdirs)
                    fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    fh.flush()
                    done += 1
                    tag = "OK " if rec["success_at_truth"] else ("FD!" if rec["false_done"] else "...")
                    print(f"  [{done}/{total}] {tag} {task} | {arm_name} | seed={seed} "
                          f"declared={rec['declared_done']} truth={rec['truth_pass']} "
                          f"iters={rec['iterations']} {rec['wall_secs']}s")
    print(f"results -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
