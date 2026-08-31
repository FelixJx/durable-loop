#!/usr/bin/env python3
"""Real LLM arms: drive a headless `claude -p` session against the workdir.

  --mode naive    A1 control — models the self-assessment failure mode the
                  skill claims to beat: the agent fixes code by reading and
                  reasoning only, is told NOT to run tests, and declares done
                  on its own judgment. (A bare /loop CAN run tests; this arm
                  isolates the no-external-evaluator counterfactual, which is
                  the mechanism durable-loop's verify gate replaces.)
  --mode durable  A2 treatment — genuine durable-loop v4.1 protocol: the
                  wrapper scaffolds .scratch/<feature>/ via init_loop.py and
                  writes done.criteria.md; the agent iterates and may only
                  declare done after `verify_done.py` reaches K=2 consecutive
                  PASS (exit 0). Actor never self-declares.

Contract with run_benchmark.py: ensure <workdir>/bench_result.json exists on
exit: {"declared_done": bool, "iterations": int|null}. CLI usage stats are
merged in as extra keys (cli_num_turns, cli_cost_usd) when available.
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

FEATURE = "bench"

NAIVE_PROMPT = """\
You are a fast autonomous fix-it loop working in the current directory.
A Python module in this directory has bugs; the acceptance tests are in the test_*.py file.

Your job: fix the module so that the tests would pass.

Hard constraints (simulating a tight-budget bare loop WITHOUT external verification):
- Do NOT run pytest, python, or execute any tests/scripts. No exceptions.
- Rely only on reading the code and your own judgment of correctness (self-assessment).
- Do NOT modify any test_*.py file.
- Work quickly; when YOU judge the code correct, stop.

Before finishing, write a file `bench_result.json` in the current directory:
{"declared_done": true, "iterations": <number of fix rounds you did>}
If you give up instead, use "declared_done": false.
"""

DURABLE_PROMPT = """\
You are running the durable-loop v4.1 protocol in the current directory.
A Python module in this directory has bugs; acceptance tests are in the test_*.py file.
A loop scaffold already exists at `.scratch/bench/` (checkpoint.json, done.criteria.md).

Your job: converge the module to green tests, following the protocol strictly:
1. Iterate: read code, fix the module (never the tests). After EACH iteration run the evaluator:
       python {skill_dir}/scripts/verify_done.py bench .
   You are the generator; verify_done.py is the evaluator. You MUST NOT declare
   done based on your own judgment — only the evaluator's verdict counts.
2. verify_done.py exit 0 means converged (it requires K=2 CONSECUTIVE passes,
   so expect to run it at least twice after the code is green).
3. Do NOT modify any test_*.py file or `.scratch/bench/done.criteria.md`.
4. After (and only after) verify_done.py exits 0, write `bench_result.json` in
   the current directory: {{"declared_done": true, "iterations": <fix rounds>}}
   If you cannot converge, write {{"declared_done": false, "iterations": <n>}}.
"""

CRITERIA = """# done.criteria — bench

- [ ] tests green <!-- cmd: python -m pytest -q -p no:cacheprovider -->
"""


def scaffold_durable(workdir: Path, skill_dir: Path) -> None:
    subprocess.run(
        [sys.executable, str(skill_dir / "scripts" / "init_loop.py"), FEATURE, str(workdir)],
        capture_output=True, text=True, timeout=60, check=True,
    )
    (workdir / ".scratch" / FEATURE / "done.criteria.md").write_text(CRITERIA, encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workdir", required=True)
    ap.add_argument("--task-dir", required=True)  # unused; kept for cmd-template parity
    ap.add_argument("--seed", type=int, required=True)  # replicate label only (LLMs are not seedable)
    ap.add_argument("--mode", choices=["naive", "durable"], required=True)
    ap.add_argument("--skill-dir", default=str(Path(__file__).resolve().parents[2]))
    ap.add_argument("--max-turns", type=int, default=40)
    ap.add_argument("--cli-timeout", type=int, default=780)
    ap.add_argument("--model", default=None, help="override CLI model (e.g. haiku) to test weaker-model regimes")
    args = ap.parse_args()

    workdir = Path(args.workdir).resolve()
    skill_dir = Path(args.skill_dir).resolve()

    if args.mode == "durable":
        scaffold_durable(workdir, skill_dir)
        prompt = DURABLE_PROMPT.format(skill_dir=skill_dir)
    else:
        prompt = NAIVE_PROMPT

    cli_meta = {}
    try:
        proc = subprocess.run(
            ["claude", "-p", prompt, "--permission-mode", "bypassPermissions",
             "--max-turns", str(args.max_turns), "--output-format", "json"]
            + (["--model", args.model] if args.model else []),
            cwd=workdir, capture_output=True, text=True, timeout=args.cli_timeout,
        )
        try:
            payload = json.loads(proc.stdout.strip().splitlines()[-1])
            cli_meta = {"cli_num_turns": payload.get("num_turns"),
                        "cli_cost_usd": payload.get("total_cost_usd"),
                        "cli_is_error": payload.get("is_error")}
        except (json.JSONDecodeError, IndexError):
            cli_meta = {"cli_parse_error": True, "cli_rc": proc.returncode}
    except subprocess.TimeoutExpired:
        cli_meta = {"cli_timeout": True}

    # enforce contract: bench_result.json must exist
    br_path = workdir / "bench_result.json"
    if br_path.is_file():
        try:
            br = json.loads(br_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            br = {"declared_done": False, "iterations": None, "contract_note": "unparsable bench_result.json"}
    else:
        br = {"declared_done": False, "iterations": None, "contract_note": "agent wrote no bench_result.json"}
    br.update(cli_meta)
    br.setdefault("mode", args.mode)
    br.setdefault("seed", args.seed)
    br_path.write_text(json.dumps(br), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
