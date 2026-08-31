# 假设日志（Assumptions Log）

> 编码中做出的未验证假设。人审重点清单。

| 日期 | 假设 | 状态 |
|---|---|---|
| 2026-07-24 | mock 臂的行为参数（naive 提前 done 概率 0.35、补丁命中率 0.7）足以在 5 seed 下拉开 A1/A2 差距 | ✅ 已由 e2e 运行验证 |
| 2026-07-24 | oracle 用干净 subprocess 跑 pytest 即可视为独立真值（agent 无法污染判定） | ✅ 已验证——30 个真实 run 无 cheated 判定，哈希校验未被触发 |
| 2026-07-24 | 真实臂（claude CLI）能通过 cmd 模板 + bench_result.json 契约接入，无需改 runner | ✅ 已验证——30/30 契约履行，A2 的 verify_history 达 K=2 |
| 2026-07-24 | 用户 Windows 环境 python 命令为 `python`（非 python3） | 未验证——README 已双写 |
| 2026-07-25 | 「可见完整测试套件的小任务」能区分自评 vs verify 门控 | ❌ 已证伪——opus 与 haiku 均 100% 真收敛，任务饱和；P1 需改用 held-out 隐藏测试去饱和 |
