# PROJECT_STATE — durable-loop

- **分级**: T2（内部工具：个人 skill，有真实使用，事故可承受）
- **当前阶段**: VERIFY→SHIP（P0 真实 A/B 已跑：30 real runs，3 组 scorecard，结论 NO_ADVANTAGE_DETECTED 于饱和任务）
- **上一里程碑**: v4.1.0（health 报告 + exit-code 修复，243 tests green）

## 正在做

- benchmarks P0：code-converge 任务 + 2 臂（A1 control vs A2 durable）runner + score.py
- 本期用 mock 驱动验证管线正确性；真实 LLM 臂通过 arms.json 的 cmd 模板接入

## 下一步

- **P1 首要（来自实测证伪）**: held-out 隐藏测试任务——oracle 用 agent 看不到的测试判真值，让自评真正无从验证
- P1: 消融臂 A3–A5 + crash-recovery 任务；在用户真实 z.ai/GLM 环境重跑同一套臂
- P2: promote_gate.py 接入 tag 流程（benchmark 过门才允许 tag）

## 约定

- 提交/打 tag 的唯一入口 = 回归门通过（见 benchmarks/SPEC.md）
- 测试全绿是任何 VERIFY 的底线（当前 243 + benchmark 自测）
