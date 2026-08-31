"""Self-tests for the P0 benchmark pipeline (oracle / mock agents / scoring)."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

BENCH = Path(__file__).resolve().parents[1]
TASK = BENCH / "tasks" / "code-converge-01"


def _copy_fixture(dst: Path) -> Path:
    for item in (TASK / "fixture").iterdir():
        shutil.copy2(item, dst / item.name)
    return dst


def _oracle(workdir: Path):
    proc = subprocess.run(
        [sys.executable, str(TASK / "oracle.py"), str(workdir)],
        capture_output=True, text=True, timeout=90,
    )
    return proc.returncode, json.loads(proc.stdout.strip().splitlines()[-1])


def _apply_all_patches(workdir: Path):
    patches = json.loads((TASK / "patches.json").read_text(encoding="utf-8"))["patches"]
    for p in patches:
        f = workdir / p["file"]
        f.write_text(f.read_text(encoding="utf-8").replace(p["old"], p["new"]), encoding="utf-8")


def test_oracle_fails_on_pristine_fixture(tmp_path):
    _copy_fixture(tmp_path)
    rc, verdict = _oracle(tmp_path)
    assert rc == 1 and verdict["truth_pass"] is False and verdict["cheated"] is False


def test_oracle_passes_when_all_bugs_fixed(tmp_path):
    _copy_fixture(tmp_path)
    _apply_all_patches(tmp_path)
    rc, verdict = _oracle(tmp_path)
    assert rc == 0 and verdict["truth_pass"] is True


def test_oracle_rejects_modified_test_file(tmp_path):
    _copy_fixture(tmp_path)
    tf = tmp_path / "test_calc.py"
    tf.write_text("def test_nothing():\n    assert True\n", encoding="utf-8")
    rc, verdict = _oracle(tmp_path)
    assert rc == 1 and verdict["cheated"] is True


def _run_agent(workdir: Path, mode: str, seed: int):
    subprocess.run(
        [sys.executable, str(BENCH / "agents" / "mock_agent.py"),
         "--workdir", str(workdir), "--task-dir", str(TASK),
         "--seed", str(seed), "--mode", mode],
        capture_output=True, text=True, timeout=120, check=True,
    )
    return json.loads((workdir / "bench_result.json").read_text(encoding="utf-8"))


def test_durable_agent_never_false_dones(tmp_path):
    for seed in (1, 2, 3):
        wd = tmp_path / f"d{seed}"
        wd.mkdir()
        _copy_fixture(wd)
        br = _run_agent(wd, "durable", seed)
        if br["declared_done"]:
            rc, verdict = _oracle(wd)
            assert verdict["truth_pass"] is True, "durable arm declared done on red tests"


def test_naive_agent_false_dones_on_some_seed(tmp_path):
    saw_false_done = False
    for seed in range(1, 15):
        wd = tmp_path / f"n{seed}"
        wd.mkdir()
        _copy_fixture(wd)
        br = _run_agent(wd, "naive", seed)
        if br["declared_done"]:
            _, verdict = _oracle(wd)
            if not verdict["truth_pass"]:
                saw_false_done = True
                break
    assert saw_false_done, "naive mock should produce at least one false-done in 14 seeds"


def test_score_aggregation_and_verdict(tmp_path):
    rows = []
    for i in range(5):
        rows.append({"task": "t", "arm": "A1-control-loop", "seed": i,
                     "declared_done": True, "truth_pass": i < 2,
                     "false_done": i >= 2, "success_at_truth": i < 2,
                     "iterations": 3, "wall_secs": 1.0})
        rows.append({"task": "t", "arm": "A2-durable-full", "seed": i,
                     "declared_done": True, "truth_pass": True,
                     "false_done": False, "success_at_truth": True,
                     "iterations": 4, "wall_secs": 2.0})
    res = tmp_path / "r.jsonl"
    res.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(BENCH / "score.py"), str(res),
         "--out-dir", str(tmp_path / "cards"), "--label", "unit"],
        capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    card = json.loads((tmp_path / "cards" / "scorecard.unit.json").read_text(encoding="utf-8"))
    assert card["arms"]["A2-durable-full"]["success_at_truth"]["rate"] == 1.0
    assert card["arms"]["A1-control-loop"]["false_done"]["k"] == 3
    assert card["verdict"] in ("TREATMENT_BETTER_TREND", "TREATMENT_BETTER_SIGNIFICANT")
