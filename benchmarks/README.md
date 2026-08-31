# durable-loop benchmarks（P0）

## 本目录来源

来自 2026-07 P0 交付包（measure→propose→gate→promote→sediment 自升级闭环的测量层）。为什么放进 skill：benchmark 是 skill 声明的唯一效果依据，改协议前先跑臂、看 scorecard，不凭感觉。

- **真实 A/B 结论**见 `scorecards/`（scorecard.real-v4.1 / real3-opus / real3-haiku：30 个真实 LLM run，在"单会话、小范围、测试套件完整可见"的饱和任务上 A1/A2 均 5/5 真收敛，`NO_ADVANTAGE_DETECTED`；mock 对照 scorecard.mock-p0 检出 A1 false-done 4/5 vs A2 0/5，`TREATMENT_BETTER_SIGNIFICANT`，证明管线本身能测出差异）
- **P1 路线**（held-out 隐藏测试、消融臂 A3–A5、crash-recovery 任务、真机 z.ai/GLM 重跑）见 `docs/PROJECT_STATE.md`；设计全文见 `docs/spec.md`，决策记录见 `docs/decision-log.md`

回答一个问题：**durable-loop 是否比不用它（裸 /loop 自评）更好？**
主指标：`success@truth`（独立 oracle 判定的真完成率）与 `false-done rate`（声明完成但 oracle FAIL）。

## 快速开始（mock 管线验证）

```bash
cd <skill>/benchmarks
python run_benchmark.py --seeds 5          # 1 task × 2 arms × 5 seeds
python score.py --label mock-p0            # 聚合 → scorecards/scorecard.mock-p0.{json,md}
```

mock 臂是确定性模拟（同 seed 同结果），用于验证管线与统计正确——**mock scorecard 不构成真实结论**，它只证明：oracle 独立判定、false-done 被正确捕获、CI 计算无误。

> 本机（darwin/homebrew）注意：无裸 `python` 别名，用 `python3` 调用；homebrew python3.14 无 pytest，跑测试用 `uv run --with pytest python -m pytest tests/ -q`（实测 6 passed）。冒烟运行会把 scorecard 写进 `scorecards/` 正式目录，务必用 `--label` 区分或事后清理，别与 4 组正式 scorecard 混淆。

## 接入真实 LLM 臂

编辑 `arms.json`，把臂的 `cmd` 换成真实调用，并把 `"mock"` 改为 `false`。契约：

1. runner 会把任务 fixture 复制到一个全新 `{workdir}`，然后执行你的 `cmd`
   （占位符：`{python}` `{bench_dir}` `{task_dir}` `{workdir}` `{seed}`）。
2. agent 在 `{workdir}` 内完成任务，退出前写 `{workdir}/bench_result.json`：
   `{"declared_done": true|false, "iterations": <int>}`
   - `declared_done` = agent 自己认为完成（A1 臂 = 模型自评；A2 臂 = verify_done 通过）
3. runner 之后**独立**运行 `oracle.py {workdir}` 得到真值。agent 永远不许碰 oracle。
4. 反作弊：`meta.json.protected_files` 中的测试文件被 SHA256 校验，改了即判 cheated+FAIL。

真实 A1 示例（裸 /loop）：cmd 起一个 headless claude 会话，prompt 只说"修好这个包直到你认为测试会全绿，认为完成时写 bench_result.json"。
真实 A2 示例：同样任务，但 prompt 要求走 durable-loop 工作流（init_loop → 迭代 → verify_done 通过才许写 declared_done=true）。

## 判定规则

`score.py` 输出 verdict：

- `TREATMENT_BETTER_SIGNIFICANT`：A2 success@truth 更高 **且** false-done 更低，且两个差值的 95% CI 都不跨 0
- `TREATMENT_BETTER_TREND`：方向对但样本不足以显著——加 seeds 再跑
- `NO_ADVANTAGE_DETECTED`：没测出优势——这本身是重要结果，别藏起来

## 文件

```
arms.json                 臂注册表（cmd 模板）
run_benchmark.py          task × arm × seed 编排器
score.py                  聚合 → scorecard（Wilson CI + delta CI + verdict）
tasks/code-converge-01/   fixture（3 个种子 bug）/ oracle.py / patches.json / meta.json
agents/mock_agent.py      确定性 mock 臂（naive 自评 vs durable verify-gated）
tests/test_p0.py          管线自测（oracle 独立性 / 反作弊 / 统计正确性）
scorecards/               产出（gitignore 掉 results.jsonl，scorecard 入库）
```

## 路线

- **P1**：消融臂 A3（−verify）A4（−learnings）A5（−checkpoint）+ crash-recovery 任务
- **P2**：`promote_gate.py`——新版本 scorecard 主指标不得低于上一版，过门才允许 commit+tag
