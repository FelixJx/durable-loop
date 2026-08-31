# benchmarks P0 — spec-lite

## 目标

用可复现实验回答：**durable-loop（A2）是否比裸 /loop（A1）更好**。主指标 `success@truth`（独立 oracle 判定的真完成率）与 `false-done rate`（声明完成但 oracle FAIL）。

## 范围（P0 做什么）

- 1 个任务 `code-converge-01`：带 3 个种子 bug 的小型 Python 包，收敛条件 = 测试全绿
- 2 个臂：A1 control（自评 done 的 naive loop）、A2 durable（generator/evaluator 分离，verify 通过才 done）
- `run_benchmark.py`：task × arm × seed 编排，oracle 独立判定，结果落 results.jsonl
- `score.py`：聚合 → scorecard.json/md（率 + Wilson 95% CI + A2−A1 delta）
- P0 用**确定性 mock 臂**验证管线；真实 LLM 臂通过 arms.json 的 cmd 模板接入（契约见 README）

## 不做什么（P0 明确排除）

- 不接真实 claude CLI 跑昂贵实验（P0 交付管线，不交付真实结论）
- 不做消融臂 A3–A5、crash-recovery 任务（P1）
- 不做 promote_gate 自动 tag 门（P2）

## 验收

- mock 端到端：`run_benchmark.py` → `score.py` 产出 scorecard，A2 指标按构造应优于 A1
- oracle 独立性：agent 改测试文件会被哈希校验拒判
- 全套 pytest 绿（原 243 + benchmark 新增自测）
