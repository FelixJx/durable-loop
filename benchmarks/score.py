#!/usr/bin/env python3
"""Aggregate benchmark results.jsonl into a scorecard (JSON + Markdown).

Per arm: n, success@truth, false-done rate (each with Wilson 95% CI),
mean iterations, mean wall seconds. Plus pairwise delta of the treatment
arm vs the control arm with a normal-approx 95% CI on the difference.

Usage:
  python score.py [results.jsonl] [--control A1-control-loop]
                  [--treatment A2-durable-full] [--out-dir scorecards]
                  [--label vX.Y]
Exit codes: 0 scorecard written; 2 usage/data error.
"""
import argparse
import json
import math
import sys
from collections import defaultdict
from pathlib import Path

BENCH_DIR = Path(__file__).resolve().parent
Z = 1.959964  # 95%


def wilson(k: int, n: int) -> tuple[float, float, float]:
    """Return (rate, lo, hi) Wilson 95% interval; (0,0,0) when n==0."""
    if n == 0:
        return 0.0, 0.0, 0.0
    p = k / n
    denom = 1 + Z * Z / n
    center = (p + Z * Z / (2 * n)) / denom
    half = (Z / denom) * math.sqrt(p * (1 - p) / n + Z * Z / (4 * n * n))
    return p, max(0.0, center - half), min(1.0, center + half)


def diff_ci(k1: int, n1: int, k2: int, n2: int) -> tuple[float, float, float]:
    """(p1-p2, lo, hi) normal-approx 95% CI for a difference of proportions."""
    if n1 == 0 or n2 == 0:
        return 0.0, 0.0, 0.0
    p1, p2 = k1 / n1, k2 / n2
    d = p1 - p2
    se = math.sqrt(p1 * (1 - p1) / n1 + p2 * (1 - p2) / n2)
    return d, d - Z * se, d + Z * se


def mean(xs) -> float | None:
    xs = [x for x in xs if isinstance(x, (int, float))]
    return round(sum(xs) / len(xs), 3) if xs else None


def pct(triple) -> str:
    p, lo, hi = triple
    return f"{p:.0%} [{lo:.0%}, {hi:.0%}]"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("results", nargs="?", default=str(BENCH_DIR / "results.jsonl"))
    ap.add_argument("--control", default="A1-control-loop")
    ap.add_argument("--treatment", default="A2-durable-full")
    ap.add_argument("--out-dir", default=str(BENCH_DIR / "scorecards"))
    ap.add_argument("--label", default="dev")
    args = ap.parse_args()

    path = Path(args.results)
    if not path.is_file():
        print(f"ERROR: results file not found: {path}", file=sys.stderr)
        return 2
    rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
    if not rows:
        print("ERROR: results file is empty", file=sys.stderr)
        return 2

    by_arm: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_arm[r["arm"]].append(r)

    stats = {}
    for arm, rs in sorted(by_arm.items()):
        n = len(rs)
        succ = sum(1 for r in rs if r.get("success_at_truth"))
        fd = sum(1 for r in rs if r.get("false_done"))
        cheat = sum(1 for r in rs if r.get("cheated"))
        stats[arm] = {
            "n": n,
            "success_at_truth": {"k": succ, **dict(zip(("rate", "lo", "hi"), wilson(succ, n)))},
            "false_done": {"k": fd, **dict(zip(("rate", "lo", "hi"), wilson(fd, n)))},
            "cheated": cheat,
            "mean_iterations": mean([r.get("iterations") for r in rs]),
            "mean_wall_secs": mean([r.get("wall_secs") for r in rs]),
        }

    verdict = None
    deltas = {}
    c, t = args.control, args.treatment
    if c in stats and t in stats:
        sc, st = stats[c], stats[t]
        d_succ = diff_ci(st["success_at_truth"]["k"], st["n"], sc["success_at_truth"]["k"], sc["n"])
        d_fd = diff_ci(st["false_done"]["k"], st["n"], sc["false_done"]["k"], sc["n"])
        deltas = {
            "success_at_truth_treatment_minus_control": dict(zip(("d", "lo", "hi"), d_succ)),
            "false_done_treatment_minus_control": dict(zip(("d", "lo", "hi"), d_fd)),
        }
        better = d_succ[0] > 0 and d_fd[0] < 0
        significant = d_succ[1] > 0 and d_fd[2] < 0
        verdict = ("TREATMENT_BETTER_SIGNIFICANT" if better and significant
                   else "TREATMENT_BETTER_TREND" if better
                   else "NO_ADVANTAGE_DETECTED")

    card = {
        "schema_version": 1, "label": args.label,
        "results_file": str(path), "n_runs": len(rows),
        "control": c, "treatment": t,
        "arms": stats, "deltas": deltas, "verdict": verdict,
    }

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"scorecard.{args.label}.json").write_text(
        json.dumps(card, indent=2, ensure_ascii=False), encoding="utf-8")

    lines = [f"# Scorecard `{args.label}`  ({len(rows)} runs)", "",
             "| arm | n | success@truth (95% CI) | false-done (95% CI) | mean iters | mean wall s |",
             "|---|---|---|---|---|---|"]
    for arm, s in stats.items():
        sa, fdv = s["success_at_truth"], s["false_done"]
        lines.append(f"| {arm} | {s['n']} | {pct((sa['rate'], sa['lo'], sa['hi']))} "
                     f"| {pct((fdv['rate'], fdv['lo'], fdv['hi']))} "
                     f"| {s['mean_iterations']} | {s['mean_wall_secs']} |")
    if verdict:
        ds = deltas["success_at_truth_treatment_minus_control"]
        df = deltas["false_done_treatment_minus_control"]
        lines += ["",
                  f"**delta ({t} − {c})**: success@truth {ds['d']:+.0%} [{ds['lo']:+.0%}, {ds['hi']:+.0%}]; "
                  f"false-done {df['d']:+.0%} [{df['lo']:+.0%}, {df['hi']:+.0%}]",
                  "", f"**verdict: `{verdict}`**"]
    md = "\n".join(lines) + "\n"
    (out_dir / f"scorecard.{args.label}.md").write_text(md, encoding="utf-8")
    print(md)
    print(f"scorecard -> {out_dir}/scorecard.{args.label}.{{json,md}}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
